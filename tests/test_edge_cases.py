import io
import json
import os
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError

import pymysql

from test_api import PRODUCT, app
from shop import catalog


class AuthenticationEdgeCases(TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.token = self.client.get("/api/auth/session").json["csrf_token"]
        self.headers = {"X-CSRF-Token": self.token}
        self.registration = {
            "name": "Sample Customer",
            "phone": "+12025550123",
            "email": "sample@example.test",
            "password": "sample-password-123",
        }

    @patch("app.connect")
    def test_invalid_registration_never_opens_database(self, connect):
        invalid_fields = (
            ("email", "missing-at.example"), ("email", "a" * 250 + "@example.test"),
            ("phone", "123"), ("phone", "letters"), ("name", "   "),
            ("name", "a" * 101), ("password", "x" * 11), ("password", "x" * 129),
        )
        for field, value in invalid_fields:
            with self.subTest(field=field, length=len(value)):
                response = self.client.post("/api/auth/register", headers=self.headers,
                                            json=dict(self.registration, **{field: value}))
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json)
        connect.assert_not_called()

    @patch("app.connect")
    def test_invalid_json_shapes_and_content_types(self, connect):
        for body, content_type, status in (
            ("[1]", "application/json", 400),
            ('{"email":42}', "application/json", 400),
            ("{", "application/json", 400),
            ("{}", "text/plain", 415),
            (" " * 8193, "application/json", 413),
        ):
            with self.subTest(content_type=content_type, status=status, body_length=len(body)):
                response = self.client.post("/api/auth/login", headers=self.headers,
                                            data=body, content_type=content_type)
                self.assertEqual(response.status_code, status)
                self.assertIn("error", response.json)
        connect.assert_not_called()

    @patch("app.connect")
    def test_duplicate_registration_does_not_sign_in(self, connect):
        db = connect.return_value.__enter__.return_value
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = pymysql.err.IntegrityError(1062, "duplicate")
        response = self.client.post("/api/auth/register", headers=self.headers, json=self.registration)
        self.assertEqual(response.status_code, 400)
        self.assertIn("already uses", response.json["error"])
        self.assertIsNone(self.client.get("/api/auth/session").json["user"])

    @patch("app.connect", side_effect=pymysql.OperationalError(2002, "private database error"))
    def test_database_failure_returns_generic_json(self, connect):
        response = self.client.post("/api/auth/login", headers=self.headers,
                                    json={"email": "sample@example.test", "password": "example"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"error": "Account service is temporarily unavailable."})

    @patch("app.connect")
    def test_session_returns_public_fields_and_clears_missing_user(self, connect):
        db = connect.return_value.__enter__.return_value
        cursor = db.cursor.return_value.__enter__.return_value
        profile = {"id": 12, "name": "Sample", "email": "sample@example.test", "phone": "+12025550123"}
        cursor.fetchone.side_effect = [profile, None]
        with self.client.session_transaction() as session:
            session["user_id"] = 12
        self.assertEqual(self.client.get("/api/auth/session").json["user"], profile)
        self.assertEqual(cursor.execute.call_args.args[1], (12,))
        self.assertIsNone(self.client.get("/api/auth/session").json["user"])
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_csrf_token_cannot_be_reused_in_another_session(self):
        other_client = app.test_client()
        other_client.get("/api/auth/session")
        response = other_client.post("/api/auth/register", headers=self.headers, json=self.registration)
        self.assertEqual(response.status_code, 403)


