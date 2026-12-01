import json
import secrets
import os
from decimal import Decimal
from functools import lru_cache
from time import monotonic
from urllib.error import URLError
from urllib.request import urlopen

from flask import Blueprint, abort, jsonify, request, session

shop = Blueprint("shop", __name__, url_prefix="/api")


@lru_cache(maxsize=2)
def catalog(cache_window):
    key = os.environ["KWICKPOS_API_KEY"]
    token = os.environ["KWICKPOS_API_TOKEN"]
    base = f"https://kwickpos.com/a/{key}/{token}"
    with urlopen(f"{base}/combo", timeout=8) as response:
        products = json.load(response)
    with urlopen(f"{base}/item", timeout=8) as response:
        inventory = {row["ITEMID"]: row["QTY"] for row in json.load(response)}
    return {
        str(row["ITEMID"]): {
            **row, "SIZE": row.get("SIZE") or [], "MOD": row.get("MOD") or [],
            "stock": inventory.get(row["ITEMID"]),
        }
        for row in products if str(row["ITEMID"]) not in {"2", "3", "232"}
    }


def products():
    try:
        return catalog(int(monotonic() // 60))
    except (OSError, URLError, ValueError, KeyError, TypeError):
        abort(503, "The menu is temporarily unavailable.")


def csrf_token():
    return session.setdefault("csrf", secrets.token_urlsafe(32))


def check_csrf():
    if not secrets.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), csrf_token().encode()):
        abort(403, "Invalid CSRF token.")


def line_details(product, size_id, selected):
    sizes = {str(size["SIZEID"]): size for size in product["SIZE"]}
    if (sizes and size_id not in sizes) or (not sizes and size_id):
        raise ValueError("Choose an available size.")
    if product["stock"] is not None and Decimal(str(product["stock"])) < 0:
        raise ValueError("This item is unavailable.")
    size = sizes.get(size_id)
    price = Decimal(size["price"] if size else product["PRICE"])
    if price <= 0:
        raise ValueError("This item has no orderable price.")
    names = [size["SIZENAME"]] if size else []
    allowed = set()
    for index, group in enumerate(product["MOD"]):
        if not group:
            continue
        options = {f'{index}:{mod["MODID"]}': mod for mod in group}
        allowed.update(options)
        picked = selected.intersection(options)
        minimum = int(group[0]["grpmin"])
        maximum = int(group[0]["grpmax"])
        if len(picked) < minimum or (maximum and len(picked) > maximum):
            raise ValueError(f'Check your selections for {group[0]["grpname"] or "item options"}.')
        for key, mod in options.items():
            if key in picked:
                price += Decimal(mod["price"])
                names.append(mod["MODNAME"])
    if selected - allowed:
        raise ValueError("An option is no longer available.")
    return price, names


@shop.get("/categories")
def categories():
    return jsonify(sorted({row["CATEGORY"] for row in products().values() if row["CATEGORY"]}))


@shop.get("/products")
def menu():
    category = request.args.get("category")
    return jsonify([row for row in products().values() if not category or row["CATEGORY"] == category])


@shop.get("/products/<item_id>")
def product_page(item_id):
    product = products().get(item_id)
    if not product:
        abort(404)
    return jsonify(product)


@shop.post("/cart/items")
def add_item():
    check_csrf()
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Expected a JSON object.")
    item_id = data.get("item_id")
    size = data.get("size_id", "")
    mods = data.get("modifiers", [])
    quantity = data.get("quantity", 1)
    if (not isinstance(item_id, str) or not isinstance(size, str)
            or not isinstance(mods, list) or any(not isinstance(mod, str) for mod in mods)
            or type(quantity) is not int):
        abort(400, "Use string IDs, a list of modifier keys, and an integer quantity.")
    product = products().get(item_id)
    if not product:
        abort(404)
    modifiers = sorted(set(mods))
    try:
        if not 1 <= quantity <= 20:
            raise ValueError("Choose a quantity from 1 to 20.")
        line_details(product, size, set(modifiers))
        cart = list(session.get("cart", []))
        existing = next((row for row in cart if (row["item"], row["size"], row["mods"]) ==
                         (item_id, size, modifiers)), None)
        if existing:
            if existing["quantity"] + quantity > 20:
                raise ValueError("The cart limit is 20 per selection.")
            existing["quantity"] += quantity
        else:
            if len(cart) >= 12 or len(modifiers) > 20:
                raise ValueError("This cart or selection has reached its limit.")
            cart.append({"item": item_id, "size": size, "mods": modifiers, "quantity": quantity})
        session["cart"] = cart
        return cart_response(), 201
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@shop.get("/cart")
def cart_response():
    entries = session.get("cart", [])
    current = products() if entries else {}
    lines = []
    total = Decimal("0")
    for index, entry in enumerate(entries):
        product = current.get(entry["item"])
        try:
            if not product:
                raise ValueError("Item is no longer listed.")
            price, options = line_details(product, entry["size"], set(entry["mods"]))
            subtotal = price * entry["quantity"]
            total += subtotal
            lines.append(dict(entry, index=index, name=product["NAME"], options=options, subtotal=str(subtotal), available=True))
        except ValueError:
            lines.append(dict(entry, index=index, name=product["NAME"] if product else None, subtotal=None, available=False))
    return jsonify(items=lines, subtotal=str(total.quantize(Decimal("0.01"))))


@shop.delete("/cart/items/<int:index>")
def remove(index):
    check_csrf()
    entries = list(session.get("cart", []))
    if index >= len(entries):
        abort(404)
    entries.pop(index)
    session["cart"] = entries
    return cart_response()
