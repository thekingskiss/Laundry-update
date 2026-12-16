import os
import sqlite3
import mimetypes
import math
from datetime import date, datetime
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, Response, redirect, render_template, render_template_string, request, url_for
from twilio.rest import Client
from staff_analytics import register_staff_pages

mimetypes.add_type("image/webp", ".webp")

load_dotenv()

app = Flask(__name__)
DB = os.getenv("DB_PATH", "laundry.db")
SHOP = os.getenv("SHOP_NAME", "Mum's Love Laundry")

STATUSES = ["Received", "Washing", "Washed", "Ironing", "Ready for pickup", "Completed"]
PAYMENT_METHODS = ["Cash", "MoMo", "Bank transfer", "Card"]
PAYMENT_MOMENTS = ["Drop-off", "Pickup"]
SERVICE_TYPES = ["Wash and iron", "Wash only", "Iron only"]

# Prices transcribed from the supplied Mum's Love Laundry price list (GH₵).
# Items with a range let staff choose the exact unit price for that order.
CATALOG = {
    "Shirt": (10, 10), "T-shirt": (8, 8), "Polo Shirt": (8, 8),
    "Jeans": (15, 15), "Trousers": (10, 10), "Pants": (8, 8), "Shorts": (8, 8),
    "Jacket": (20, 20), "Hoodie": (15, 15), "Sweater": (15, 15),
    "Underwear": (3, 3), "Knicker (Women)": (3, 3), "Blouse": (5, 5),
    "Casual Tops": (5, 5), "Scarf": (3, 3), "Tunic": (20, 20),
    "Office Trouser": (10, 10), "Casual Trousers (Ladies)": (5, 5),
    "Casual Dress (Short)": (5, 5), "Casual Dress (Long)": (10, 10),
    "Skirt (Short)": (3, 3), "Skirt (Long)": (5, 5),
    "Leggings": (5, 5), "African Print (Top & Skirt)": (15, 15),
    "Pajamas": (10, 10), "Nighties": (10, 10),
    "Bedsheet with Pillowcase": (20, 20), "Bedsheet without Pillowcase": (20, 20),
    "Bedsheet (King)": (30, 30), "Bedsheet (Queen)": (25, 25),
    "Bedsheet (Double)": (20, 20), "Bedsheet (Single)": (15, 15),
    "Pillow Case": (5, 5), "Duvet Single": (25, 25), "Duvet Cover (Double)": (40, 40),
    "Duvet Cover (Queen)": (50, 50), "Duvet Cover (King)": (60, 60),
    "Blanket (Student)": (20, 20), "Blanket (Double)": (25, 25),
    "Blanket (Queen)": (30, 30), "Blanket (King)": (35, 35),
    "Towel XL": (30, 30), "Towel Large": (25, 25),
    "Towel Medium": (20, 20), "Towel Small": (10, 10), "Table cloth": (10, 10),
    "Comforter (Student)": (20, 20), "Comforter (Double)": (30, 30),
    "Comforter (Queen)": (40, 40), "Comforter (King)": (80, 80),
    "Suit": (30, 30), "Smock sleeveless": (30, 30), "Smock with sleeves": (35, 35),
    "Kaftan": (20, 20), "Kaftan (Long)": (25, 25), "Jarabier": (20, 20),
    "Kente Cloth (Men's)": (40, 40), "Women's cloth (Sleet & Kaba)": (25, 25),
    "Men's cloth (not Kente)": (35, 35), "Uniform": (15, 15), "Dress Lace": (20, 20),
    "Kaba Lace": (30, 30), "Singlet": (3, 3), "Boxers": (3, 3), "Face Towel": (2, 2),
    "Curtains (Short)": (10, 10), "Curtains (Long)": (15, 15),
    "Office Dress (Female)": (10, 10), "Track Suit": (15, 15),
    "Wedding Dress Large": (150, 150), "Wedding Dress Small": (100, 120),
    "Kaftan (3 Pieces)": (30, 30), "Kaftan (2 Piece)": (20, 20),
    "Sneakers": (20, 20), "Car Seat Covers": (20, 30), "Sofa Covers": (30, 50),
    "Bathroom Mat": (10, 20),
}

CURRENCY = os.getenv("CURRENCY", "GH₵")

BEDSHEET_PRICE = 20
PILLOWCASE_PRICE = 5
PILLOWCASE_FREE_LIMIT = 4
AZAH_PHONE = os.getenv("AZAH_PHONE", "").strip()
SPECIAL_CUSTOMERS = {}
if AZAH_PHONE:
    SPECIAL_CUSTOMERS[AZAH_PHONE] = {
        "name": "Azah",
        "bedsheet_price": 15,
        "pillowcases_free": True,
    }

PAYMENT_NOTE = "Payment is strictly received at drop-off and pickup only."
STORAGE_FEE_PER_DAY = 10.00
STORAGE_GRACE_DAYS = 7

MESSAGES = {
    "Received": "Hi {name}, {shop} has received your laundry (order #{id}). Service: {service}. Items: {items}. Amount to be paid: {amount}.",
    "Washing": "Hi {name}, your laundry (order #{id}) is now being washed. Service: {service}. Items: {items}. Amount to be paid: {amount}.",
    "Washed": "Hi {name}, your laundry (order #{id}) has been washed. Service: {service}. Items: {items}. Amount to be paid: {amount}.",
    "Ironing": "Hi {name}, your laundry (order #{id}) is now being ironed. Service: {service}. Items: {items}. Amount to be paid: {amount}.",
    "Ready for pickup": "Hi {name}, good news! Your laundry (order #{id}) is ready for pickup at {shop}. Service: {service}. Items: {items}. Amount to be paid: {amount}.",
    "Completed": "Hi {name}, thank you for choosing {shop}! Order #{id} is complete. Service: {service}. Items: {items}. Amount paid: {amount}.",
}

twilio_sid = os.getenv("TWILIO_ACCOUNT_SID", "")
twilio_token = os.getenv("TWILIO_AUTH_TOKEN", "")
twilio = Client(twilio_sid, twilio_token) if twilio_sid and twilio_token else None


