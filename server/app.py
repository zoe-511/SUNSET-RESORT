from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from hashlib import sha256
from pathlib import Path
from typing import Any

import mysql.connector
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from mysql.connector import Error as MySQLError
from mysql.connector import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from config import (
    ALLOWED_ORIGINS,
    APP_DEBUG,
    APP_HOST,
    APP_PORT,
    DB_CONFIG,
    SECRET_KEY,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
ROOM_CATEGORIES = {"Villas", "Suites"}
RESORT_FEE_PER_ROOM_NIGHT = Decimal("45.00")
TAX_RATE = Decimal("0.125")
CENT = Decimal("0.01")
COUPON_PATTERN = re.compile(r"[A-Z0-9-]{3,32}")

app = Flask(__name__, static_folder=None)
app.config["JSON_SORT_KEYS"] = False
CORS(app, resources={r"/api/*": {"origins": ALLOWED_ORIGINS}})
token_signer = URLSafeTimedSerializer(SECRET_KEY, salt="sunset-resort-auth")


def database_connection():
    return mysql.connector.connect(**DB_CONFIG)


def json_error(message: str, status: int):
    return jsonify({"error": message}), status


def request_json() -> dict[str, Any]:
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "email": row["email"],
        "is_staff": bool(row.get("is_staff")),
        "phone": row["phone"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


def create_auth_token(user_id: int) -> str:
    return token_signer.dumps({"user_id": user_id})


def authenticated_user_id() -> int | None:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header.removeprefix("Bearer ").strip()
    try:
        payload = token_signer.loads(token, max_age=60 * 60 * 24 * 7)
        return int(payload["user_id"])
    except (BadSignature, SignatureExpired, KeyError, TypeError, ValueError):
        return None


def product_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "description": row["description"],
        "price_usd": float(row["price_usd"]),
        "stock_quantity": row["stock_quantity"],
        "availability_status": row["availability_status"],
        "image_url": row["image_url"],
        "rating": float(row["rating"]),
    }


@app.get("/api/health")
def health():
    try:
        connection = database_connection()
        connection.close()
        return jsonify({"status": "ok", "database": "connected"})
    except MySQLError:
        return jsonify({"status": "degraded", "database": "unavailable"}), 503


@app.get("/api/products")
def get_products():
    connection = None
    cursor = None
    try:
        connection = database_connection()
        cursor = connection.cursor(dictionary=True, buffered=True)
        cursor.execute(
            """
            SELECT id, name, category, description, price_usd, stock_quantity,
                   availability_status, image_url, rating
            FROM products WHERE NOT archived
            ORDER BY id
            """
        )
        return jsonify({"products": [product_payload(row) for row in cursor.fetchall()]})
    except MySQLError:
        app.logger.exception("Could not fetch products")
        return json_error("The product catalogue is temporarily unavailable.", 503)
    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


@app.post("/api/register")
def register():
    payload = request_json()
    full_name = str(payload.get("full_name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    phone = str(payload.get("phone", "")).strip()
    password = str(payload.get("password", ""))

    if not all((full_name, email, phone, password)):
        return json_error("Full name, email, phone, and password are required.", 400)
    if not EMAIL_PATTERN.match(email):
        return json_error("Enter a valid email address.", 400)
    if len(password) < 6:
        return json_error("Password must be at least 6 characters.", 400)

    connection = None
    cursor = None
    try:
        connection = database_connection()
        cursor = connection.cursor(dictionary=True, buffered=True)
        cursor.execute(
            """
            INSERT INTO users (full_name, email, phone, password_hash)
            VALUES (%s, %s, %s, %s)
            """,
            (full_name, email, phone, generate_password_hash(password)),
        )
        user_id = cursor.lastrowid
        connection.commit()
        cursor.execute(
            "SELECT id, full_name, email, phone, created_at FROM users WHERE id = %s",
            (user_id,),
        )
        user = cursor.fetchone()
        return jsonify({"user": public_user(user), "token": create_auth_token(user_id)}), 201
    except IntegrityError as error:
        if connection:
            connection.rollback()
        if error.errno == 1062:
            return json_error("An account already exists for this email.", 409)
        app.logger.exception("Registration integrity error")
        return json_error("The account could not be created.", 500)
    except MySQLError:
        if connection:
            connection.rollback()
        app.logger.exception("Registration database error")
        return json_error("The account service is temporarily unavailable.", 503)
    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


@app.post("/api/login")
def login():
    payload = request_json()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    if not email or not password:
        return json_error("Email and password are required.", 400)

    connection = None
    cursor = None
    try:
        connection = database_connection()
        cursor = connection.cursor(dictionary=True, buffered=True)
        cursor.execute(
            """
            SELECT id, full_name, email, phone, password_hash, created_at, is_staff
            FROM users WHERE email = %s
            """,
            (email,),
        )
        user = cursor.fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            return json_error("Email or password did not match a registered account.", 401)
        return jsonify({"user": public_user(user), "token": create_auth_token(user["id"])})
    except MySQLError:
        app.logger.exception("Login database error")
        return json_error("The login service is temporarily unavailable.", 503)
    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


@app.post("/api/orders/quote", defaults={"quote_only": True})
@app.post("/api/orders")
def create_order(quote_only=False):
    payload = request_json()
    user_id = authenticated_user_id()
    if request.headers.get("Authorization") and user_id is None:
        return json_error("Your session expired. Sign in again before booking.", 401)
    customer_name = str(payload.get("customer_name", "")).strip()
    customer_email = str(payload.get("customer_email", "")).strip().lower()
    delivery_address = str(payload.get("delivery_address", "")).strip()
    payment_method = str(payload.get("payment_method", "")).strip()
    raw_items = payload.get("items", [])

    try:
        nights = int(payload.get("nights", 1))
    except (TypeError, ValueError):
        nights = 0

    if not quote_only and not all((customer_name, customer_email, delivery_address, payment_method)):
        return json_error("Customer, address, and payment details are required.", 400)
    if not quote_only and not EMAIL_PATTERN.match(customer_email):
        return json_error("Enter a valid customer email address.", 400)
    if nights < 1 or nights > 90:
        return json_error("Nights must be between 1 and 90.", 400)
    if not isinstance(raw_items, list) or not raw_items:
        return json_error("At least one order item is required.", 400)

    quantities: dict[int, int] = {}
    try:
        for item in raw_items:
            product_id = int(item["product_id"])
            quantity = int(item["quantity"])
            if product_id < 1 or quantity < 1:
                raise ValueError
            quantities[product_id] = quantities.get(product_id, 0) + quantity
    except (KeyError, TypeError, ValueError):
        return json_error("Every item needs a valid product_id and positive quantity.", 400)

    coupon_code = str(payload.get("coupon_code") or "").strip().upper()
    attempt = payload.get("checkout_attempt")
    if attempt is not None and (
        not isinstance(attempt, str) or not re.fullmatch(r"[0-9]{8}-[A-Fa-f0-9]{32}", attempt)
    ):
        return json_error("This checkout attempt is invalid. Reopen checkout and try again.", 400)
    if attempt:
        owner = f"user:{user_id}" if user_id is not None else f"guest:{customer_email}"
        suffix = sha256(f"{owner}:{attempt.lower()}".encode()).hexdigest()[:24].upper()
        booking_ref = f"SSR-{attempt[:8]}-{suffix}"
    else:
        booking_ref = f"SSR-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(12).upper()}"

    connection = None
    cursor = None
    try:
        connection = database_connection()
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True, buffered=True)
        if not quote_only:
            # The unique booking reference serializes retries. The row is committed
            # only after availability, pricing, and inventory updates all succeed.
            try:
                cursor.execute(
                    """
                    INSERT INTO orders
                      (booking_ref, user_id, customer_name, customer_email, delivery_address,
                       total_amount, payment_method, payment_status, status)
                    VALUES (%s, %s, %s, %s, %s, 0, %s, 'Paid', 'Processing')
                    """,
                    (
                        booking_ref,
                        user_id,
                        customer_name,
                        customer_email,
                        delivery_address,
                        payment_method,
                    ),
                )
            except IntegrityError as error:
                if not attempt or error.errno != 1062:
                    raise
                connection.rollback()
                cursor.execute(
                    """SELECT id, booking_ref, status, payment_status, total_amount, coupon_code, discount_amount
                       FROM orders WHERE booking_ref = %s AND user_id <=> %s""",
                    (booking_ref, user_id),
                )
                saved_order = cursor.fetchone()
                if not saved_order:
                    raise
                saved_order["total_amount"] = float(saved_order["total_amount"])
                saved_order["discount_amount"] = float(saved_order["discount_amount"])
                return jsonify({"order": saved_order, "replayed": True})
            order_id = cursor.lastrowid
        locked_products: list[dict[str, Any]] = []

        for product_id, quantity in sorted(quantities.items()):
            cursor.execute(
                """
                SELECT id, name, category, price_usd, stock_quantity, availability_status
                FROM products WHERE id = %s AND NOT archived FOR UPDATE
                """,
                (product_id,),
            )
            product = cursor.fetchone()
            if not product:
                connection.rollback()
                return json_error("An offering in your cart is no longer available.", 409)
            if product["availability_status"] == "Fully Booked" or product["stock_quantity"] == 0:
                return json_error(f"{product['name']} is fully booked.", 409)
            if quantity > product["stock_quantity"]:
                connection.rollback()
                return json_error(
                    f"Only {product['stock_quantity']} unit(s) of {product['name']} remain.",
                    409,
                )
            product["quantity"] = quantity
            locked_products.append(product)

        subtotal = Decimal("0.00")
        resort_fees = Decimal("0.00")
        for product in locked_products:
            price = Decimal(product["price_usd"])
            quantity = product["quantity"]
            if product["category"] in ROOM_CATEGORIES:
                subtotal += price * quantity * nights
                resort_fees += RESORT_FEE_PER_ROOM_NIGHT * quantity * nights
            else:
                subtotal += price * quantity

        discount = Decimal("0.00")
        if coupon_code:
            if not COUPON_PATTERN.fullmatch(coupon_code):
                return json_error("Invalid or inactive discount code.", 400)
            cursor.execute(
                "SELECT percent_off FROM coupons WHERE code = %s AND active FOR SHARE",
                (coupon_code,),
            )
            coupon = cursor.fetchone()
            if not coupon:
                return json_error("Invalid or inactive discount code.", 400)
            discount = (subtotal * coupon["percent_off"] / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        discounted_subtotal = subtotal - discount
        tax = ((discounted_subtotal + resort_fees) * TAX_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
        total = discounted_subtotal + resort_fees + tax
        totals = {
            "subtotal": float(subtotal),
            "discount": float(discount),
            "discounted_subtotal": float(discounted_subtotal),
            "resort_fees": float(resort_fees),
            "tax": float(tax),
            "grand_total": float(total),
        }
        if quote_only:
            return jsonify({"totals": totals, "coupon_code": coupon_code or None})
        expected = payload.get("expected_total")
        if coupon_code or expected is not None:
            if type(expected) not in (int, float) or Decimal(str(expected)) != total:
                return json_error("The checkout total changed. Review the updated total before confirming.", 409)
        cursor.execute(
            "UPDATE orders SET total_amount = %s, discount_amount = %s, coupon_code = %s WHERE id = %s",
            (total, discount, coupon_code or None, order_id),
        )
        updated_products = []

        for product in locked_products:
            quantity = product["quantity"]
            new_stock = product["stock_quantity"] - quantity
            if new_stock == 0:
                new_status = "Fully Booked"
            elif new_stock <= 2:
                new_status = "Limited Spots"
            else:
                new_status = product["availability_status"]

            cursor.execute(
                """
                INSERT INTO order_items (order_id, product_id, product_name, quantity, unit_price)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (order_id, product["id"], product["name"], quantity, product["price_usd"]),
            )
            cursor.execute(
                """
                UPDATE products
                SET stock_quantity = %s, availability_status = %s
                WHERE id = %s
                """,
                (new_stock, new_status, product["id"]),
            )
            updated_products.append(
                {
                    "id": product["id"],
                    "stock_quantity": new_stock,
                    "availability_status": new_status,
                }
            )

        connection.commit()
        return jsonify(
            {
                "order": {
                    "id": order_id,
                    "booking_ref": booking_ref,
                    "total_amount": float(total),
                    "payment_status": "Paid",
                    "status": "Processing",
                    "coupon_code": coupon_code or None,
                    "discount_amount": float(discount),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                "totals": totals,
                "updated_products": updated_products,
            }
        ), 201
    except MySQLError:
        if connection:
            connection.rollback()
        app.logger.exception("Checkout request failed for %s", request.path)
        return json_error("The booking server could not confirm this checkout. Check My booking history before retrying.", 503)
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


@app.route("/api/products/<int:product_id>/reviews", methods=["GET", "POST"])
def product_reviews(product_id: int):
    saving = request.method == "POST"
    user_id = authenticated_user_id() if saving else None
    if saving:
        if user_id is None:
            return json_error("Sign in to write a review.", 401)
        payload = request_json()
        stars, body = payload.get("stars"), payload.get("body")
        if type(stars) is not int or not 1 <= stars <= 5:
            return json_error("Choose a rating from 1 to 5 stars.", 400)
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 1000:
            return json_error("Enter a written review of up to 1000 characters.", 400)
        body = body.strip()

    try:
        with database_connection() as connection:
            with connection.cursor(dictionary=True, buffered=True) as cursor:
                cursor.execute("SELECT id FROM products WHERE id = %s", (product_id,))
                if not cursor.fetchone():
                    return json_error("This offering was not found.", 404)
                if saving:
                    cursor.execute("SELECT id FROM users WHERE id = %s", (user_id,))
                    if not cursor.fetchone():
                        return json_error("Sign in again to write a review.", 401)
                    cursor.execute(
                        """
                        INSERT INTO reviews (product_id, user_id, stars, body)
                        VALUES (%s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE stars = %s, body = %s
                        """,
                        (product_id, user_id, stars, body, stars, body),
                    )
                    connection.commit()
                    return jsonify({"saved": True})

                cursor.execute(
                    """
                    SELECT u.full_name AS author, r.stars, r.body
                    FROM reviews r JOIN users u ON u.id = r.user_id
                    WHERE r.product_id = %s
                    ORDER BY r.updated_at DESC, r.user_id
                    """,
                    (product_id,),
                )
                reviews = cursor.fetchall()
                count = len(reviews)
                average = sum(review["stars"] for review in reviews) / count if count else None
                return jsonify({"reviews": reviews, "average": average, "count": count})
    except MySQLError:
        app.logger.exception("Review database error")
        return json_error("Reviews are temporarily unavailable.", 503)


def staff_route(handler):
    @wraps(handler)
    def wrapped(**kwargs):
        user_id = authenticated_user_id()
        if not user_id:
            return json_error("Sign in to manage offerings.", 401)
        try:
            with database_connection() as connection:
                with connection.cursor(dictionary=True, buffered=True) as cursor:
                    cursor.execute("SELECT is_staff FROM users WHERE id = %s", (user_id,))
                    user = cursor.fetchone()
                    if not user or not user["is_staff"]:
                        return json_error("Staff access is required.", 403)
                    return handler(connection, cursor, **kwargs)
        except MySQLError:
            app.logger.exception("Inventory database error")
            return json_error("Offering management is temporarily unavailable.", 503)
    return wrapped


@app.get("/api/promotions")
def public_promotion():
    try:
        with database_connection() as connection:
            with connection.cursor(dictionary=True, buffered=True) as cursor:
                cursor.execute(
                    "SELECT code, percent_off FROM coupons WHERE active AND featured ORDER BY code LIMIT 1"
                )
                return jsonify({"offer": cursor.fetchone()}), 200, {"Cache-Control": "no-store"}
    except MySQLError:
        app.logger.exception("Could not load the public promotion")
        return json_error("The promotional offer is temporarily unavailable.", 503)


@app.get("/api/staff/coupons")
@staff_route
def staff_coupons(connection, cursor):
    cursor.execute("SELECT code, percent_off, active, featured FROM coupons ORDER BY code")
    return jsonify({"coupons": cursor.fetchall()})


@app.post("/api/staff/coupons")
@staff_route
def create_coupon(connection, cursor):
    data = request_json()
    code = str(data.get("code", "")).strip().upper()
    percent = data.get("percent_off")
    if not COUPON_PATTERN.fullmatch(code) or type(percent) is not int or not 1 <= percent <= 100:
        return json_error("Use 3–32 letters, digits or hyphens and a discount of 1–100%.", 400)
    try:
        cursor.execute("INSERT INTO coupons (code, percent_off) VALUES (%s, %s)", (code, percent))
    except IntegrityError as error:
        if error.errno == 1062:
            return json_error("That discount code already exists.", 409)
        raise
    connection.commit()
    return jsonify({"code": code}), 201


@app.patch("/api/staff/coupons/<code>")
@staff_route
def update_coupon(connection, cursor, code):
    action = request_json().get("action")
    if action == "feature":
        cursor.execute("SELECT code, active FROM coupons ORDER BY code FOR UPDATE")
        if not any(row["code"] == code and row["active"] for row in cursor.fetchall()):
            return json_error("Choose an active discount code for the banner.", 409)
        cursor.execute(
            "UPDATE coupons SET featured = (code = %s) WHERE featured OR code = %s", (code, code)
        )
    elif action == "deactivate":
        cursor.execute("UPDATE coupons SET active = FALSE, featured = FALSE WHERE code = %s", (code,))
        if not cursor.rowcount:
            return json_error("This discount code is already inactive or missing.", 409)
    else:
        return json_error("Choose a valid promotion action.", 400)
    connection.commit()
    return jsonify({"saved": True})


@app.get("/api/staff/access")
@staff_route
def staff_access(connection, cursor):
    return jsonify({"is_staff": True}), 200, {"Cache-Control": "no-store"}


@app.get("/api/staff/products")
@staff_route
def staff_products(connection, cursor):
    cursor.execute(
        '''SELECT id, name, category, description, price_usd, stock_quantity,
                  availability_status, image_url, rating FROM products
           WHERE NOT archived ORDER BY id'''
    )
    return jsonify({"products": [product_payload(row) for row in cursor.fetchall()]})


@app.post("/api/staff/products")
@app.put("/api/staff/products/<int:product_id>")
@staff_route
def save_product(connection, cursor, product_id=None):
    data = request_json()
    name = str(data.get("name", "")).strip()
    description = str(data.get("description", "")).strip()
    category = data.get("category")
    try:
        price = Decimal(str(data.get("price_usd")))
        stock = data.get("stock_quantity")
        if (type(stock) is not int or not 0 <= stock <= 100000
                or not 1 <= len(name) <= 160 or not 1 <= len(description) <= 2000
                or category not in ("Villas", "Suites", "Experiences", "Spa & Dining")
                or not price.is_finite() or not 0 <= price <= Decimal("100000")
                or price != price.quantize(Decimal("0.01"))):
            raise ValueError
    except (ValueError, InvalidOperation):
        return json_error("Enter a name, description, category, valid price and whole stock quantity.", 400)
    status = "Fully Booked" if stock == 0 else "Limited Spots" if stock <= 2 else "Available"
    values = (name, category, description, price, stock, status)
    try:
        if product_id is None:
            cursor.execute("""INSERT INTO products
                (name, category, description, price_usd, stock_quantity, availability_status, image_url)
                VALUES (%s, %s, %s, %s, %s, %s, 'assets/sunset-resort-hero.png')""", values)
            product_id = cursor.lastrowid
        else:
            cursor.execute("SELECT stock_quantity FROM products WHERE id = %s AND NOT archived FOR UPDATE", (product_id,))
            current = cursor.fetchone()
            if not current:
                return json_error("Offering not found.", 404)
            if data.get("expected_stock") != current["stock_quantity"]:
                return json_error("Stock changed since you opened this offering. Click Manage offerings to refresh it.", 409)
            cursor.execute("""UPDATE products SET name = %s, category = %s, description = %s,
                price_usd = %s, stock_quantity = %s, availability_status = %s WHERE id = %s""",
                           (*values, product_id))
    except IntegrityError as error:
        if error.errno == 1062:
            return json_error("An offering already uses that name.", 409)
        raise
    connection.commit()
    return jsonify({"id": product_id})


@app.delete("/api/staff/products/<int:product_id>")
@staff_route
def delete_product(connection, cursor, product_id):
    cursor.execute("UPDATE products SET archived = TRUE WHERE id = %s AND NOT archived", (product_id,))
    if not cursor.rowcount:
        return json_error("Offering not found.", 404)
    connection.commit()
    return jsonify({"deleted": True})


ORDER_HISTORY_FIELDS = "id, booking_ref, status, created_at, total_amount"
TRACKING_TRANSITIONS = {"Processing": "Dispatched", "Dispatched": "Delivered"}


def order_list(cursor):
    orders = cursor.fetchall()
    for order in orders:
        order["created_at"] = order["created_at"].isoformat()
        order["total_amount"] = float(order["total_amount"])
    return jsonify({"orders": orders}), 200, {"Cache-Control": "no-store"}


@app.get("/api/orders")
def customer_orders():
    user_id = authenticated_user_id()
    if user_id is None:
        return json_error("Sign in to see your booking history.", 401)
    try:
        with database_connection() as connection:
            with connection.cursor(dictionary=True, buffered=True) as cursor:
                cursor.execute(
                    f"SELECT {ORDER_HISTORY_FIELDS} FROM orders WHERE user_id = %s ORDER BY id DESC",
                    (user_id,),
                )
                return order_list(cursor)
    except MySQLError:
        app.logger.exception("Booking history database error")
        return json_error("Booking history is temporarily unavailable.", 503)


@app.get("/api/staff/orders")
@staff_route
def staff_orders(connection, cursor):
    cursor.execute(f"SELECT {ORDER_HISTORY_FIELDS} FROM orders ORDER BY id DESC")
    return order_list(cursor)


@app.patch("/api/staff/orders/<int:order_id>")
@staff_route
def advance_order(connection, cursor, order_id):
    current = request_json().get("status")
    next_status = TRACKING_TRANSITIONS.get(current) if isinstance(current, str) else None
    if not next_status:
        return json_error("Choose a booking that can advance.", 400)
    cursor.execute(
        "UPDATE orders SET status = %s WHERE id = %s AND status = %s",
        (next_status, order_id, current),
    )
    if not cursor.rowcount:
        return json_error("This booking has changed. Refresh bookings and try again.", 409)
    connection.commit()
    return jsonify({"status": next_status})


@app.get("/")
def frontend_index():
    return send_from_directory(PROJECT_ROOT, "index.html")


@app.get("/<path:asset_path>")
def frontend_assets(asset_path: str):
    if asset_path.startswith("api/"):
        return json_error("API endpoint not found.", 404)
    if asset_path in {"app.js", "styles.css"}:
        return send_from_directory(PROJECT_ROOT, asset_path)
    if asset_path.startswith("assets/"):
        return send_from_directory(PROJECT_ROOT / "assets", asset_path.removeprefix("assets/"))
    return json_error("Page not found.", 404)


if __name__ == "__main__":
    app.run(host=APP_HOST, port=APP_PORT, debug=APP_DEBUG)
