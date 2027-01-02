"""Seller order email notifications via SMTP or Resend HTTP API."""

from __future__ import annotations

import html
import json
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Callable

from env_loader import get_email_config

_HEADER_NEWLINE_RE = re.compile(r"[\r\n]+")


def _clean_header(val: Any) -> str:
    return _HEADER_NEWLINE_RE.sub(" ", str(val or "")).strip()


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _format_inr(amount: float | int, *, force_decimals: bool = False) -> str:
    val = float(amount or 0)
    if force_decimals or not val.is_integer():
        return f"Rs. {val:,.2f}"
    return f"Rs. {int(round(val)):,}"


def _format_address_lines(order: dict[str, Any]) -> list[str]:
    addr = order.get("shipping_address") or _parse_json_dict(order.get("shipping_address_json"))
    recipient = str(addr.get("full_name") or order.get("customer_name") or "Customer").strip()
    phone = str(addr.get("phone") or order.get("customer_phone") or "").strip()
    addr_type = str(addr.get("address_type") or "Home").strip()
    house_street = ", ".join(p for p in [str(addr.get("house") or "").strip(), str(addr.get("street") or "").strip()] if p)
    landmark = str(addr.get("landmark") or "").strip()
    city_state = ", ".join(p for p in [str(addr.get("city") or "").strip(), str(addr.get("state") or "").strip()] if p)
    pincode = str(addr.get("pincode") or "").strip()
    pin_line = " - ".join(p for p in [city_state, pincode] if p)

    lines = [f"{recipient} ({addr_type})"]
    if phone:
        lines.append(f"Phone: {phone}")
    if house_street:
        lines.append(house_street)
    if landmark:
        lines.append(f"Landmark: {landmark}")
    if pin_line:
        lines.append(pin_line)
    return lines


