# Mustafa Coffee House API

A Flask JSON API for customer accounts, the KwickPOS catalog, and a session-based shopping cart. MySQL stores customer accounts and password hashes.

## Prerequisites

- Python 3 and a local MySQL server with Unix socket access.
- KwickPOS API credentials with read access for live catalog requests.
- `curl` for the examples below.

## Local setup

1. Install the Python dependencies in a virtual environment.

   ```sh
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

2. Start MySQL. For a Homebrew installation, run `brew services start mysql`. Apply the schema using a MySQL administrator.

   ```sh
   mysql -u root -p < schema.sql
   ```

   If the local administrator has no password, omit `-p`. For a fresh instance, create the app user in the MySQL console and substitute a strong password.

   ```sql
   CREATE USER 'mustafa_auth_app'@'localhost' IDENTIFIED BY 'YOUR_APP_DB_PASSWORD';
   GRANT SELECT, INSERT ON mustafa_coffee_auth.users TO 'mustafa_auth_app'@'localhost';
   ```

3. Create the local configuration from the example if needed.

   ```sh
   test -f .env || (umask 077; cp .env.example .env)
   python -c 'import secrets; print(secrets.token_hex(32))'
   ```

   Use the generated value for `MUSTAFA_SESSION_KEY`. Flask loads `.env` with `python-dotenv`. Variables already exported in the shell take precedence. Keep `.env` private and use `.env.example` as the shareable template.

   | Variable | Value |
   |---|---|
   | `MUSTAFA_DB_SOCKET` | MySQL Unix socket. Defaults to `/tmp/mysql.sock`. |
   | `MUSTAFA_DB_USER` | Restricted MySQL app user. Defaults to `mustafa_auth_app`. |
   | `MUSTAFA_DB_NAME` | Database created by the schema. Defaults to `mustafa_coffee_auth`. |
   | `MUSTAFA_DB_PASSWORD` | Password for the MySQL app user. |
   | `MUSTAFA_SESSION_KEY` | Private random key used to sign session cookies. |
   | `KWICKPOS_API_KEY` and `KWICKPOS_API_TOKEN` | Server-side credentials for the live catalog. |

4. Start the local API.

   ```sh
   python -m flask --app app run --host 127.0.0.1 --port 5050
   ```

The development API listens at `http://127.0.0.1:5050`.

## Endpoints

| No. | Method | Path | Purpose |
|---:|---|---|---|
| 1 | GET | `/api/auth/session` | Get the signed-in user or `null`, plus a CSRF token. |
| 2 | POST | `/api/auth/register` | Create an account with `name`, `phone`, `email`, and `password`. Passwords require 12–128 characters. |
| 3 | POST | `/api/auth/login` | Sign in with `email` and `password`. |
| 4 | POST | `/api/auth/logout` | Clear the session and return HTTP 204. |
| 5 | GET | `/api/categories` | List categories. |
| 6 | GET | `/api/products` | List products with sizes, modifiers, and stock. Optional query parameter `category`. |
| 7 | GET | `/api/products/{item_id}` | Get one product and its customization options. |
| 8 | GET | `/api/cart` | List cart items and the subtotal before taxes and fees. |
| 9 | POST | `/api/cart/items` | Add a product or increase the quantity for the same selection. |
| 10 | DELETE | `/api/cart/items/{index}` | Remove a line by its current index from the cart response. |

## Authentication and cart requests

Call `GET /api/auth/session` to create a session or inspect the current one. Keep the session cookie and send the returned `csrf_token` as `X-CSRF-Token` for POST and DELETE requests. Use `Content-Type: application/json` for requests with a JSON body. Registration returns HTTP 201 and login returns HTTP 200. Both return `user_id` and a new `csrf_token`. Keep the updated cookie and token after either request. A guest cart carries over at sign-in. Logout clears the session and cart.

### Try the catalog and cart with curl

The example uses the sandbox Hot Americano and its regular size. Check the product response for current option IDs.

```sh
base=http://127.0.0.1:5050
cookies=$(mktemp)
curl -fsS "$base/api/products/6"
session_response=$(curl -fsS -c "$cookies" "$base/api/auth/session")
csrf=$(printf '%s' "$session_response" | python -c 'import json, sys; print(json.load(sys.stdin)["csrf_token"])')

curl -fsS -b "$cookies" -c "$cookies" \
  -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' \
  --data '{"item_id":"6","size_id":"3","quantity":1}' "$base/api/cart/items"
curl -fsS -b "$cookies" "$base/api/cart"
rm "$cookies"
```

### Example request bodies

Example registration body:

```json
{
  "name": "Demo Customer",
  "phone": "+12025550123",
  "email": "demo@example.com",
  "password": "example-password-change-me"
}
```

Example body for `POST /api/cart/items`, using the sandbox Hot Americano and its regular size:

```json
{
  "item_id": "6",
  "size_id": "3",
  "modifiers": [],
  "quantity": 1
}
```

Read the product before adding it. Use `SIZEID` from `SIZE` when a size is required. Each modifier key combines the zero-based position of its group in `MOD` and the option's `MODID`, for example `"0:120"`. Omit `size_id` for products without sizes and omit `modifiers` when no selections are needed. The server validates selections and calculates prices from KwickPOS catalog data.

## Response behavior

- Products include sizes (`SIZE`), modifier groups (`MOD`), and the upstream inventory value (`stock`). Catalog data comes from KwickPOS `combo` and `item` and is cached in roughly one-minute windows. A stock value of zero may indicate an untracked item.
- Cart quantities must be integers from 1 to 20 per unique selection. Adding the same selection increases its quantity. A cart response includes `items` and a decimal string `subtotal`. If an item or option is no longer available, its line stays visible and is excluded from the subtotal.
- API errors return a JSON `error` field. Common statuses include 400 for invalid input or duplicate registration, 401 for invalid credentials, 403 for invalid CSRF, 404 for a missing product or cart line, and 503 when MySQL or the catalog is unavailable.

## Project status

Customer authentication, catalog browsing, customization, and cart operations are implemented. Product images, checkout, POS order submission, and payment processing are pending.
