"""Pure-Python ISO/IEC 18004 QR Code (Versions 1-10, ECC-M) and UPI URI helpers."""

from __future__ import annotations

import base64
from urllib.parse import quote

# Version -> (total_data_codewords, ec_per_block, g1_blocks, g1_data, g2_blocks, g2_data, alignment_coords, remainder_bits)
_QR_VERSION_SPECS: dict[int, tuple[int, int, int, int, int, int, tuple[int, ...], int]] = {
    1: (16, 10, 1, 16, 0, 0, (), 0),
    2: (28, 16, 1, 28, 0, 0, (6, 18), 7),
    3: (44, 26, 1, 44, 0, 0, (6, 22), 7),
    4: (64, 18, 2, 32, 0, 0, (6, 26), 7),
    5: (86, 24, 2, 43, 0, 0, (6, 30), 7),
    6: (108, 16, 4, 27, 0, 0, (6, 34), 7),
    7: (124, 18, 4, 31, 0, 0, (6, 22, 38), 0),
    8: (154, 22, 2, 38, 2, 39, (6, 24, 42), 0),
    9: (182, 22, 3, 36, 2, 37, (6, 26, 46), 0),
    10: (216, 26, 4, 43, 1, 44, (6, 28, 50), 0),
}

_FORMAT_ECC_M_BITS = 0b00  # ISO/IEC 18004 indicator for Error Correction Level M


def build_upi_uri(
    upi_id: str,
    payee_name: str,
    amount: int | float,
    note: str = "",
    txn_ref: str = "",
) -> str:
    """Build an NPCI-compliant upi://pay intent URI with locked rupee amount."""
    pa = quote(upi_id.strip(), safe="@._-")
    pn = quote((payee_name or "TANVIR DRESSES").strip()[:60], safe="")
    am = f"{max(1.0, float(amount)):.2f}"
    parts = [f"pa={pa}", f"pn={pn}", f"am={am}", "cu=INR"]
    if note.strip():
        parts.append(f"tn={quote(note.strip()[:80], safe='')}")
    if txn_ref.strip():
        parts.append(f"tr={quote(txn_ref.strip()[:35], safe='')}")
    return f"upi://pay?{'&'.join(parts)}"


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        if (y >> i) & 1:
            z ^= x
    return z


def _rs_divisor(degree: int) -> list[int]:
    gen = [1]
    root = 1
    for _ in range(degree):
        nxt = [0] * (len(gen) + 1)
        for j, coeff in enumerate(gen):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        gen = nxt
        root = _gf_mul(root, 0x02)
    return gen


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_divisor(degree)
    buf = list(data) + [0] * degree
    for i in range(len(data)):
        factor = buf[i]
        if factor:
            for j in range(1, degree + 1):
                buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data):]


def _format_bch_bits(mask: int) -> int:
    """Compute 15-bit masked BCH(15,5) format word for ECC Level M."""
    data = (_FORMAT_ECC_M_BITS << 3) | (mask & 0x07)
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_golay_bits(version: int) -> int:
    """Compute 18-bit Golay(18,6) version word for versions >= 7."""
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _append_bits(bits: list[int], val: int, width: int) -> None:
    for shift in range(width - 1, -1, -1):
        bits.append((val >> shift) & 1)