def build_seller_order_email(
    order: dict[str, Any],
    seller: dict[str, Any],
    seller_items: list[dict[str, Any]],
    *,
    event: str = "placed",
) -> tuple[str, str, str]:
    """Build `(subject, text_body, html_body)` for a seller's portion of an order."""
    order_number = _clean_header(order.get("order_number") or "Order")
    customer_name = _clean_header(order.get("customer_name") or "Customer")
    shop_name = str(seller.get("shop_name") or seller.get("name") or "Seller").strip()
    pay_method = str(order.get("payment_method") or "COD")
    pay_status = str(order.get("payment_status") or "Pending")
    order_status = str(order.get("status") or "Placed")
    est_delivery = str(order.get("estimated_delivery") or "")
    created_at = str(order.get("created_at") or "")
    delivery_fee = int(order.get("delivery_fee") or 0)
    packaging_fee = round(float(order.get("packaging_fee") or 0), 2)
    total_payable = round(float(order.get("total_payable") or 0), 2)

    seller_subtotal = sum(int(it.get("line_total") or 0) for it in seller_items)
    addr_lines = _format_address_lines(order)

    extra_note = str(order.get("_event_note") or "").strip()

    if event == "payment_confirmed":
        subject = _clean_header(f"[TANVIR DRESSES] UPI Payment Confirmed — {order_number} ({_format_inr(seller_subtotal)})")
        headline = "UPI Payment Confirmed — Ready for Dispatch"
        intro = f"Hi {shop_name}, the customer has confirmed online UPI payment for order {order_number}."
    elif event == "cancelled":
        subject = _clean_header(f"[TANVIR DRESSES] Order Cancelled — {order_number} ({pay_status})")
        headline = "Order Cancelled by Customer"
        intro = f"Hi {shop_name}, order {order_number} was cancelled by {customer_name}. Product stock has been restored automatically."
    elif event == "return_requested":
        subject = _clean_header(f"[TANVIR DRESSES] Return Request — {order_number}")
        headline = "Customer Requested Return & Refund"
        intro = f"Hi {shop_name}, {customer_name} requested a return for item(s) in delivered order {order_number}. Review it in Supplier Studio."
    elif event == "exchange_requested":
        subject = _clean_header(f"[TANVIR DRESSES] Exchange Request — {order_number}")
        headline = "Customer Requested Size / Color Exchange"
        intro = f"Hi {shop_name}, {customer_name} requested an exchange for delivered order {order_number}. Review the requested variant in Supplier Studio."
    else:
        subject = _clean_header(f"[TANVIR DRESSES] New Order {order_number} from {customer_name} ({_format_inr(seller_subtotal)})")
        headline = "New Customer Order Received"
        intro = f"Hi {shop_name}, you received a new order on TANVIR DRESSES. Please review the items and customer shipping address below."

    if extra_note:
        intro = f"{intro} {extra_note}"

    item_text_rows = []
    item_html_rows = []
    for it in seller_items:
        title = str(it.get("product_title") or "Product")
        code = str(it.get("product_code") or "")
        size = str(it.get("size") or "Free Size")
        color = str(it.get("color") or "Standard")
        qty = int(it.get("quantity") or 1)
        unit_price = int(it.get("unit_effective_price") or it.get("unit_price") or it.get("line_total") or 0)
        line_total = int(it.get("line_total") or 0)
        ret_label = "Wrong / Defect Only" if it.get("return_type") == "defect_only" else "All Returns"

        item_text_rows.append(
            f"- {title} ({code}) | Size: {size}, Color: {color} | Qty: {qty} x {_format_inr(unit_price)} = {_format_inr(line_total)} [{ret_label}]"
        )
        item_html_rows.append(
            f"""
            <tr>
              <td style="padding:8px 10px;border:1px solid #e7e1dc;"><strong>{html.escape(title)}</strong><br/><span style="color:#6b6461;font-size:12px;">{html.escape(code)} · {html.escape(ret_label)}</span></td>
              <td style="padding:8px 10px;border:1px solid #e7e1dc;">{html.escape(size)} / {html.escape(color)}</td>
              <td style="padding:8px 10px;border:1px solid #e7e1dc;text-align:center;">{qty}</td>
              <td style="padding:8px 10px;border:1px solid #e7e1dc;text-align:right;">{_format_inr(unit_price)}</td>
              <td style="padding:8px 10px;border:1px solid #e7e1dc;text-align:right;"><strong>{_format_inr(line_total)}</strong></td>
            </tr>
            """
        )

    text_lines = [
        headline,
        "=" * len(headline),
        intro,
        "",
        f"Order Number: {order_number}",
        f"Order Date: {created_at or 'Just now'}",
        f"Order Status: {order_status}",
        f"Payment: {pay_method} ({pay_status})",
        f"Estimated Delivery: {est_delivery or 'As scheduled'}",
        "",
        "Deliver To (Customer Address):",
        *addr_lines,
        "",
        "Ordered Items (Your Shop):",
        *item_text_rows,
        "",
        f"Seller Item Total (0% Commission): {_format_inr(seller_subtotal)}",
        f"Customer Order Delivery Fee: {_format_inr(delivery_fee)}",
        f"Customer Order Packaging Fee: {_format_inr(packaging_fee, force_decimals=True)}",
        f"Customer Total Payable: {_format_inr(total_payable, force_decimals=True)}",
        "",
        "Sign in to Supplier Studio (/supplier) to mark this order Packed, Shipped, and Delivered.",
    ]
    text_body = "\n".join(text_lines)

    addr_html = "<br/>".join(html.escape(line) for line in addr_lines)
    html_body = f"""
    <div style="font-family:Segoe UI,Arial,sans-serif;max-width:640px;margin:0 auto;color:#1c1917;background:#ffffff;border:1px solid #e7e1dc;border-radius:12px;overflow:hidden;">
      <div style="background:#6e1d30;color:#ffffff;padding:18px 22px;">
        <div style="font-size:12px;letter-spacing:0.06em;text-transform:uppercase;opacity:0.9;">TANVIR DRESSES · Supplier Notification</div>
        <h2 style="margin:6px 0 0;font-size:20px;">{html.escape(headline)}</h2>
      </div>
      <div style="padding:20px 22px;">
        <p style="margin:0 0 14px;color:#3f3a37;">{html.escape(intro)}</p>
        <div style="background:#fbf4f2;border:1px solid #ebd7d2;border-radius:8px;padding:12px 14px;margin-bottom:16px;font-size:14px;">
          <div><strong>Order #:</strong> {html.escape(order_number)} &nbsp;|&nbsp; <strong>Status:</strong> {html.escape(order_status)}</div>
          <div style="margin-top:4px;"><strong>Payment:</strong> {html.escape(pay_method)} (<strong>{html.escape(pay_status)}</strong>)</div>
          <div style="margin-top:4px;"><strong>Order Date:</strong> {html.escape(created_at or 'Just now')} &nbsp;|&nbsp; <strong>Est. Delivery:</strong> {html.escape(est_delivery or 'As scheduled')}</div>
        </div>

        <div style="border:1px solid #e7e1dc;border-radius:8px;padding:12px 14px;margin-bottom:16px;">
          <div style="font-size:12px;font-weight:700;text-transform:uppercase;color:#6b6461;margin-bottom:6px;">Deliver To (Customer Address)</div>
          <div style="font-size:14px;line-height:1.5;">{addr_html}</div>
        </div>

        <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:16px;">
          <thead>
            <tr style="background:#faf7f5;">
              <th style="padding:8px 10px;border:1px solid #e7e1dc;text-align:left;">Product</th>
              <th style="padding:8px 10px;border:1px solid #e7e1dc;text-align:left;">Variant</th>
              <th style="padding:8px 10px;border:1px solid #e7e1dc;text-align:center;">Qty</th>
              <th style="padding:8px 10px;border:1px solid #e7e1dc;text-align:right;">Price</th>
              <th style="padding:8px 10px;border:1px solid #e7e1dc;text-align:right;">Total</th>
            </tr>
          </thead>
          <tbody>
            {''.join(item_html_rows)}
          </tbody>
        </table>

        <div style="background:#faf7f5;border:1px solid #e7e1dc;border-radius:8px;padding:12px 14px;font-size:13px;">
          <div style="font-size:15px;font-weight:700;color:#4b111f;">Your Seller Payout (0% Commission): {_format_inr(seller_subtotal)}</div>
          <div style="margin-top:6px;color:#6b6461;">
            Order Delivery Fee: {_format_inr(delivery_fee)} &nbsp;·&nbsp;
            Packaging Fee: {_format_inr(packaging_fee, force_decimals=True)} &nbsp;·&nbsp;
            Customer Total Payable: {_format_inr(total_payable, force_decimals=True)}
          </div>
        </div>

        <p style="margin:16px 0 0;font-size:13px;color:#6b6461;">
          Open <strong>Supplier Studio</strong> (<code>/supplier</code>) to advance fulfillment (Placed → Packed → Shipped → Delivered) and print the packing slip.
        </p>
      </div>
    </div>
    """
    return subject, text_body, html_body


