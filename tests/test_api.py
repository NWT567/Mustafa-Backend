import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from werkzeug.security import check_password_hash, generate_password_hash

with patch.dict(os.environ, {"MUSTAFA_SESSION_KEY": "unittest-only-key"}):
    from app import app


PRODUCT = {
    "ITEMID": "6",
    "NAME": "Americano",
    "CATEGORY": "Coffee",
    "PRICE": "0.00",
    "stock": 0,
    "SIZE": [{"SIZEID": "3", "SIZENAME": "Regular", "price": "3.95"}],
    "MOD": [[{"MODID": "7", "MODNAME": "Extra shot", "grpname": "Extras",
              "grpmin": "0", "grpmax": "1", "price": "0.75"}]],
}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        response = self.client.get("/api/auth/session")
        self.headers = {"X-CSRF-Token": response.json["csrf_token"]}
        self.assertIsNone(response.json["user"])

    def test_registration_hashes_password_and_rotates_csrf(self):
        password = "test-password-123"
        with patch("app.connect") as connect:
            cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.lastrowid = 42
            response = self.client.post("/api/auth/register", headers=self.headers, json={
                "email": "DEMO@example.test",
                "phone": "2025550123",
                "name": "Demo",
                "password": password,
            })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["user_id"], 42)
        self.assertNotEqual(response.json["csrf_token"], self.headers["X-CSRF-Token"])
        _, params = cursor.execute.call_args.args
        self.assertEqual(params[:3], ("Demo", "demo@example.test", "+12025550123"))
        self.assertNotEqual(params[3], password)
        self.assertTrue(check_password_hash(params[3], password))

    def test_login_then_logout(self):
        password = "test-password-123"
        with patch("app.connect") as connect:
            cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = {"id": 42, "password_hash": generate_password_hash(password)}
            response = self.client.post("/api/auth/login", headers=self.headers, json={
                "email": "demo@example.test", "password": password,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["user_id"], 42)
        logout = self.client.post("/api/auth/logout", headers={
            "X-CSRF-Token": response.json["csrf_token"],
        })
        self.assertEqual(logout.status_code, 204)
        self.assertIsNone(self.client.get("/api/auth/session").json["user"])

    def test_wrong_password_is_rejected(self):
        with patch("app.connect", return_value=MagicMock()) as connect:
            cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = None
            response = self.client.post("/api/auth/login", headers=self.headers, json={
                "email": "unknown@example.test", "password": "wrong-password",
            })
        self.assertEqual(response.status_code, 401)

    @patch("shop.products", return_value={"6": PRODUCT})
    def test_catalog_filter_and_product_details(self, products):
        self.assertEqual(self.client.get("/api/categories").json, ["Coffee"])
        self.assertEqual(self.client.get("/api/products?category=Tea").json, [])
        self.assertEqual(self.client.get("/api/products?category=Coffee").json, [PRODUCT])
        self.assertEqual(self.client.get("/api/products/6").json["SIZE"], PRODUCT["SIZE"])
        self.assertEqual(self.client.get("/api/products/999").status_code, 404)

    @patch("shop.products", return_value={"6": PRODUCT})
    def test_add_and_remove_customized_product(self, products):
        response = self.client.post("/api/cart/items", headers=self.headers, json={
            "item_id": "6", "size_id": "3", "modifiers": ["0:7"], "quantity": 2,
        })
        self.assertEqual(response.status_code, 201)
        cart = self.client.get("/api/cart").json
        self.assertEqual(Decimal(cart["subtotal"]), Decimal("9.40"))
        self.assertEqual(cart["items"][0]["options"], ["Regular", "Extra shot"])
        response = self.client.delete("/api/cart/items/0", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["items"], [])

    @patch("shop.products", return_value={"6": PRODUCT})
    def test_cart_rejects_invalid_size_and_modifier(self, products):
        for fields in ({"size_id": "999"}, {"size_id": "3", "modifiers": ["0:999"]}):
            with self.subTest(fields=fields):
                response = self.client.post("/api/cart/items", headers=self.headers, json={
                    "item_id": "6", **fields,
                })
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get("/api/cart").json["items"], [])

    def test_mutations_require_csrf_token(self):
        for path in ("/api/auth/register", "/api/auth/login", "/api/cart/items"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json={}).status_code, 403)
