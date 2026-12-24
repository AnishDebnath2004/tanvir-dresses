"""Dynamic SVG placeholder generator for apparel categories and product cards."""

from __future__ import annotations

import html

_PLACEHOLDER_META: dict[str, tuple[str, str, str, str]] = {
    "women-ethnic": ("Women Ethnic", "Sarees · Kurtis · Suits", "#8c2440", "#f9ece7"),
    "women-western": ("Women Western", "Dresses · Tops · Co-ords", "#9f2b4b", "#fbf0f3"),
    "men": ("Men's Apparel", "Shirts · Polos · Denim", "#5c1729", "#f4eff2"),
    "kids": ("Kids Wear", "Festive · Sets · Casuals", "#a66424", "#fbf5ea"),
    "saree-banarasi": ("Banarasi Zari Saree", "Women Ethnic · Sarees", "#8c2440", "#fdf2f4"),
    "kurti-anarkali": ("Anarkali Kurti Set", "Women Ethnic · Kurta Sets", "#2c6e6a", "#eef7f6"),
    "mens-shirt": ("Cotton Linen Shirt", "Men · Casual Shirts", "#495a42", "#f2f5f0"),
    "kids-ethnic": ("Kids Kurta Set", "Kids · Boys Ethnic", "#b57a1c", "#fdf7eb"),
    "mens-polo": ("Cotton Pique Polo", "Men · T-Shirts & Polos", "#243b6b", "#eef2f9"),
    "western-dress": ("Floral Wrap Dress", "Women Western · Dresses", "#a44b66", "#fbf1f4"),
    "denim-jeans": ("Stretch Slim Jeans", "Men · Jeans & Trousers", "#2a4469", "#eef3f8"),
    "cotton-saree": ("Handloom Tant Saree", "Women Ethnic · Sarees", "#3c6f94", "#eef6fb"),
    "product-default": ("TANVIR DRESSES", "Upload Product Photo", "#6e1d30", "#faf5ef"),
}


def render_placeholder_svg(raw_name: str) -> str:
    """Return a clean boutique garment placeholder SVG for the given key/filename."""
    stem = (raw_name or "product-default").rsplit("/", 1)[-1].split(".", 1)[0].lower()
    title, subtitle, accent, bg = _PLACEHOLDER_META.get(stem, _PLACEHOLDER_META["product-default"])
    safe_title = html.escape(title)
    safe_sub = html.escape(subtitle)

    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 460" width="400" height="460" role="img" '
        f'aria-label="{safe_title}">'
        "<defs>"
        '<linearGradient id="cardBg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{bg}"/>'
        '<stop offset="100%" stop-color="#ffffff"/>'
        "</linearGradient>"
        "</defs>"
        '<rect width="400" height="460" rx="20" fill="url(#cardBg)"/>'
        f'<rect x="18" y="18" width="364" height="424" rx="16" fill="none" stroke="{accent}" stroke-opacity="0.16" stroke-width="2"/>'
        # Minimalist hanger + dress/garment line art
        f'<g fill="none" stroke="{accent}" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M200 108c0-11 9-18 17-14 6 3 8 10 3 16l-20 14" stroke-width="4.5"/>'
        '<path d="M200 124l-74 44c-6 4-4 14 4 14h140c8 0 10-10 4-14z" stroke-width="4.5"/>'
        f'<path d="M154 182l-18 118c-2 10 6 18 16 18h96c10 0 18-8 16-18l-18-118" stroke-width="4" fill="{accent}" fill-opacity="0.08"/>'
        '<path d="M180 218h40" stroke-width="3" stroke-opacity="0.5"/>'
        "</g>"
        f'<text x="200" y="366" text-anchor="middle" font-family="Plus Jakarta Sans, Segoe UI, sans-serif" font-size="22" font-weight="700" fill="#231820">{safe_title}</text>'
        f'<text x="200" y="394" text-anchor="middle" font-family="DM Sans, Segoe UI, sans-serif" font-size="14" font-weight="500" fill="{accent}" fill-opacity="0.85">{safe_sub}</text>'
        "</svg>"
    )