def dispatch_email(
    cfg: dict[str, Any],
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
    reply_to: str = "",
    timeout: float = 8.0,
) -> None:
    """Send a MIME text+HTML email through the configured provider."""
    provider = cfg.get("provider")
    recipient = _clean_header(to_email)
    clean_subject = _clean_header(subject)
    from_addr = _clean_header(cfg.get("from_email"))
    clean_reply = _clean_header(reply_to)

    if provider == "resend":
        payload: dict[str, Any] = {
            "from": from_addr,
            "to": [recipient],
            "subject": clean_subject,
            "text": text_body,
            "html": html_body,
        }
        if clean_reply:
            payload["reply_to"] = clean_reply
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {cfg['api_key']}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Resend API error ({exc.code}): {err_body}") from exc
        return

    if provider == "smtp":
        msg = EmailMessage()
        msg["Subject"] = clean_subject
        msg["From"] = from_addr
        msg["To"] = recipient
        if clean_reply:
            msg["Reply-To"] = clean_reply
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")

        host = str(cfg["host"])
        port = int(cfg.get("port") or 587)
        user = str(cfg.get("user") or "")
        password = str(cfg.get("password") or "")
        ctx = ssl.create_default_context()

        if cfg.get("use_ssl"):
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx) as server:
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        return

    raise RuntimeError("No email transport configured.")