def _encode_codewords(raw_bytes: bytes) -> tuple[int, list[int]]:
    """Select smallest Version (1-10, ECC-M) and produce interleaved codewords."""
    chosen_ver = 0
    for ver, spec in _QR_VERSION_SPECS.items():
        cc_bits = 8 if ver < 10 else 16
        if 4 + cc_bits + 8 * len(raw_bytes) <= spec[0] * 8:
            chosen_ver = ver
            break
    if not chosen_ver:
        raise ValueError("Payload exceeds Version 10 ECC-M QR capacity.")

    total_dcw, ec_per_blk, g1_blks, g1_dcw, g2_blks, g2_dcw, _, _ = _QR_VERSION_SPECS[chosen_ver]
    cc_bits = 8 if chosen_ver < 10 else 16

    bits: list[int] = []
    _append_bits(bits, 0b0100, 4)  # Byte mode indicator
    _append_bits(bits, len(raw_bytes), cc_bits)
    for b in raw_bytes:
        _append_bits(bits, b, 8)

    cap_bits = total_dcw * 8
    _append_bits(bits, 0, min(4, cap_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for bit in bits[i:i + 8]:
            val = (val << 1) | bit
        data_cw.append(val)

    pad_toggle = 0
    while len(data_cw) < total_dcw:
        data_cw.append(0xEC if pad_toggle == 0 else 0x11)
        pad_toggle ^= 1

    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    pos = 0
    for count, width in ((g1_blks, g1_dcw), (g2_blks, g2_dcw)):
        for _ in range(count):
            blk = data_cw[pos:pos + width]
            pos += width
            blocks_data.append(blk)
            blocks_ec.append(_rs_remainder(blk, ec_per_blk))

    final_cw: list[int] = []
    max_data_len = max(len(b) for b in blocks_data)
    for col in range(max_data_len):
        for blk in blocks_data:
            if col < len(blk):
                final_cw.append(blk[col])
    for col in range(ec_per_blk):
        for ec_blk in blocks_ec:
            final_cw.append(ec_blk[col])

    return chosen_ver, final_cw


def _draw_function_patterns(version: int, size: int) -> tuple[list[list[bool]], list[list[bool]]]:
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        modules[r][c] = dark
        is_func[r][c] = True

    # Timing patterns
    for i in range(size):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Three 7x7 finder patterns + 1-module white separators
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = top + dr, left + dc
                if 0 <= rr < size and 0 <= cc < size:
                    dist = max(abs(dr - 3), abs(dc - 3))
                    set_fn(rr, cc, dist != 2 and dist <= 3)

    # 5x5 Alignment patterns
    coords = _QR_VERSION_SPECS[version][6]
    if coords:
        edge_lo, edge_hi = coords[0], coords[-1]
        for cr in coords:
            for cc in coords:
                if (cr, cc) in ((edge_lo, edge_lo), (edge_lo, edge_hi), (edge_hi, edge_lo)):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        set_fn(cr + dr, cc + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format bits & dark module
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(size - 8, size):
        is_func[8][i] = True
    for i in range(size - 7, size):
        is_func[i][8] = True
    set_fn(size - 8, 8, True)

    # Version information blocks for Version >= 7
    if version >= 7:
        vbits = _version_golay_bits(version)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_fn(a, b, dark)
            set_fn(b, a, dark)

    return modules, is_func


def _draw_format(modules: list[list[bool]], size: int, mask: int) -> None:
    fmt = _format_bch_bits(mask)
    for i in range(6):
        modules[i][8] = bool((fmt >> i) & 1)
    modules[7][8] = bool((fmt >> 6) & 1)
    modules[8][8] = bool((fmt >> 7) & 1)
    modules[8][7] = bool((fmt >> 8) & 1)
    for i in range(9, 15):
        modules[8][14 - i] = bool((fmt >> i) & 1)

    for i in range(8):
        modules[8][size - 1 - i] = bool((fmt >> i) & 1)
    for i in range(8, 15):
        modules[size - 15 + i][8] = bool((fmt >> i) & 1)


def _apply_mask(modules: list[list[bool]], is_func: list[list[bool]], size: int, mask: int) -> None:
    for r in range(size):
        for c in range(size):
            if is_func[r][c]:
                continue
            if mask == 0:
                invert = (r + c) % 2 == 0
            elif mask == 1:
                invert = r % 2 == 0
            elif mask == 2:
                invert = c % 3 == 0
            elif mask == 3:
                invert = (r + c) % 3 == 0
            elif mask == 4:
                invert = ((r // 2) + (c // 3)) % 2 == 0
            elif mask == 5:
                invert = ((r * c) % 2) + ((r * c) % 3) == 0
            elif mask == 6:
                invert = (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
            else:
                invert = (((r + c) % 2) + ((r * c) % 3)) % 2 == 0
            if invert:
                modules[r][c] = not modules[r][c]


def _penalty_score(modules: list[list[bool]], size: int) -> int:
    score = 0
    # N1 + N3 on rows and columns
    for get_cell in (lambda i, j: modules[i][j], lambda i, j: modules[j][i]):
        for i in range(size):
            run_color = False
            run_len = 0
            hist = 0
            for j in range(size):
                dark = get_cell(i, j)
                if dark == run_color:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_color = dark
                    run_len = 1
                hist = ((hist << 1) | (1 if dark else 0)) & 0x7FF
                if j >= 10 and hist in (0x5D0, 0x05D):
                    score += 40
            if run_len >= 5:
                score += 3 + (run_len - 5)

    # N2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            col = modules[r][c]
            if col == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3

    # N4: dark ratio balance
    dark_cnt = sum(1 for row in modules for cell in row if cell)
    total = size * size
    k = (abs(dark_cnt * 2 - total) * 10) // total
    return score + k * 10


def qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a boolean QR module matrix (Versions 1-10, ECC-M)."""
    raw_bytes = text.encode("utf-8")
    version, codewords = _encode_codewords(raw_bytes)
    size = version * 4 + 17
    modules, is_func = _draw_function_patterns(version, size)

    rem_bits = _QR_VERSION_SPECS[version][7]
    total_bits = len(codewords) * 8 + rem_bits

    def get_data_bit(idx: int) -> bool:
        if idx >= len(codewords) * 8:
            return False
        return bool((codewords[idx >> 3] >> (7 - (idx & 7))) & 1)

    bit_idx = 0
    right = size - 1
    upward = True
    while right >= 1:
        if right == 6:
            right -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, 1):
                c = right - dc
                if not is_func[r][c]:
                    if bit_idx < total_bits:
                        modules[r][c] = get_data_bit(bit_idx)
                    bit_idx += 1
        right -= 2
        upward = not upward

    best_mask = 0
    best_score = 10**9
    for mask in range(8):
        _apply_mask(modules, is_func, size, mask)
        _draw_format(modules, size, mask)
        sc = _penalty_score(modules, size)
        if sc < best_score:
            best_score = sc
            best_mask = mask
        _apply_mask(modules, is_func, size, mask)

    _apply_mask(modules, is_func, size, best_mask)
    _draw_format(modules, size, best_mask)
    return modules


def qr_svg(text: str, *, scale: int = 6, border: int = 3) -> str:
    """Render text as a compact standalone SVG QR Code image."""
    mat = qr_matrix(text)
    size = len(mat)
    dim = (size + border * 2) * scale
    paths: list[str] = []
    for r, row in enumerate(mat):
        y = (r + border) * scale
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                x = (start + border) * scale
                w = (c - start) * scale
                paths.append(f"M{x},{y}h{w}v{scale}h-{w}z")
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<path d="{"".join(paths)}" fill="#111111"/>'
        f"</svg>"
    )


def qr_svg_data_uri(text: str, *, scale: int = 6, border: int = 3) -> str:
    """Return a base64-encoded image/svg+xml data URI for a QR Code."""
    svg_bytes = qr_svg(text, scale=scale, border=border).encode("utf-8")
    return f"data:image/svg+xml;base64,{base64.b64encode(svg_bytes).decode('ascii')}"