class CatalogEdgeCases(TestCase):
    def setUp(self):
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)
        self.client = app.test_client()
        environment = patch.dict(os.environ, {"KWICKPOS_API_KEY": "test-key", "KWICKPOS_API_TOKEN": "test-token"})
        environment.start()
        self.addCleanup(environment.stop)

    @patch("shop.urlopen")
    def test_catalog_merges_stock_normalizes_options_and_caches(self, urlopen):
        combo = [
            dict(PRODUCT, SIZE="", MOD=""),
            dict(PRODUCT, ITEMID="2", NAME="Gift card"),
        ]
        urlopen.side_effect = [
            io.BytesIO(json.dumps(combo).encode()),
            io.BytesIO(b'[{"ITEMID":"6","QTY":"3.000"}]'),
        ]
        products = catalog(1)
        self.assertEqual(set(products), {"6"})
        self.assertEqual(products["6"]["SIZE"], [])
        self.assertEqual(products["6"]["MOD"], [])
        self.assertEqual(products["6"]["stock"], "3.000")
        self.assertIs(catalog(1), products)
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual([call.args[0].split("/")[-1] for call in urlopen.call_args_list], ["combo", "item"])

    @patch("shop.urlopen")
    def test_upstream_errors_return_503_and_are_not_cached(self, urlopen):
        urlopen.side_effect = [URLError("offline"), io.BytesIO(b"not JSON")]
        for _ in range(2):
            response = self.client.get("/api/products")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json, {"error": "The menu is temporarily unavailable."})
        self.assertEqual(urlopen.call_count, 2)


class CartEdgeCases(TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.headers = {"X-CSRF-Token": self.client.get("/api/auth/session").json["csrf_token"]}
        self.catalog = {"6": PRODUCT}
        source = patch("shop.products", return_value=self.catalog)
        source.start()
        self.addCleanup(source.stop)

    def add_item(self, **fields):
        return self.client.post("/api/cart/items", headers=self.headers,
                                json=dict({"item_id": "6", "size_id": "3"}, **fields))

    def test_quantity_and_input_type_validation(self):
        for fields in (
            {"quantity": 0}, {"quantity": 21}, {"quantity": True}, {"quantity": "2"},
            {"item_id": 6}, {"size_id": 3}, {"modifiers": "0:7"}, {"modifiers": [7]},
        ):
            with self.subTest(fields=fields):
                self.assertEqual(self.add_item(**fields).status_code, 400)
        self.assertEqual(self.add_item(item_id="999").status_code, 404)
        self.assertEqual(self.client.get("/api/cart").json, {"items": [], "subtotal": "0.00"})

    def test_same_selection_merges_and_limit_preserves_cart(self):
        self.assertEqual(self.add_item(quantity=19).status_code, 201)
        self.assertEqual(self.add_item().status_code, 201)
        self.assertEqual(self.add_item().status_code, 400)
        cart = self.client.get("/api/cart").json
        self.assertEqual(len(cart["items"]), 1)
        self.assertEqual(cart["items"][0]["quantity"], 20)
        self.assertEqual(cart["subtotal"], "79.00")

    def test_distinct_modifiers_create_separate_lines_and_duplicates_count_once(self):
        self.assertEqual(self.add_item().status_code, 201)
        self.assertEqual(self.add_item(modifiers=["0:7", "0:7"]).status_code, 201)
        cart = self.client.get("/api/cart").json
        self.assertEqual([line["index"] for line in cart["items"]], [0, 1])
        self.assertEqual(cart["subtotal"], "8.65")

    def test_modifier_group_enforces_minimum_and_maximum(self):
        first = dict(PRODUCT["MOD"][0][0], grpmin="1")
        second = dict(first, MODID="8", MODNAME="Decaf")
        self.catalog["6"] = dict(PRODUCT, MOD=[[first, second]])
        self.assertEqual(self.add_item().status_code, 400)
        self.assertEqual(self.add_item(modifiers=["0:7", "0:8"]).status_code, 400)
        self.assertEqual(self.add_item(modifiers=["0:8"]).status_code, 201)

    def test_unavailable_product_is_retained_without_price_and_can_be_removed(self):
        self.assertEqual(self.add_item().status_code, 201)
        self.catalog.clear()
        cart = self.client.get("/api/cart").json
        self.assertFalse(cart["items"][0]["available"])
        self.assertIsNone(cart["items"][0]["subtotal"])
        self.assertEqual(cart["subtotal"], "0.00")
        self.assertEqual(self.client.delete("/api/cart/items/1", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.delete("/api/cart/items/0").status_code, 403)
        self.assertEqual(self.client.delete("/api/cart/items/0", headers=self.headers).json["items"], [])
