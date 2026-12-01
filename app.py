import re
import secrets
import os

import pymysql
from flask import Flask, abort, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import config
from db_config import connect
from shop import shop
from werkzeug.exceptions import HTTPException

session_key = os.environ["MUSTAFA_SESSION_KEY"]
app = Flask(__name__, static_folder=None)
app.config.update(SECRET_KEY=session_key, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=8192)
app.register_blueprint(shop)
dummy_hash = generate_password_hash(secrets.token_hex(32))


@app.errorhandler(pymysql.MySQLError)
def database_unavailable(error):
    return jsonify(error="Account service is temporarily unavailable."), 503


@app.errorhandler(HTTPException)
def http_error(error):
    return jsonify(error=error.description), error.code


@app.get("/api/auth/session")
def current_session():
    csrf = session.setdefault("csrf", secrets.token_urlsafe(32))
    user = None
    if "user_id" in session:
        with connect() as db, db.cursor() as cursor:
            cursor.execute("SELECT id,name,email,phone FROM users WHERE id = %s", (session["user_id"],))
            user = cursor.fetchone()
        if user is None:
            session.pop("user_id", None)
    return jsonify(user=user, csrf_token=csrf)


@app.post("/api/auth/<mode>")
def auth(mode):
    if mode not in {"login", "register", "logout"}:
        abort(404)
    csrf = session.get("csrf")
    if not csrf or not secrets.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), csrf.encode()):
        abort(403, "Invalid CSRF token.")
    if mode == "logout":
        session.clear()
        return "", 204
    data = request.get_json()
    if not isinstance(data, dict) or any(not isinstance(value, str) for value in data.values()):
        abort(400, "Expected a JSON object with string fields.")
    error = None
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")
    values = {"email": email, "name": data.get("name", "").strip(),
              "phone": data.get("phone", "").strip()}
    if mode == "register":
        phone = re.sub(r"[\s().-]", "", values["phone"])
        if re.fullmatch(r"[0-9]{10}", phone):
            phone = "+1" + phone
        elif re.fullmatch(r"1[0-9]{10}", phone):
            phone = "+" + phone
        email_ok = len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
        if not email_ok or not 1 <= len(values["name"]) <= 100 or not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            error = "Enter a name, a valid email, and a valid phone number."
        elif not 12 <= len(password) <= 128:
            error = "Use a password between 12 and 128 characters."
        else:
            try:
                with connect() as db, db.cursor() as cursor:
                    cursor.execute("INSERT INTO users (name,email,phone,password_hash) VALUES (%s,%s,%s,%s)",
                                   (values["name"], email, phone, generate_password_hash(password)))
                    user_id = cursor.lastrowid
            except pymysql.err.IntegrityError as exc:
                if exc.args[0] != 1062:
                    raise
                error = "An account already uses that email or phone number."
    else:
        with connect() as db, db.cursor() as cursor:
            cursor.execute("SELECT id,password_hash FROM users WHERE email = %s", (email,))
            user = cursor.fetchone()
        if len(password) <= 128 and check_password_hash(user["password_hash"] if user else dummy_hash, password) and user:
            user_id = user["id"]
        else:
            error = "Invalid email or password."

    if error is None:
        cart = session.get("cart", [])
        session.clear()
        session.update(user_id=user_id, csrf=secrets.token_urlsafe(32), cart=cart)
        return jsonify(user_id=user_id, csrf_token=session["csrf"]), 201 if mode == "register" else 200

    return jsonify(error=error), 400 if mode == "register" else 401