# ---------- database ----------
def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                amount REAL NOT NULL DEFAULT 0,
                subtotal REAL NOT NULL DEFAULT 0,
                discount REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'Received',
                last_message TEXT DEFAULT '',
                date_received TEXT NOT NULL DEFAULT CURRENT_DATE,
                pickup_date TEXT,
                item TEXT NOT NULL DEFAULT '',
                quantity INTEGER NOT NULL DEFAULT 1,
                whatsapp_consent INTEGER NOT NULL DEFAULT 0,
                paid INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                payment_method TEXT NOT NULL DEFAULT 'Cash',
                payment_reference TEXT,
                payment_moment TEXT,
                paid_at TEXT,
                storage_fee REAL NOT NULL DEFAULT 0,
                handled_by TEXT,
                service_type TEXT NOT NULL DEFAULT 'Wash and iron'
            )"""
        )
        # add the amount column to databases created before this update
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(orders)")]
        if "amount" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN amount REAL NOT NULL DEFAULT 0")
        if "subtotal" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN subtotal REAL NOT NULL DEFAULT 0")
        if "discount" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN discount REAL NOT NULL DEFAULT 0")
        if "date_received" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN date_received TEXT")
        if "pickup_date" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN pickup_date TEXT")
        if "item" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN item TEXT NOT NULL DEFAULT ''")
        if "quantity" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
        if "whatsapp_consent" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN whatsapp_consent INTEGER NOT NULL DEFAULT 0")
        if "paid" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN paid INTEGER NOT NULL DEFAULT 0")
        if "notes" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
        if "payment_method" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN payment_method TEXT NOT NULL DEFAULT 'Cash'")
        if "payment_reference" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN payment_reference TEXT")
        if "payment_moment" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN payment_moment TEXT")
        if "paid_at" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN paid_at TEXT")
        if "storage_fee" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN storage_fee REAL NOT NULL DEFAULT 0")
        if "handled_by" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN handled_by TEXT")
        if "service_type" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN service_type TEXT NOT NULL DEFAULT 'Wash and iron'")
        conn.execute("UPDATE orders SET subtotal=amount WHERE subtotal=0 AND discount=0")
        conn.execute(
            "UPDATE orders SET date_received = date('now', 'localtime') "
            "WHERE date_received IS NULL OR TRIM(date_received) = '' "
            "OR LOWER(TRIM(date_received)) = 'none'"
        )


# ---------- storage fee ----------
def calculate_storage_fee(order, as_of=None):
    """Return fee and chargeable days for an overdue ready-for-pickup order."""
    if order["paid"] or order["status"] != "Ready for pickup" or not order["pickup_date"]:
        return 0.0, 0
    today = as_of or date.today()
    try:
        pickup = date.fromisoformat(order["pickup_date"][:10])
    except (TypeError, ValueError):
        return 0.0, 0
    overdue_days = max(0, (today - pickup).days)
    chargeable_days = max(0, overdue_days - STORAGE_GRACE_DAYS)
    return round(chargeable_days * STORAGE_FEE_PER_DAY, 2), chargeable_days


# ---------- login ----------
def check_auth(u, p):
    return u == os.getenv("STAFF_USER", "admin") and p == os.getenv("STAFF_PASSWORD", "admin")


def requires_login(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        a = request.authorization
        if not a or not check_auth(a.username, a.password):
            return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Staff"'})
        return f(*args, **kwargs)
    return wrapper


# ---------- messaging ----------
def send_update(order):
    """Try WhatsApp first, fall back to SMS. Returns a short result text."""
    if not order["whatsapp_consent"]:
        return "Not sent: customer did not opt in"
    if twilio is None:
        return "Not sent: Twilio is not configured"
    amount = f"{CURRENCY}{order['amount']:,.2f}"
    body = MESSAGES[order["status"]].format(
        name=order["name"], id=order["id"], shop=SHOP, amount=amount,
        items=order["item"], service=order["service_type"],
    )
    if order["storage_fee"]:
        body += f"\nStorage fee: {CURRENCY}{order['storage_fee']:,.2f}"
    body += "\n\n" + PAYMENT_NOTE
    phone = order["phone"]

    try:
        twilio.messages.create(
            body=body,
            from_="whatsapp:" + os.getenv("TWILIO_WHATSAPP_FROM"),
            to="whatsapp:" + phone,
        )
        return "Sent by WhatsApp"
    except Exception as e:
        print("WhatsApp failed:", e)

    try:
        twilio.messages.create(body=body, from_=os.getenv("TWILIO_SMS_FROM"), to=phone)
        return "Sent by SMS"
    except Exception as e:
        print("SMS failed:", e)
        return "FAILED to send"


# ---------- pages ----------
PAGE = """
<!doctype html>
<html><head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ shop }} - Orders</title>
<style>
  :root{font-family:Arial,Helvetica,sans-serif;font-size:16px;line-height:1.45;color:#172b35;--teal:#087f78;--line:#dfe8e6}
  small,.pricing-detail,.field-error,.amount-breakdown,.pay-sub,.tag,.pickup-help,.stat-label{font-size:12px!important}
  body{background:linear-gradient(rgba(8,70,64,.78),rgba(8,70,64,.78)),url("{{ url_for('static', filename='laundry-bg.webp') }}") center/cover no-repeat fixed;color:#fff}
  *{box-sizing:border-box} body{max-width:1250px;margin:0 auto;padding:28px 20px 48px}
  h1{font-size:23px;margin:0 0 22px} h2{font-size:21px;margin:0 0 18px} h3{font-size:18px;margin:0 0 14px}
  .brand-header{display:flex;align-items:center;gap:18px;margin-bottom:22px}.brand-header h1{margin:0}
  .brand-logo{display:block;width:80px;height:45px;object-fit:contain;padding:3px;background:#fff;border-radius:8px}
  .nav-links{display:flex;gap:8px;margin-left:auto}.nav-links a{padding:8px 12px;border:1px solid #b7d9d4;border-radius:999px;background:#fff;color:#17655f;text-decoration:none;font-size:14px;font-weight:650}
  .stats{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px;margin-bottom:24px}
  .stat,.card{background:rgba(255,255,255,.94);backdrop-filter:blur(6px);border:1px solid var(--line);border-radius:14px;box-shadow:0 5px 18px #203b3510;color:#172b35}
  .stat{padding:16px 18px}.stat-label{font-size:13px;color:#637570}.stat-value{font-size:25px;font-weight:750;margin-top:5px;color:#173c3a}
  .card{padding:22px;margin-bottom:26px}.order-layout{display:grid;grid-template-columns:minmax(0,1fr) 255px;gap:22px}
  .order-main{display:grid;gap:16px}.form-section{border:0;border-top:1px solid var(--line);padding:15px 0 0;margin:0;min-width:0}
  .form-section legend{font-weight:700;padding:0 10px 0 0}.field-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
  label{display:grid;gap:6px;font-size:15px;font-weight:650;color:#415651} input,button{font:inherit}
  input{width:100%;padding:10px 11px;border:1px solid #cbd8d5;border-radius:8px;background:#fff;color:#172b35;font-size:15px}
  input:focus{outline:2px solid #77c7c0;border-color:var(--teal)}input:disabled{background:#edf2f0;color:#526661}
  .pickup-help{font-size:12px;font-weight:400;color:#71817d;margin-top:-2px}
  .item-head,.item-row{display:grid;grid-template-columns:minmax(190px,2fr) 76px 120px 120px 40px;gap:9px;align-items:center}
  .item-head{font-size:12px;font-weight:700;color:#657772;padding:0 4px 7px}
  .item-row{margin-bottom:8px}.item-row input{min-width:0}.item-row input[type=number]{text-align:right}
  .cell-stack{display:grid;gap:4px;min-width:0}.item-row .field-error{font-size:10px}
  .pricing-detail{display:block;color:#667772;font-size:10px;line-height:1.25}.pricing-detail:empty{display:none}
  .line-total{text-align:right;font-weight:700;font-variant-numeric:tabular-nums}.icon-button{border:0;background:#fff1f0;color:#bd3d36;border-radius:50%;width:34px;height:34px;font-size:20px;cursor:pointer}
  .quick-picks{display:flex;flex-wrap:wrap;gap:7px;margin:12px 0}.quick-picks button,.outline-button{border:1px solid #a8c7c2;background:#fff;color:#17655f;border-radius:8px;padding:8px 11px;cursor:pointer;font-size:13px}
  .quick-picks button:hover,.outline-button:hover{background:#eaf5f3}.order-summary{background:#edf7f5;border:1px solid #d3e9e5;border-radius:12px;padding:18px;align-self:start;position:sticky;top:16px}
  .summary-label{font-size:13px;color:#536b66}.total{font-size:27px;font-weight:800;color:#0c655f;margin:7px 0 14px;white-space:nowrap}
  .summary-breakdown{display:flex;justify-content:space-between;gap:10px;padding:5px 0;font-size:13px;color:#526661}.summary-breakdown strong{font-variant-numeric:tabular-nums}
  .discount-field{display:grid;gap:5px;margin:10px 0;color:#415651;font-size:13px;font-weight:650}.discount-field input{text-align:right}
  .payment-note{font-size:12px;line-height:1.5;color:#526661;border-top:1px solid #d3e9e5;padding-top:12px}
  .primary-button{width:100%;margin-top:18px;background:var(--teal);color:white;border:0;border-radius:9px;padding:13px 16px;font-weight:750;font-size:15px;cursor:pointer}
  .primary-button:hover{background:#066b66}.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:white}
  table{width:100%;border-collapse:collapse}th,td{padding:11px 12px;text-align:left;font-size:14px;border-bottom:1px solid #e8eeec;vertical-align:middle}
  th{background:#f5f9f8;color:#526661;font-size:12px;position:sticky;top:0;z-index:1}tbody tr:nth-child(even){background:#fafcfb}tbody tr:hover{background:#f0f8f6}
  .amount{text-align:right;font-weight:750;white-space:nowrap;font-variant-numeric:tabular-nums}.amount-breakdown{display:block;color:#667772;font-size:10px;font-weight:500;line-height:1.4}.amount-discount{color:#a24e46}.amount-final{display:block;font-weight:800}.status-form{margin:0}
  .status-select{font-size:12px;font-weight:800;border:1px solid currentColor;border-radius:999px;padding:7px 10px;cursor:pointer;max-width:150px}
  .status-received{background:#fef3c7;color:#92400e}.status-washing{background:#dbeafe;color:#1d4ed8}
  .status-washed{background:#cffafe;color:#0e7490}.status-ironing{background:#ede9fe;color:#6d28d9}
  .status-ready{background:#dcfce7;color:#15803d}.status-completed{background:#e2e8f0;color:#334155}
  .overdue{display:inline-block;background:#ffe4e1;color:#a52c24;border-radius:999px;padding:3px 7px;font-size:11px;font-weight:750;margin-left:5px}
  .tag{font-size:12px;color:#667772}.section-title{display:flex;align-items:center;gap:8px}
  select{appearance:none;border:1.5px solid #b7d9d4;border-radius:10px;padding:8px 32px 8px 12px;background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8'%3E%3Cpath d='M1 1l5 5 5-5' stroke='%230b6b63' stroke-width='2' fill='none'/%3E%3C/svg%3E") no-repeat right 12px center;color:#24413d}
  select:focus{outline:3px solid #9bd6cf;border-color:#0b7f74}
  .pay-methods{display:flex;gap:8px;flex-wrap:wrap}.pay-methods input{position:absolute;opacity:0;width:1px;height:1px}
  .pay-methods label{padding:9px 13px;border:1.5px solid #b7d9d4;border-radius:10px;background:#fff;color:#0b6b63;font-weight:650;cursor:pointer}
  .pay-methods input:checked+label{background:#0b7f74;border-color:#0b7f74;color:#fff}.pay-methods input:focus-visible+label{outline:3px solid #9bd6cf}
  .pay-cell{display:flex;flex-direction:column;gap:5px;align-items:flex-start;min-width:118px}.pay-sub{font-size:11px;color:#6b7c7a}
  .payment-button,.undo-payment{border:0;border-radius:7px;padding:6px 9px;font-size:11px;font-weight:700;cursor:pointer}
  .payment-button{background:#e5f3f1;color:#08776f}.undo-payment{background:#f1f3f2;color:#586763}
  .payment-reference-field[hidden],.dialog-reference-field[hidden]{display:none}
  .no-consent{display:inline-block;color:#667772;background:#edf1f0;padding:4px 7px;border-radius:999px;font-size:11px}
  dialog{border:0;border-radius:14px;padding:24px;max-width:440px;width:calc(100% - 32px);box-shadow:0 18px 60px #102a2855;color:#24413d}
  dialog::backdrop{background:#102a2877}.dialog-actions{display:flex;gap:9px;margin-top:18px}.dialog-actions button{flex:1;padding:11px;border:0;border-radius:8px;font-weight:700;cursor:pointer}
  .dialog-cancel{background:#edf2f1;color:#40534e}.dialog-confirm{background:var(--teal);color:white}.pay-dialog label{display:block;margin:12px 0 6px;font-size:13px;font-weight:650}
  h1,.orders-heading{color:#fff}.consent{display:flex;align-items:center;gap:9px;margin-top:10px;font-weight:500}
  .consent input{width:18px;height:18px;accent-color:var(--teal)}.notes{min-height:72px;resize:vertical;width:100%;font:inherit;border:1.5px solid #b7d9d4;border-radius:10px;padding:10px 12px}
  .table-card{padding:18px}.table-tools{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin-bottom:13px}
  .search-box{max-width:320px}.filter-tabs{display:flex;flex-wrap:wrap;gap:6px}.filter-tab{border:1px solid #cbd8d5;background:#fff;color:#4e625d;border-radius:999px;padding:7px 11px;cursor:pointer;font-size:12px}
  .filter-tab.active{background:var(--teal);border-color:var(--teal);color:#fff}.paid-pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700}
  .paid-pill input{width:16px;height:16px;accent-color:#16864b}.unpaid{color:#9a5d00;background:#fff1cf;border-radius:999px;padding:5px 8px;font-size:11px;font-weight:700}
  .paid{color:#17643a;background:#dff5e7;border-radius:999px;padding:5px 8px;font-size:11px;font-weight:700}
  .print-link{display:inline-block;background:#edf5f3;color:#17655f;border-radius:7px;padding:7px 9px;text-decoration:none;white-space:nowrap}
  .detail-link{color:#08776f;font-weight:750;text-decoration:none}.detail-link:hover{text-decoration:underline}.action-links{display:flex;gap:6px;flex-wrap:wrap}
  .service-label{display:inline-block;color:#08776f;background:#e7f4f1;border-radius:999px;padding:3px 7px;font-size:10px;font-weight:750;white-space:nowrap;margin-bottom:4px}
  .item-preview{max-width:260px;font-size:12px;line-height:1.4}.item-preview-line{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.item-more{display:inline-block;margin-top:3px;color:#08776f;font-size:11px;font-weight:700;text-decoration:none;white-space:nowrap}
  .empty-state{text-align:center;padding:36px 16px;color:#637570}.empty-icon{font-size:32px;margin-bottom:8px}
  .order-pagination{display:flex;justify-content:center;align-items:center;gap:8px;padding:16px 4px 2px}.page-control,.page-dot{width:34px;height:34px;border:1px solid #cbd8d5;border-radius:50%;background:#fff;color:#17655f;cursor:pointer;font-weight:700}.page-dot{font-size:0;width:12px;height:12px;padding:0;background:#d5e2df;border-color:#d5e2df}.page-dot.active{width:24px;height:24px;font-size:12px;color:#fff;background:var(--teal);border-color:var(--teal)}.page-control:disabled{opacity:.4;cursor:default}.page-control[hidden],.order-pagination[hidden]{display:none}
  .field-error{display:none;color:#ba3029;font-size:12px;font-weight:600}.field-error.visible{display:block}.invalid{border-color:#ba3029!important}
  .date-input-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:7px;align-items:center}
  .sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
  @media(max-width:760px){body{padding:18px 12px 100px;background-attachment:scroll}.brand-header{flex-wrap:wrap}.brand-header h1{font-size:21px}.nav-links{position:fixed;bottom:0;left:0;right:0;z-index:50;display:flex;justify-content:space-around;gap:6px;margin:0;padding:8px 8px calc(8px + env(safe-area-inset-bottom));background:rgba(255,255,255,.97);box-shadow:0 -2px 12px #203b3526}.nav-links a{flex:1;text-align:center;white-space:nowrap;padding:8px 5px;font-size:12px}.stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.stat{padding:12px}.stat-value{font-size:21px}.card{padding:16px}.order-layout{grid-template-columns:1fr}.order-summary{position:sticky;bottom:72px;z-index:20;box-shadow:0 -4px 18px #203b3520}.field-grid{grid-template-columns:1fr}.item-head{display:none}.item-row{grid-template-columns:1fr 1fr auto;gap:7px;padding:8px;border:1px solid var(--line);border-radius:10px}.item-row .item-cell{grid-column:1/-1}.item-row .cell-stack:nth-child(2)::before{content:"Qty";font-size:12px}.item-row .cell-stack:nth-child(3)::before{content:"Unit price";font-size:12px}.item-row input{padding:9px 6px;font-size:13px}.line-total{font-size:12px;grid-column:1/3;text-align:right}.item-row .icon-button{grid-column:3;grid-row:2/4}h1{font-size:21px}.brand-logo{width:68px;height:38px}.filter-tabs{flex-wrap:nowrap;overflow-x:auto;max-width:100%;padding-bottom:4px}.filter-tab{flex:0 0 auto}.table-wrap{overflow:visible;border:0;background:transparent}.table-wrap table{width:100%;min-width:0}.table-wrap thead{display:none}.table-wrap tbody{display:grid;gap:10px}.table-wrap tr.order-row{display:block;background:#fff;border:1px solid var(--line);border-radius:14px;padding:10px 12px;box-shadow:0 2px 10px #203b3510}.table-wrap tr.order-row td{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding:7px 0;border-bottom:1px solid #edf2f1;overflow-wrap:anywhere}.table-wrap tr.order-row td::before{flex:0 0 86px;font-weight:700;color:#587571}.table-wrap tr.order-row td:nth-child(1)::before{content:'Order #'}.table-wrap tr.order-row td:nth-child(2)::before{content:'Received'}.table-wrap tr.order-row td:nth-child(3)::before{content:'Pickup'}.table-wrap tr.order-row td:nth-child(4)::before{content:'Customer'}.table-wrap tr.order-row td:nth-child(5)::before{content:'Phone'}.table-wrap tr.order-row td:nth-child(6)::before{content:'Items'}.table-wrap tr.order-row td:nth-child(7)::before{content:'Qty'}.table-wrap tr.order-row td:nth-child(8)::before{content:'Amount'}.table-wrap tr.order-row td:nth-child(9)::before{content:'Status'}.table-wrap tr.order-row td:nth-child(10)::before{content:'Payment'}.table-wrap tr.order-row td:nth-child(11)::before{content:'Message'}.table-wrap tr.order-row td:nth-child(12)::before{content:'Actions'}.table-wrap tr.order-row td:last-child{border:0}.empty-state{display:block!important;width:100%;background:#fff;border-radius:12px}.empty-state::before{content:none!important}.table-wrap tr[hidden]{display:none!important}.table-wrap tr:not(.order-row) td{display:block;width:100%;min-width:0}.payment-button,.undo-payment,.action-links a{min-height:44px}.table-wrap tr.order-row .amount{white-space:normal}}
  @media(max-width:430px){.item-row{grid-template-columns:1fr 1fr auto}}
</style><link rel="stylesheet" href="{{ url_for('static', filename='theme.css') }}"></head><body>
<header class="brand-header"><img class="brand-logo" src="{{ url_for('static', filename='mll-logo.png') }}" alt="Mum's Love Laundry"><h1>{{ shop }} · {{ 'New order' if show_entry else 'Orders' }}</h1><nav class="nav-links" aria-label="Staff pages"><a class="{{ 'active' if show_orders }}" href="{{ url_for('index') }}">Orders</a><a class="{{ 'active' if show_entry }}" href="{{ url_for('new_order') }}">New order</a><a href="{{ url_for('attendance_page') }}">Attendance</a><a href="{{ url_for('analytics_page') }}">Analytics</a></nav></header>
<section class="stats" aria-label="Today's overview" {% if show_entry %}hidden{% endif %}>
  <div class="stat"><div class="stat-label">Orders today</div><div class="stat-value">{{ today_count }}</div></div>
  <div class="stat"><div class="stat-label">Ready for pickup</div><div class="stat-value">{{ ready_count }}</div></div>
  <div class="stat"><div class="stat-label">Due for pickup today</div><div class="stat-value">{{ due_today_count }}</div></div>
  <div class="stat"><div class="stat-label">Expected amount to collect</div><div class="stat-value">{{ currency }}{{ '%.2f'|format(expected_amount) }}</div></div>
  <div class="stat"><div class="stat-label">Collected today</div><div class="stat-value">{{ currency }}{{ '%.2f'|format(collected_today) }}</div><div class="stat-label">{{ collected_by_method|join(' · ') }}</div></div>
</section>
<section class="card" {% if show_orders %}hidden{% endif %}>
<h2>New order</h2>
<form id="new-order-form" method="post" action="{{ url_for('add') }}" novalidate>
  <datalist id="catalog-items">
    {% for name in catalog %}<option value="{{ name }}">{% endfor %}
  </datalist>
  <div class="order-layout">
    <div class="order-main">
      <fieldset class="form-section"><legend>Customer</legend><div class="field-grid">
        <label>Customer name<input id="customer-name" name="name" placeholder="Enter customer name" required><span class="field-error" id="name-error">Enter the customer's name.</span></label>
        <label>Phone number<input id="customer-phone" name="phone" type="tel" inputmode="tel" placeholder="0201234567 or +233201234567" required><span class="field-error" id="phone-error">Enter exactly 10 digits, or use +233 and 9 digits.</span></label>
        <label>Handled by<select name="handled_by"><option value="">Select staff (optional)</option>{% for member in staff_members %}<option value="{{ member.id }}">{{ member.name }}</option>{% endfor %}</select></label>
      </div></fieldset>
      <label class="consent"><input type="checkbox" name="whatsapp_consent" value="1">Customer agrees to receive order updates by WhatsApp/SMS</label>
      <fieldset class="form-section"><legend>Service required</legend><div class="pay-methods service-options" role="radiogroup" aria-label="Laundry service">
        {% for service in service_types %}<input id="service-{{ loop.index }}" type="radio" name="service_type" value="{{ service }}" {{ 'checked' if loop.first }} {{ 'required' if loop.first }}><label for="service-{{ loop.index }}">{{ service }}</label>{% endfor %}
      </div></fieldset>
      <fieldset class="form-section"><legend>Items</legend>
        <div class="item-head"><span>Item</span><span>Qty</span><span>Unit price</span><span>Line total</span><span></span></div>
        <div id="item-rows"></div>
        <span id="pricing-error" class="field-error"></span>
        <div class="quick-picks" aria-label="Quick pick common items">
          <button type="button" data-item="Shirt">Shirt · {{ currency }}10</button>
          <button type="button" data-item="Trousers">Trousers · {{ currency }}10</button>
          <button type="button" data-item="Bedsheet with Pillowcase">Bedsheet · {{ currency }}20</button>
          <button type="button" data-item="Duvet Cover (Double)">Duvet · {{ currency }}40</button>
          <button type="button" data-item="Kente Cloth (Men's)">Kente · {{ currency }}40</button>
        </div>
        <button type="button" class="outline-button" id="add-item">+ Add another item</button>
      </fieldset>
      <fieldset class="form-section" id="payment-section"><legend>Payment</legend>
        <div class="pay-methods" role="radiogroup" aria-label="Payment method">
          {% for method in payment_methods %}<input id="new-pm-{{ loop.index }}" type="radio" name="payment_method" value="{{ method }}" {{ 'checked' if loop.first }}><label for="new-pm-{{ loop.index }}">{% if method == 'Cash' %}💵{% elif method == 'MoMo' %}📱{% elif method == 'Bank transfer' %}🏦{% else %}💳{% endif %} {{ method }}</label>{% endfor %}
        </div>
        <label style="max-width:320px;margin-top:12px">Paid at
          <select name="payment_moment"><option>Drop-off</option><option>Pickup</option></select>
        </label>
        <label class="payment-reference-field" hidden style="max-width:360px">Reference / transaction ID<input name="payment_reference" placeholder="Optional transaction reference"></label>
      </fieldset>
      <fieldset class="form-section"><legend>Dates &amp; notes</legend>
        <label style="max-width:360px">Date received<div class="date-input-row"><input id="date-received" name="date_received" type="date" value="{{ today }}" required><button type="button" class="outline-button" id="received-date-today">Today</button></div>
          <span class="pickup-help">Defaults to today. Choose another date to backdate an order.</span>
          <span class="field-error" id="date-received-error">Choose a date received.</span>
        </label>
        <label style="max-width:320px">Expected pickup<input name="pickup_date" type="date">
          <span class="pickup-help">After 7 days overdue, storage is GH₵10 per day unless a new pickup date is agreed.</span>
        </label>
        <label style="margin-top:12px">Notes (optional)<textarea class="notes" name="notes" placeholder="For example: stain on collar or fragile item"></textarea></label>
      </fieldset>
    </div>
    <aside class="order-summary">
      <div class="summary-breakdown"><span>Items subtotal</span><strong>{{ currency }}<span id="order-subtotal">0.00</span></strong></div>
      <label class="discount-field">Discount ({{ currency }})<input id="order-discount" name="discount" type="number" min="0" step="0.01" value="0.00" inputmode="decimal" aria-describedby="discount-error"><span id="discount-error" class="field-error">Discount cannot exceed the items subtotal.</span></label>
      <div class="summary-breakdown"><span>Discount</span><strong>−{{ currency }}<span id="discount-display">0.00</span></strong></div>
      <div class="summary-label">Total to pay</div>
      <div class="total">{{ currency }}<span id="order-total">0.00</span></div>
      <div class="payment-note">Payment is received at drop-off and pickup only.</div>
      <button class="primary-button" type="submit">Add order</button>
    </aside>
  </div>
</form>
</section>
<h2 class="section-title orders-heading" {% if show_entry %}hidden{% endif %}>Orders</h2>
<section class="card table-card" {% if show_entry %}hidden{% endif %}>
<div class="table-tools">
  <input class="search-box" id="order-search" type="search" placeholder="Search name, phone or order #" aria-label="Search orders">
  <nav class="filter-tabs" aria-label="Filter orders by status">
    <button type="button" class="filter-tab active" data-status="All">All</button>
    <button type="button" class="filter-tab" data-status="Received">Received</button>
    <button type="button" class="filter-tab" data-status="Washing">Washing</button>
    <button type="button" class="filter-tab" data-status="Washed">Washed</button>
    <button type="button" class="filter-tab" data-status="Ironing">Ironing</button>
    <button type="button" class="filter-tab" data-status="Ready for pickup">Ready</button>
    <button type="button" class="filter-tab" data-status="Completed">Completed</button>
  </nav>
  <nav class="filter-tabs" aria-label="Filter orders by payment"><button type="button" class="filter-tab payment-filter active" data-payment="All">All payments</button><button type="button" class="filter-tab payment-filter" data-payment="Unpaid">Unpaid</button><button type="button" class="filter-tab payment-filter" data-payment="Paid">Paid</button></nav>
</div>
<div class="table-wrap">
<table>
<thead><tr><th>#</th><th>Date received</th><th>Expected pickup</th><th>Customer</th><th>Phone</th><th>Item(s)</th><th>Qty</th><th class="amount">Amount</th><th>Status</th><th>Payment</th><th>Last message</th><th>Actions</th></tr></thead>
<tbody>
{% if not orders %}<tr><td colspan="12" class="empty-state"><div class="empty-icon">🧺</div>No orders yet. Add your first one above.</td></tr>{% endif %}
{% for o in orders %}
<tr class="order-row" data-status="{{ o.status }}" data-paid="{{ 'Paid' if o.paid else 'Unpaid' }}" data-search="{{ (o.id|string ~ ' ' ~ o.name ~ ' ' ~ o.phone)|lower }}">
  <td><a class="detail-link" href="{{ url_for('order_detail', order_id=o.id) }}">{{ o.id }}</a></td><td>{{ o.date_received }}</td><td>{{ o.pickup_date or '—' }}{% if o.pickup_date and o.pickup_date < today and o.status != 'Completed' %}<span class="overdue">Overdue</span>{% endif %}</td><td>{{ o.name }}</td><td>{{ o.phone }}</td><td><small class="service-label">{{ o.service_type }}</small><div class="item-preview">{% for line in o.item_preview %}<div class="item-preview-line">{{ line }}</div>{% endfor %}{% if o.more_items_count %}<a class="item-more" href="{{ url_for('order_detail', order_id=o.id) }}">+ {{ o.more_items_count }} more · View details</a>{% endif %}</div></td><td>{{ o.quantity }}</td><td class="amount">{% if o.storage_fee_due %}<small class="amount-breakdown">Order total {{ currency }}{{ '%.2f'|format(o.service_total) }}</small><small class="amount-breakdown amount-discount">Storage fee · {{ o.storage_fee_days }} days +{{ currency }}{{ '%.2f'|format(o.storage_fee_due) }}</small><span class="amount-final">Due {{ currency }}{{ '%.2f'|format(o.total_due) }}</span>{% elif o.discount %}<small class="amount-breakdown">Subtotal {{ currency }}{{ '%.2f'|format(o.subtotal) }}</small><small class="amount-breakdown amount-discount">Discount −{{ currency }}{{ '%.2f'|format(o.discount) }}</small><span class="amount-final">{{ currency }}{{ '%.2f'|format(o.amount) }}</span>{% else %}{{ currency }}{{ '%.2f'|format(o.amount) }}{% endif %}</td>
  <td>
    <form class="status-form" method="post" action="{{ url_for('set_status', order_id=o.id) }}">
      <select class="status-select status-{{ status_classes[o.status] }}" name="status" data-order-id="{{ o.id }}" data-order-paid="{{ o.paid }}" data-order-amount="{{ '%.2f'|format(o.total_due) }}">
        {% for s in statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}
      </select>
    </form>
  </td>
  <td><div class="pay-cell">
    {% if o.paid %}<span class="paid">✓ Paid</span><span class="pay-sub">{{ o.payment_method }}{% if o.payment_moment %} · {{ o.payment_moment }}{% endif %}{% if o.paid_at %} · {{ o.paid_at[:10] }}{% endif %}</span>
    {% if o.payment_reference %}<span class="pay-sub">Ref: {{ o.payment_reference }}</span>{% endif %}
    <form method="post" action="{{ url_for('undo_payment', order_id=o.id) }}" onsubmit="return confirm('Undo this payment record?')"><button class="undo-payment" type="submit">Undo payment</button></form>
    {% else %}<span class="unpaid">● Unpaid</span><span class="pay-sub">Due at pickup</span><button class="payment-button" type="button" data-record-payment data-order-id="{{ o.id }}" data-order-amount="{{ '%.2f'|format(o.total_due) }}" data-method="{{ o.payment_method }}" data-moment="{{ o.payment_moment or 'Pickup' }}" data-reference="{{ o.payment_reference or '' }}">Record payment</button>{% endif %}
  </div></td>
  <td class="tag">{% if o.last_message and o.last_message.startswith('Not sent:') %}<span class="no-consent" title="{{ o.last_message }}">No consent</span>{% else %}{{ o.last_message }}{% endif %}</td>
  <td><div class="action-links"><a class="print-link" href="{{ url_for('order_detail', order_id=o.id) }}">View details</a><a class="print-link" href="{{ url_for('receipt', order_id=o.id) }}" target="_blank">Print receipt</a></div></td>
</tr>
{% endfor %}
<tr id="no-search-results" hidden><td colspan="12" class="empty-state">No matching orders.</td></tr>
</tbody>
</table>
</div>
<nav id="order-pagination" class="order-pagination" aria-label="Order pages" hidden></nav>
</section>
<dialog id="payment-dialog"><form id="payment-dialog-form" class="pay-dialog" method="dialog"><h2 id="payment-dialog-title">Record payment</h2><p id="payment-dialog-warning" hidden></p><input type="hidden" name="order_id"><input type="hidden" name="complete_order" value="0"><label>Amount received</label><input name="amount" type="number" min="0" step="0.01" readonly><label>Payment method</label><div class="pay-methods">{% for method in payment_methods %}<input id="dlg-pm-{{ loop.index }}" type="radio" name="payment_method" value="{{ method }}" {{ 'checked' if loop.first }}><label for="dlg-pm-{{ loop.index }}">{% if method == 'Cash' %}💵{% elif method == 'MoMo' %}📱{% elif method == 'Bank transfer' %}🏦{% else %}💳{% endif %} {{ method }}</label>{% endfor %}</div><label>Paid at</label><div class="pay-methods"><input id="moment-drop" type="radio" name="payment_moment" value="Drop-off" checked><label for="moment-drop">Drop-off</label><input id="moment-pickup" type="radio" name="payment_moment" value="Pickup"><label for="moment-pickup">Pickup</label></div><label class="dialog-reference-field" hidden>Reference / transaction ID<input name="payment_reference" placeholder="Optional transaction reference"></label><div class="dialog-actions"><button class="dialog-cancel" value="cancel">Cancel</button><button class="dialog-confirm" id="payment-confirm" value="confirm">Confirm payment</button></div></form></dialog>
<script>
const catalog = {{ catalog|tojson }};
const rows = document.getElementById('item-rows');
const currency = {{ currency|tojson }};
const priceUrl = {{ url_for('price')|tojson }};
const orderForm = document.getElementById('new-order-form');
const receivedDateInput = document.getElementById('date-received');
const discountInput = document.getElementById('order-discount');
let orderSubtotal = 0;
const todayDate = {{ today|tojson }};
document.getElementById('received-date-today').addEventListener('click', () => {
  receivedDateInput.value = todayDate;
  receivedDateInput.dispatchEvent(new Event('input', { bubbles: true }));
});

function addItemRow(initialItem = '') {
  if (typeof initialItem !== 'string') initialItem = '';
  const row = document.createElement('div');
  row.className = 'item-row';
  const itemCell = document.createElement('div');
  itemCell.className = 'item-cell';
  const item = document.createElement('input');
  item.type = 'search'; item.name = 'item_name[]'; item.className = 'item-search';
  item.setAttribute('list', 'catalog-items');
  item.placeholder = 'Type to search items'; item.autocomplete = 'off'; item.required = true;
  const itemError = document.createElement('span');
  itemError.className = 'field-error'; itemError.textContent = 'Choose an item from the list.';
  const pricingDetail = document.createElement('small');
  pricingDetail.className = 'pricing-detail';
  const quantity = document.createElement('input');
  quantity.type = 'number'; quantity.name = 'item_quantity[]';
  quantity.min = '1'; quantity.step = '1'; quantity.value = '1'; quantity.required = true;
  const quantityCell = document.createElement('div'); quantityCell.className = 'cell-stack';
  const quantityError = document.createElement('span'); quantityError.className = 'field-error';
  quantityError.textContent = 'Enter a quantity of at least 1.';
  quantityCell.append(quantity, quantityError);
  const price = document.createElement('input');
  price.type = 'number'; price.name = 'unit_price[]';
  price.min = '0'; price.step = '0.01'; price.required = true;
  price.setAttribute('aria-label', 'Unit price');
  const priceLabel = document.createElement('span');
  priceLabel.className = 'sr-only';
  const priceCell = document.createElement('div'); priceCell.className = 'cell-stack';
  const priceError = document.createElement('span'); priceError.className = 'field-error';
  priceError.textContent = 'Enter a valid unit price.';
  priceCell.append(priceLabel, price, priceError);
  const subtotal = document.createElement('strong');
  subtotal.className = 'line-total';
  const remove = document.createElement('button');
  remove.type = 'button'; remove.className = 'icon-button'; remove.textContent = '×';
  remove.setAttribute('aria-label', 'Remove item');
  function updatePrice() {
    const known = Object.prototype.hasOwnProperty.call(catalog, item.value);
    const [min, max] = known ? catalog[item.value] : [0, 0];
    price.min = min; price.max = max;
    price.value = known ? min : '';
    price.readOnly = known && min === max;
    priceLabel.textContent = known
      ? (min === max ? 'Unit price' : `Unit price (${currency}${min}–${currency}${max})`)
      : 'Unit price';
    calculateTotal();
  }
  item.addEventListener('input', updatePrice);
  item.addEventListener('change', updatePrice);
  quantity.addEventListener('input', calculateTotal);
  price.addEventListener('input', calculateTotal);
  remove.addEventListener('click', () => { row.remove(); calculateTotal(); });
  itemCell.append(item, itemError, pricingDetail);
  row.append(itemCell, quantityCell, priceCell, subtotal, remove);
  rows.append(row);
  if (initialItem) { item.value = initialItem; updatePrice(); }
  calculateTotal();
}

let priceRequest = 0;
let priceTimer;
function calculateTotal() {
  clearTimeout(priceTimer);
  priceTimer = setTimeout(requestPrice, 120);
}

function updateDiscountTotal() {
  const rawValue = discountInput.value.trim();
  const discount = rawValue === '' ? 0 : Number(rawValue);
  const valid = Number.isFinite(discount) && discount >= 0 && discount <= orderSubtotal;
  const error = document.getElementById('discount-error');
  const message = valid ? '' : `Discount must be between ${currency}0.00 and ${currency}${orderSubtotal.toFixed(2)}.`;
  showFieldError(discountInput, error, message);
  const appliedDiscount = Number.isFinite(discount) ? Math.min(orderSubtotal, Math.max(0, discount)) : 0;
  document.getElementById('order-subtotal').textContent = orderSubtotal.toFixed(2);
  document.getElementById('discount-display').textContent = appliedDiscount.toFixed(2);
  document.getElementById('order-total').textContent = Math.max(0, orderSubtotal - appliedDiscount).toFixed(2);
  return valid;
}
discountInput.addEventListener('input', updateDiscountTotal);

async function requestPrice() {
  const requestId = ++priceRequest;
  const selectedRows = [...rows.querySelectorAll('.item-row')]
    .filter(row => row.querySelector('.item-search').value);
  const error = document.getElementById('pricing-error');
  error.textContent = '';
  error.classList.remove('visible');
  if (!selectedRows.length) {
    orderSubtotal = 0;
    updateDiscountTotal();
    rows.querySelectorAll('.item-row .line-total').forEach(line => line.textContent = `${currency}0.00`);
    return;
  }
  const items = selectedRows.map(row => ({
    name: row.querySelector('.item-search').value,
    qty: row.querySelector('[name="item_quantity[]"]').value,
    unit_price: row.querySelector('[name="unit_price[]"]').value,
  }));
  try {
    const response = await fetch(priceUrl, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        items,
        phone: document.getElementById('customer-phone').value,
        name: document.getElementById('customer-name').value,
      }),
    });
    const result = await response.json();
    if (requestId !== priceRequest) return;
    if (!response.ok) throw new Error(result.error || 'Could not calculate this order.');
    selectedRows.forEach((row, index) => {
      const priced = result.rows[index];
      row.querySelector('[name="unit_price[]"]').value = priced.unit_price.toFixed(2);
      row.querySelector('.line-total').textContent = `${currency}${priced.amount.toFixed(2)}`;
      const detail = row.querySelector('.pricing-detail');
      const repeatedUnitPrice = `${currency}${priced.unit_price.toFixed(2)} each`;
      detail.textContent = priced.detail === repeatedUnitPrice ? '' : priced.detail;
    });
    orderSubtotal = result.total;
    updateDiscountTotal();
  } catch (problem) {
    if (requestId !== priceRequest) return;
    error.textContent = problem.message;
    error.classList.add('visible');
  }
}

document.getElementById('customer-phone').addEventListener('input', calculateTotal);
document.getElementById('customer-name').addEventListener('input', calculateTotal);

function updateReferenceVisibility(container, selector) {
  const selected = container.querySelector('input[name="payment_method"]:checked')?.value;
  const field = container.querySelector(selector);
  if (field) field.hidden = !['MoMo', 'Bank transfer'].includes(selected);
}
const newPaymentSection = document.getElementById('payment-section');
document.querySelectorAll('#new-order-form input[name="payment_method"]').forEach(input => input.addEventListener('change', () => updateReferenceVisibility(newPaymentSection, '.payment-reference-field')));
updateReferenceVisibility(newPaymentSection, '.payment-reference-field');

const paymentDialog = document.getElementById('payment-dialog');
const paymentDialogForm = document.getElementById('payment-dialog-form');
document.querySelectorAll('[data-record-payment]').forEach(button => button.addEventListener('click', () => {
  paymentDialogForm.elements.order_id.value = button.dataset.orderId;
  paymentDialogForm.elements.amount.value = button.dataset.orderAmount;
  paymentDialogForm.elements.complete_order.value = '0';
  paymentDialogForm.querySelector(`input[name="payment_method"][value="${CSS.escape(button.dataset.method)}"]`).checked = true;
  document.getElementById('payment-dialog-title').textContent = 'Record payment';
  document.getElementById('payment-dialog-warning').hidden = true;
  paymentDialogForm.querySelector('#payment-confirm').textContent = 'Confirm payment';
  paymentDialogForm.querySelector(`input[name="payment_moment"][value="${CSS.escape(button.dataset.moment)}"]`).checked = true;
  paymentDialogForm.elements.payment_reference.value = button.dataset.reference;
  updateReferenceVisibility(paymentDialogForm, '.dialog-reference-field');
  paymentDialog.showModal();
}));
paymentDialogForm.querySelectorAll('input[name="payment_method"]').forEach(input => input.addEventListener('change', () => updateReferenceVisibility(paymentDialogForm, '.dialog-reference-field')));
paymentDialogForm.addEventListener('close', async () => {
  if (paymentDialog.returnValue !== 'confirm') return;
  const id = paymentDialogForm.elements.order_id.value;
  const body = new URLSearchParams(new FormData(paymentDialogForm));
  const response = await fetch(`/payment/${id}`, {method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded'}, body});
  if (response.ok) location.reload(); else alert(await response.text());
});
document.querySelectorAll('.status-select').forEach(select => select.addEventListener('change', () => {
  if (select.value === 'Completed' && select.dataset.orderPaid !== '1') {
    paymentDialogForm.elements.order_id.value = select.dataset.orderId;
    paymentDialogForm.elements.amount.value = select.dataset.orderAmount;
    paymentDialogForm.elements.complete_order.value = '1';
    const orderRow = select.closest('tr');
    const paymentButton = orderRow.querySelector('[data-record-payment]');
    if (paymentButton) {
      paymentDialogForm.querySelector(`input[name="payment_method"][value="${CSS.escape(paymentButton.dataset.method)}"]`).checked = true;
      paymentDialogForm.querySelector(`input[name="payment_moment"][value="${CSS.escape(paymentButton.dataset.moment)}"]`).checked = true;
      paymentDialogForm.elements.payment_reference.value = paymentButton.dataset.reference;
    }
    document.getElementById('payment-dialog-title').textContent = 'Unpaid order';
    const warning = document.getElementById('payment-dialog-warning');
    warning.textContent = `This order is unpaid (${currency}${Number(select.dataset.orderAmount).toFixed(2)}). Record payment and complete?`;
    warning.hidden = false;
    paymentDialogForm.querySelector('#payment-confirm').textContent = 'Record payment & complete';
    paymentDialog.showModal();
    select.value = select.closest('form').querySelector('option[selected]')?.value || 'Received';
    return;
  }
  select.form.submit();
}));

document.getElementById('add-item').addEventListener('click', () => addItemRow());
document.querySelectorAll('.quick-picks [data-item]').forEach(button => {
  button.addEventListener('click', () => {
    const blank = [...rows.querySelectorAll('.item-search')].find(input => !input.value);
    if (blank) {
      blank.value = button.dataset.item;
      blank.dispatchEvent(new Event('input'));
    } else {
      addItemRow(button.dataset.item);
    }
  });
});
addItemRow();

function showFieldError(input, error, message) {
  error.textContent = message;
  error.classList.toggle('visible', Boolean(message));
  input.classList.toggle('invalid', Boolean(message));
}

orderForm.addEventListener('submit', event => {
  let valid = true;
  const name = document.getElementById('customer-name');
  const phone = document.getElementById('customer-phone');
  const phoneDigits = phone.value.replace(/[^0-9]/g, '');
  const nameError = name.value.trim() ? '' : "Enter the customer's name.";
  const phoneValid = (phoneDigits.length === 10 && phoneDigits.startsWith('0'))
    || (phoneDigits.length === 12 && phoneDigits.startsWith('233'));
  const phoneError = phoneValid ? '' : 'Enter exactly 10 digits, or use +233 and 9 digits.';
  showFieldError(name, document.getElementById('name-error'), nameError);
  showFieldError(phone, document.getElementById('phone-error'), phoneError);
  valid = !nameError && !phoneError;
  if (!updateDiscountTotal()) valid = false;
  const receivedDateError = receivedDateInput.value ? '' : 'Choose a date received.';
  showFieldError(receivedDateInput, document.getElementById('date-received-error'), receivedDateError);
  if (receivedDateError) valid = false;
  rows.querySelectorAll('.item-row').forEach(row => {
    const item = row.querySelector('.item-search');
    const error = row.querySelector('.field-error');
    const known = Object.prototype.hasOwnProperty.call(catalog, item.value);
    const itemMessage = known ? '' : 'Choose an item from the list.';
    showFieldError(item, error, itemMessage);
    const quantity = row.querySelector('[name="item_quantity[]"]');
    const quantityError = quantityCellError(row);
    const quantityMessage = Number.isInteger(Number(quantity.value)) && Number(quantity.value) >= 1
      ? '' : 'Enter a quantity of at least 1.';
    showFieldError(quantity, quantityError, quantityMessage);
    const price = row.querySelector('[name="unit_price[]"]');
    const [minPrice, maxPrice] = known ? catalog[item.value] : [0, 0];
    const priceValue = Number(price.value);
    const serverPricedItem = item.value === 'Bedsheet with Pillowcase' || item.value === 'Pillow Case';
    const validPrice = serverPricedItem || (priceValue >= minPrice && priceValue <= maxPrice);
    const priceMessage = known && Number.isFinite(priceValue) && priceValue >= 0 && validPrice
      ? '' : 'Enter a valid unit price.';
    showFieldError(price, priceCellError(row), priceMessage);
    if (itemMessage || quantityMessage || priceMessage) valid = false;
  });
  if (!valid) event.preventDefault();
});

function quantityCellError(row) { return row.children[1].querySelector('.field-error'); }
function priceCellError(row) { return row.children[2].querySelector('.field-error'); }

let activeStatus = 'All';
let activePayment = 'All';
let currentOrderPage = 0;
const ordersPerPage = 10;
document.getElementById('order-search').addEventListener('input', () => { currentOrderPage = 0; filterOrders(); });
document.querySelectorAll('[aria-label="Filter orders by status"] .filter-tab').forEach(tab => tab.addEventListener('click', () => {
  document.querySelector('[aria-label="Filter orders by status"] .filter-tab.active')?.classList.remove('active');
  tab.classList.add('active');
  activeStatus = tab.dataset.status;
  currentOrderPage = 0;
  filterOrders();
}));
document.querySelectorAll('.payment-filter').forEach(tab => tab.addEventListener('click', () => {
  document.querySelectorAll('.payment-filter').forEach(button => button.classList.remove('active'));
  tab.classList.add('active'); activePayment = tab.dataset.payment; currentOrderPage = 0; filterOrders();
}));
function filterOrders() {
  const query = document.getElementById('order-search').value.trim().toLowerCase();
  const matches = [...document.querySelectorAll('.order-row')].filter(row => {
    return (activeStatus === 'All' || row.dataset.status === activeStatus)
      && (activePayment === 'All' || row.dataset.paid === activePayment)
      && row.dataset.search.includes(query);
  });
  const pageCount = Math.ceil(matches.length / ordersPerPage);
  currentOrderPage = Math.min(currentOrderPage, Math.max(0, pageCount - 1));
  const pageRows = new Set(matches.slice(currentOrderPage * ordersPerPage, (currentOrderPage + 1) * ordersPerPage));
  document.querySelectorAll('.order-row').forEach(row => { row.hidden = !pageRows.has(row); });
  const noResults = document.getElementById('no-search-results');
  if (noResults) noResults.hidden = matches.length !== 0;
  renderOrderPagination(pageCount, matches.length);
}
function renderOrderPagination(pageCount, resultCount) {
  const pagination = document.getElementById('order-pagination');
  pagination.replaceChildren();
  pagination.hidden = false;
  if (!resultCount) return;
  pagination.hidden = false;
  const previous = document.createElement('button');
  previous.type = 'button'; previous.className = 'page-control'; previous.textContent = '‹';
  previous.setAttribute('aria-label', 'Previous page'); previous.disabled = currentOrderPage === 0;
  previous.addEventListener('click', () => { currentOrderPage--; filterOrders(); });
  pagination.append(previous);
  for (let page = 0; page < Math.max(pageCount, 1); page++) {
    const dot = document.createElement('button');
    dot.type = 'button'; dot.className = `page-dot${page === currentOrderPage ? ' active' : ''}`;
    dot.textContent = String(page + 1); dot.setAttribute('aria-label', `Page ${page + 1}`);
    dot.setAttribute('aria-current', page === currentOrderPage ? 'page' : 'false');
    dot.addEventListener('click', () => { currentOrderPage = page; filterOrders(); });
    pagination.append(dot);
  }
  const next = document.createElement('button');
  next.type = 'button'; next.className = 'page-control'; next.textContent = '›';
  next.setAttribute('aria-label', 'Next page'); next.disabled = currentOrderPage >= pageCount - 1;
  next.addEventListener('click', () => { currentOrderPage++; filterOrders(); });
  pagination.append(next);
}
filterOrders();
</script>
</body></html>
"""


def clean_phone(p):
    p = p.strip().replace(" ", "").replace("-", "")
    if p.startswith("00"):
        p = "+" + p[2:]
    if p.startswith("0"):  # Ghana local format -> international
        p = "+233" + p[1:]
    if not p.startswith("+"):
        p = "+" + p
    return p


def price_order(items, phone, customer_name=""):
    """Price items using a registered phone match or an exact special-customer name."""
    phone = (phone or "").strip()
    special = SPECIAL_CUSTOMERS.get(clean_phone(phone), {}) if phone else {}
    if not special and customer_name:
        normalized_name = " ".join(customer_name.split()).casefold()
        special = next(
            (
                customer
                for customer in SPECIAL_CUSTOMERS.values()
                if normalized_name == customer["name"].casefold()
            ),
            {},
        )
    rows = []
    descriptions = []
    total = 0.0
    total_quantity = 0
    pillowcase_free_remaining = PILLOWCASE_FREE_LIMIT

    if not items:
        raise ValueError("Add at least one item.")

    for item in items:
        name = item.get("name", "")
        if name not in CATALOG:
            raise ValueError("Choose an item from the catalog.")
        try:
            quantity = int(item.get("qty", 0))
        except (TypeError, ValueError):
            raise ValueError("Each item quantity must be a whole number.")
        if quantity < 1:
            raise ValueError("Each item quantity must be at least 1.")

        detail = ""
        if name == "Bedsheet with Pillowcase":
            unit_price = float(special.get("bedsheet_price", BEDSHEET_PRICE))
            amount = quantity * unit_price
            detail = (
                f"{special['name']} special rate: {CURRENCY}{unit_price:.2f} each"
                if special else f"{CURRENCY}{unit_price:.2f} each"
            )
            descriptions.append(
                f"{name} x {quantity} ({CURRENCY}{unit_price:.2f} each) = {CURRENCY}{amount:.2f}"
            )
        elif name == "Pillow Case":
            if special.get("pillowcases_free"):
                free_quantity = quantity
                charged_quantity = 0
            else:
                free_quantity = min(quantity, pillowcase_free_remaining)
                pillowcase_free_remaining -= free_quantity
                charged_quantity = quantity - free_quantity
            unit_price = float(PILLOWCASE_PRICE)
            amount = charged_quantity * unit_price
            detail = (
                f"{free_quantity} included; {charged_quantity} extra at "
                f"{CURRENCY}{unit_price:.2f} each"
            )
            if free_quantity:
                descriptions.append(
                    f"Pillowcase ({free_quantity} included) = {CURRENCY}0.00"
                )
            if charged_quantity:
                descriptions.append(
                    f"Pillowcase ({charged_quantity} extra x {CURRENCY}{unit_price:.2f}) "
                    f"= {CURRENCY}{amount:.2f}"
                )
        else:
            try:
                unit_price = float(item.get("unit_price", 0))
            except (TypeError, ValueError):
                raise ValueError("Enter a valid unit price for each item.")
            min_price, max_price = CATALOG[name]
            if not min_price <= unit_price <= max_price:
                raise ValueError("The unit price is outside the catalog price range.")
            amount = quantity * unit_price
            detail = f"{CURRENCY}{unit_price:.2f} each"
            descriptions.append(
                f"{name} x {quantity} ({CURRENCY}{unit_price:.2f} each) = {CURRENCY}{amount:.2f}"
            )

        rows.append({
            "name": name,
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": amount,
            "detail": detail,
        })
        total += amount
        total_quantity += quantity

    return {
        "rows": rows,
        "summary": "; ".join(descriptions),
        "total": total,
        "quantity": total_quantity,
    }


@app.route("/price", methods=["POST"])
@requires_login
def price():
    data = request.get_json(silent=True) or {}
    try:
        result = price_order(
            data.get("items", []), data.get("phone", ""), data.get("name", "")
        )
    except ValueError as error:
        return {"error": str(error)}, 400
    return result


@app.route("/new", endpoint="new_order")
@app.route("/")
@requires_login
def index():
    show_entry = request.path == "/new"
    show_orders = not show_entry
    today = date.today().isoformat()
    with db() as conn:
        staff_members = conn.execute("SELECT id, name FROM staff WHERE active=1 ORDER BY name COLLATE NOCASE").fetchall()
        orders = conn.execute(
            "SELECT * FROM orders "
            "ORDER BY date_received DESC, id DESC"
        ).fetchall()
    today_count = sum(1 for order in orders if order["date_received"] == today)
    ready_count = sum(1 for order in orders if order["status"] == "Ready for pickup")
    due_today_count = sum(
        1 for order in orders
        if order["pickup_date"] == today and order["status"] != "Completed"
    )
    expected_amount = sum(
        order["amount"] + calculate_storage_fee(order)[0]
        for order in orders if not order["paid"]
    )
    collected_orders = [order for order in orders if order["paid"] and order["paid_at"] and order["paid_at"][:10] == today]
    collected_today = sum(order["amount"] for order in collected_orders)
    collected_by_method = [
        f"{method} {CURRENCY}{sum(order['amount'] for order in collected_orders if order['payment_method'] == method):.2f}"
        for method in PAYMENT_METHODS
        if any(order["payment_method"] == method for order in collected_orders)
    ] or ["No payments recorded today"]
    order_views = []
    for order in orders:
        order_view = dict(order)
        item_lines = [line.strip() for line in (order["item"] or "").split(";") if line.strip()]
        order_view["item_preview"] = item_lines[:3]
        order_view["more_items_count"] = max(0, len(item_lines) - 3)
        live_storage_fee, live_storage_days = calculate_storage_fee(order)
        order_view["storage_fee_due"] = order["storage_fee"] if order["paid"] else live_storage_fee
        order_view["storage_fee_days"] = (
            round(order["storage_fee"] / STORAGE_FEE_PER_DAY) if order["paid"] else live_storage_days
        )
        order_view["service_total"] = order["amount"] - (order["storage_fee"] if order["paid"] else 0)
        order_view["total_due"] = order["amount"] + live_storage_fee
        order_views.append(order_view)
    return render_template_string(
        PAGE, orders=order_views, statuses=STATUSES, payment_methods=PAYMENT_METHODS,
        service_types=SERVICE_TYPES,
        shop=SHOP, currency=CURRENCY,
        catalog=CATALOG, today=today, today_count=today_count, staff_members=staff_members,
        ready_count=ready_count, due_today_count=due_today_count,
        expected_amount=expected_amount, collected_today=collected_today,
        collected_by_method=collected_by_method,
        status_classes={"Received": "received", "Washing": "washing",
                        "Washed": "washed", "Ironing": "ironing",
                        "Ready for pickup": "ready", "Completed": "completed"},
        show_entry=show_entry, show_orders=show_orders,
    )


@app.route("/add", methods=["POST"])
@requires_login
def add():
    customer_name = request.form.get("name", "").strip()
    service_type = request.form.get("service_type", "")
    payment_method = request.form.get("payment_method", "Cash")
    raw_phone = request.form.get("phone", "").strip()
    phone_digits = "".join(character for character in raw_phone if character.isdigit())
    phone_valid = (len(phone_digits) == 10 and phone_digits.startswith("0")) or (
        len(phone_digits) == 12 and phone_digits.startswith("233")
    )
    if not customer_name:
        return "Customer name is required.", 400
    if service_type not in SERVICE_TYPES:
        return "Choose a laundry service.", 400
    if not phone_valid:
        return "Enter exactly 10 digits, or use +233 and 9 digits.", 400
    if payment_method not in PAYMENT_METHODS:
        return "Choose a valid payment method.", 400
    received_value = request.form.get("date_received", "").strip()
    if not received_value:
        received_date = date.today().isoformat()
    else:
        try:
            received_date = date.fromisoformat(received_value).isoformat()
        except ValueError:
            return "Choose a valid date received.", 400

    names = request.form.getlist("item_name[]")
    quantities = request.form.getlist("item_quantity[]")
    prices = request.form.getlist("unit_price[]")
    if not names or len(names) != len(quantities) or len(names) != len(prices):
        return "Please add at least one valid item.", 400

    try:
        pricing = price_order(
            [
                {"name": name, "qty": quantity, "unit_price": price}
                for name, quantity, price in zip(names, quantities, prices)
            ],
            raw_phone,
            customer_name,
        )
    except ValueError as error:
        return str(error), 400

    try:
        discount = float(request.form.get("discount", "0") or 0)
    except (TypeError, ValueError):
        return "Enter a valid discount amount.", 400
    subtotal = round(float(pricing["total"]), 2)
    if not math.isfinite(discount) or discount < 0 or discount > subtotal:
        return "Discount must be a valid amount between zero and the items subtotal.", 400
    discount = round(discount, 2)
    order_total = round(subtotal - discount, 2)

    with db() as conn:
        handled_by = request.form.get("handled_by", "").strip() or None
        if handled_by:
            member = conn.execute("SELECT id FROM staff WHERE id=? AND active=1", (handled_by,)).fetchone()
            if member is None:
                return "Choose an active staff member.", 400
        cur = conn.execute(
            "INSERT INTO orders (name, phone, item, quantity, amount, subtotal, discount, date_received, pickup_date, "
            "whatsapp_consent, notes, payment_method, payment_moment, payment_reference, handled_by, service_type) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                customer_name,
                clean_phone(raw_phone),
                pricing["summary"],
                pricing["quantity"],
                order_total,
                subtotal,
                discount,
                received_date,
                request.form.get("pickup_date") or None,
                1 if request.form.get("whatsapp_consent") == "1" else 0,
                request.form.get("notes", "").strip(),
                payment_method,
                request.form.get("payment_moment", "Pickup") if request.form.get("payment_moment", "Pickup") in PAYMENT_MOMENTS else "Pickup",
                request.form.get("payment_reference", "").strip()[:120] or None,
                handled_by,
                service_type,
            ),
        )
        order = conn.execute("SELECT * FROM orders WHERE id=?", (cur.lastrowid,)).fetchone()
        result = send_update(order)
        conn.execute("UPDATE orders SET last_message=? WHERE id=?", (result, order["id"]))
    return redirect(url_for("index"))


@app.route("/status/<int:order_id>", methods=["POST"])
@requires_login
def set_status(order_id):
    status = request.form.get("status")
    if status not in STATUSES:
        return "Unknown order status.", 400
    with db() as conn:
        order = conn.execute("SELECT paid FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            return "Order not found.", 404
        if status == "Completed" and not order["paid"]:
            return "Record payment before completing this order.", 409
        conn.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        result = send_update(order)
        conn.execute("UPDATE orders SET last_message=? WHERE id=?", (result, order_id))
    return redirect(url_for("index"))


@app.route("/payment/<int:order_id>", methods=["POST"])
@requires_login
def record_payment(order_id):
    payment_method = request.form.get("payment_method", "")
    payment_moment = request.form.get("payment_moment", "")
    if payment_method not in PAYMENT_METHODS or payment_moment not in PAYMENT_MOMENTS:
        return "Choose a valid payment method and payment moment.", 400
    reference = request.form.get("payment_reference", "").strip()[:120]
    complete_order = request.form.get("complete_order") == "1"
    with db() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            return "Order not found.", 404
        if order["paid"]:
            return "This order is already paid.", 409
        storage_fee, _ = calculate_storage_fee(order)
        paid_at = datetime.now().isoformat(timespec="seconds")
        status = "Completed" if complete_order else order["status"]
        conn.execute(
            "UPDATE orders SET paid=1, amount=amount+?, storage_fee=?, payment_method=?, payment_moment=?, payment_reference=?, paid_at=?, status=? WHERE id=?",
            (storage_fee, storage_fee, payment_method, payment_moment, reference or None, paid_at, status, order_id),
        )
        if complete_order:
            updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            result = send_update(updated)
            conn.execute("UPDATE orders SET last_message=? WHERE id=?", (result, order_id))
    return "Payment recorded.", 200


@app.route("/payment/<int:order_id>/undo", methods=["POST"])
@requires_login
def undo_payment(order_id):
    with db() as conn:
        order = conn.execute("SELECT id, status, storage_fee FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            return "Order not found.", 404
        conn.execute(
            "UPDATE orders SET paid=0, amount=amount-storage_fee, storage_fee=0, payment_moment=NULL, payment_reference=NULL, paid_at=NULL, "
            "status=CASE WHEN status='Completed' THEN 'Ready for pickup' ELSE status END WHERE id=?",
            (order_id,),
        )
        if order["status"] == "Completed":
            updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            result = send_update(updated)
            conn.execute("UPDATE orders SET last_message=? WHERE id=?", (result, order_id))
    return redirect(url_for("index"))


@app.route("/order/<int:order_id>")
@requires_login
def order_detail(order_id):
    with db() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            return "Order not found.", 404
        staff_name = None
        if order["handled_by"]:
            member = conn.execute(
                "SELECT name FROM staff WHERE id=?", (order["handled_by"],)
            ).fetchone()
            staff_name = member["name"] if member else "Staff member no longer active"
    item_lines = [line.strip() for line in (order["item"] or "").split(";") if line.strip()]
    pickup_overdue = bool(
        order["pickup_date"] and order["pickup_date"] < date.today().isoformat()
        and order["status"] != "Completed"
    )
    live_storage_fee, storage_fee_days = calculate_storage_fee(order)
    storage_fee_due = order["storage_fee"] if order["paid"] else live_storage_fee
    if order["paid"]:
        storage_fee_days = round(order["storage_fee"] / STORAGE_FEE_PER_DAY)
    return render_template(
        "order_detail.html", order=order, item_lines=item_lines,
        staff_name=staff_name, shop=SHOP, currency=CURRENCY,
        pickup_overdue=pickup_overdue,
        storage_fee_due=storage_fee_due, storage_fee_days=storage_fee_days,
        service_total=order["amount"] - (order["storage_fee"] if order["paid"] else 0),
        total_due=order["amount"] + live_storage_fee,
        status_class={"Received": "received", "Washing": "washing", "Washed": "washed",
                      "Ironing": "ironing", "Ready for pickup": "ready", "Completed": "completed"}.get(order["status"], "received"),
    )


@app.post("/order/<int:order_id>/pickup-date")
@requires_login
def update_pickup_date(order_id):
    value = request.form.get("pickup_date", "").strip()
    try:
        date.fromisoformat(value)
    except ValueError:
        return "Choose a valid agreed pickup date.", 400
    with db() as conn:
        order = conn.execute("SELECT date_received FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None:
            return "Order not found.", 404
        if value < order["date_received"][:10]:
            return "Pickup date cannot be before the date received.", 400
        conn.execute("UPDATE orders SET pickup_date=? WHERE id=?", (value, order_id))
    return redirect(url_for("order_detail", order_id=order_id))


@app.route("/receipt/<int:order_id>")
@requires_login
def receipt(order_id):
    with db() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        return "Order not found.", 404
    live_storage_fee, storage_fee_days = calculate_storage_fee(order)
    storage_fee_due = order["storage_fee"] if order["paid"] else live_storage_fee
    if order["paid"]:
        storage_fee_days = round(order["storage_fee"] / STORAGE_FEE_PER_DAY)
    service_total = order["amount"] - (order["storage_fee"] if order["paid"] else 0)
    total_due = order["amount"] + live_storage_fee
    receipt_text = "\n".join([
        f"Receipt from {SHOP}",
        f"Order #{order['id']}",
        f"Date received: {order['date_received']}",
        f"Customer: {order['name']}",
        f"Service: {order['service_type']}",
        f"Items: {order['item']}",
        *([f"Subtotal: {CURRENCY}{order['subtotal']:,.2f}"] if order["discount"] else []),
        *([f"Discount: -{CURRENCY}{order['discount']:,.2f}"] if order["discount"] else []),
        *([f"Order total: {CURRENCY}{service_total:,.2f}"] if storage_fee_due else []),
        *([f"Shelf storage fee: {CURRENCY}{storage_fee_due:,.2f} ({storage_fee_days} days)"] if storage_fee_due else []),
        f"Total due: {CURRENCY}{total_due:,.2f}",
        f"Payment: {'Paid by' if order['paid'] else 'Unpaid'} {order['payment_method']}",
        *([f"Paid at: {order['payment_moment']}"] if order['paid'] and order['payment_moment'] else []),
        *([f"Payment date: {order['paid_at'][:10]}"] if order['paid'] and order['paid_at'] else []),
        *([f"Reference: {order['payment_reference']}"] if order['paid'] and order['payment_reference'] else []),
        *([f"Expected pickup: {order['pickup_date']}"] if order['pickup_date'] else []),
        *([f"Notes: {order['notes']}"] if order['notes'] else []),
        f"Storage fee: {CURRENCY}{STORAGE_FEE_PER_DAY:,.2f} per day after 7 days overdue unless a new pickup date is agreed.",
        "Payment is received at drop-off and pickup only.",
    ])
    return render_template_string("""
<!doctype html><html><head><meta charset="utf-8"><title>Receipt #{{ order.id }}</title>
<style>body{font:16px/1.5 Arial,Helvetica,sans-serif;max-width:360px;margin:24px auto;padding:16px;color:#172b35}
.receipt-logo{display:block;width:120px;height:auto;max-height:68px;object-fit:contain;margin:0 auto 12px}
h1{text-align:center;font-size:20px}.rule{border-top:1px dashed #777;margin:14px 0}.line{display:flex;justify-content:space-between;gap:12px;margin:8px 0}
.notes{font-size:12px;color:#555}button{width:100%;padding:10px;background:#087f78;color:white;border:0;border-radius:7px;font-size:15px}
.share{margin:14px 0}.share label{display:flex;gap:8px;align-items:flex-start;font-size:12px;margin-bottom:10px}.share-actions{display:flex;gap:8px}.share-actions button{cursor:pointer}.share-actions button:disabled{opacity:.45;cursor:not-allowed}.share-actions .sms{background:#435a72}
@media print{button{display:none}body{margin:0 auto}}</style></head>
<body><img class="receipt-logo" src="{{ url_for('static', filename='mll-logo.png') }}" alt="Mum's Love Laundry"><h1>Receipt from {{ shop }}</h1><div class="line"><b>Order #{{ order.id }}</b><span>{{ order.date_received }}</span></div>
<div>{{ order.name }} · {{ order.phone }}</div><div class="rule"></div>
<div><b>Service:</b> {{ order.service_type }}</div><div>{{ order.item }}</div>
{% if order.discount %}<div class="line"><span>Subtotal</span><span>{{ currency }}{{ '%.2f'|format(order.subtotal) }}</span></div><div class="line"><span>Discount</span><span>−{{ currency }}{{ '%.2f'|format(order.discount) }}</span></div>{% endif %}
{% if storage_fee_due %}<div class="line"><span>Order total</span><span>{{ currency }}{{ '%.2f'|format(service_total) }}</span></div><div class="line"><span>Shelf storage fee · {{ storage_fee_days }} days</span><span>{{ currency }}{{ '%.2f'|format(storage_fee_due) }}</span></div>{% endif %}
<div class="line"><b>Total due</b><b>{{ currency }}{{ '%.2f'|format(total_due) }}</b></div>
<div class="line"><span>Payment</span><span>{{ ('Paid by ' ~ order.payment_method) if order.paid else 'Unpaid' }}</span></div>
{% if order.paid and order.payment_moment %}<div class="line"><span>Paid at</span><span>{{ order.payment_moment }}</span></div>{% endif %}
{% if order.paid and order.paid_at %}<div class="line"><span>Payment date</span><span>{{ order.paid_at[:10] }}</span></div>{% endif %}
{% if order.paid and order.payment_reference %}<div class="line"><span>Reference</span><span>{{ order.payment_reference }}</span></div>{% endif %}
{% if order.pickup_date %}<div class="line"><span>Expected pickup</span><span>{{ order.pickup_date }}</span></div>{% endif %}
{% if order.notes %}<p class="notes">Notes: {{ order.notes }}</p>{% endif %}
<div class="rule"></div><p>Storage: {{ currency }}{{ '%.2f'|format(storage_fee_per_day) }} per day after 7 overdue days unless a new pickup date is agreed.</p><p>Payment is received at drop-off and pickup only.</p>
<button onclick="window.print()">Print receipt</button>
<section class="share"><label><input id="receipt-consent" type="checkbox">Customer requested this receipt by message</label>
<div class="share-actions"><button id="share-whatsapp" type="button" disabled>Share via WhatsApp</button><button id="share-sms" class="sms" type="button" disabled>Share via SMS</button></div></section>
<script>
const consent=document.getElementById('receipt-consent');
const whatsapp=document.getElementById('share-whatsapp');
const sms=document.getElementById('share-sms');
const phone={{ order.phone|tojson }};
const receiptMessage={{ receipt_text|tojson }};
consent.addEventListener('change',()=>{whatsapp.disabled=!consent.checked;sms.disabled=!consent.checked;});
whatsapp.addEventListener('click',()=>{
  const digits=phone.replace(/[^0-9]/g,'');
  window.open(`https://wa.me/${digits}?text=${encodeURIComponent(receiptMessage)}`,'_blank','noopener');
});
sms.addEventListener('click',()=>{
  window.location.href=`sms:${phone}?body=${encodeURIComponent(receiptMessage)}`;
});
</script></body></html>
""", order=order, shop=SHOP, currency=CURRENCY, receipt_text=receipt_text,
       storage_fee_due=storage_fee_due, storage_fee_days=storage_fee_days,
       service_total=service_total, total_due=total_due,
       storage_fee_per_day=STORAGE_FEE_PER_DAY)


register_staff_pages(
    app, requires_login, DB, SHOP, CURRENCY, CATALOG.keys(),
    storage_fee_per_day=STORAGE_FEE_PER_DAY,
    storage_grace_days=STORAGE_GRACE_DAYS,
)


with app.app_context():
    init_db()


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