def notify_sellers_of_order(
    order: dict[str, Any],
    sellers_by_id: dict[int, dict[str, Any]],
    *,
    event: str = "placed",
    transport: Callable[..., None] | None = None,
) -> list[dict[str, Any]]:
    """Send seller-scoped order details to every seller represented in an order."""
    items_by_seller: dict[int, list[dict[str, Any]]] = {}
    for it in order.get("items") or []:
        sid = int(it["seller_id"])
        items_by_seller.setdefault(sid, []).append(it)

    cfg = get_email_config()
    sender = transport or dispatch_email
    results: list[dict[str, Any]] = []

    for sid, seller_items in items_by_seller.items():
        seller = sellers_by_id.get(sid) or {}
        shop_name = str(seller.get("shop_name") or seller.get("name") or seller_items[0].get("seller_shop_name") or "")
        seller_email = _clean_header(seller.get("email") or "")
        provider = str(cfg.get("provider") or "unconfigured") if cfg else "unconfigured"
        if not seller_email or "@" not in seller_email:
            results.append(
                {
                    "seller_id": sid,
                    "shop_name": shop_name,
                    "recipient_email": seller_email,
                    "event": event,
                    "subject": "",
                    "provider": provider,
                    "status": "no_seller_email",
                }
            )
            continue

        subject, text_body, html_body = build_seller_order_email(
            order,
            seller,
            seller_items,
            event=event,
        )

        if transport is None and not cfg:
            results.append(
                {
                    "seller_id": sid,
                    "shop_name": shop_name,
                    "recipient_email": seller_email,
                    "event": event,
                    "subject": subject,
                    "provider": "unconfigured",
                    "status": "skipped_unconfigured",
                }
            )
            continue

        try:
            sender(
                cfg,
                to_email=seller_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
            )
            results.append(
                {
                    "seller_id": sid,
                    "shop_name": shop_name,
                    "recipient_email": seller_email,
                    "event": event,
                    "subject": subject,
                    "provider": provider,
                    "status": "sent",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "seller_id": sid,
                    "shop_name": shop_name,
                    "recipient_email": seller_email,
                    "event": event,
                    "subject": subject,
                    "provider": provider,
                    "status": "failed",
                    "error": str(exc),
                }
            )
    return results


def send_test_seller_email(
    seller: dict[str, Any],
    *,
    transport: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """Send a sample order alert email to verify SMTP / Resend delivery for a seller."""
    seller_email = _clean_header(seller.get("email") or "")
    if not seller_email or "@" not in seller_email:
        raise ValueError("Add a valid email address on your seller profile first.")

    cfg = get_email_config()
    if transport is None and not cfg:
        raise RuntimeError(
            "Email delivery is not configured yet. Set SMTP_USER & SMTP_PASS (or RESEND_API_KEY) in environment variables."
        )

    sample_order = {
        "order_number": "TD-SAMPLE01",
        "customer_name": "Sample Buyer",
        "customer_phone": "9876543210",
        "shipping_address": {
            "full_name": "Sample Buyer",
            "phone": "9876543210",
            "house": "101 Textile Market",
            "street": "Ring Road",
            "landmark": "Near Main Gate",
            "city": seller.get("shop_city") or "Surat",
            "state": "Gujarat",
            "pincode": "395002",
            "address_type": "Home",
        },
        "payment_method": "COD",
        "payment_status": "Pending COD",
        "status": "Placed",
        "estimated_delivery": "Within 3-5 days",
        "delivery_fee": 40,
        "packaging_fee": 21.75,
        "total_payable": 560.75,
        "created_at": "Test Notification",
    }
    sample_items = [
        {
            "product_title": "Sample Designer Dress",
            "product_code": "TD-TEST",
            "size": "M",
            "color": "Maroon",
            "return_type": "all_returns",
            "quantity": 1,
            "unit_effective_price": 499,
            "line_total": 499,
        }
    ]
    subject, text_body, html_body = build_seller_order_email(
        sample_order,
        seller,
        sample_items,
        event="placed",
    )
    sender = transport or dispatch_email
    sender(cfg, to_email=seller_email, subject=subject, text_body=text_body, html_body=html_body)
    return {"sent": True, "to": seller_email, "provider": cfg.get("provider", "custom"), "subject": subject}
