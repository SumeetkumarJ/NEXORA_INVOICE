# Billing REST API v1

Send JSON with `Content-Type: application/json`. After signing in, open `/api/v1/` to see the businesses your account can access and links for its permitted resources. Each business URL identifies the business explicitly. Changing the browser's active business does not redirect API writes.

The web app uses its Django session. Include the Django CSRF token in the `X-CSRFToken` header for browser writes. For external clients, a server administrator can issue a token for an existing user:

```sh
python manage.py drf_create_token demo@nexora.local
```

Use the user's email. Keep the token private, use HTTPS outside local development and send `Authorization: Token YOUR_TOKEN`. Rotate a token with `drf_create_token -r EMAIL`. Permissions follow the user's current role and active membership in each business.

| Method | Path under /api/v1/businesses/{business_id}/ | Operation |
|---|---|---|
| GET | customers/ or customers/{id}/ | Find or read a customer; list supports ?search= |
| GET | items/ or items/{id}/ | Find or read a catalog item, its sale price, tax and current stock |
| GET | invoices/ or invoices/{id}/ | List sales invoices or read the complete invoice with lines |
| POST | invoices/ | Create a draft |
| PUT | invoices/{id}/ | Replace the draft header and all lines |
| PATCH | invoices/{id}/ | Change selected draft fields; supplying lines replaces the entire line list |
| DELETE | invoices/{id}/ | Delete a draft |
| POST | invoices/{id}/post/ | Send {} to issue the saved draft and post its stock and journal entries |
| POST | invoices/{id}/void/ | Send {"reason":"Duplicate invoice"} to reverse an eligible posted invoice |

Lists return `count`, `next`, `previous` and `results` with 25 records per page. Invoices accept `?search=` for invoice number or customer and `?status=draft`, `posted` or `void`. Draft IDs remain stable after posting. The server computes invoice totals. Customers and catalog items can be managed in the web app.

## Example

1. Call the discovery URL and use the returned invoices and customers URLs. Replace the example IDs with your own.
2. Send a draft. A catalog line can use only `item_id` and `quantity` to use saved pricing, unit and GST. A free-text line requires a description, quantity and rate. Set `tax_inclusive` explicitly when needed, especially for mixed catalogs.
3. Use the invoice ID returned with HTTP 201 to edit or post it.

```sh
curl -H "Authorization: Token $NEXORA_TOKEN" http://127.0.0.1:8000/api/v1/

curl -X POST -H "Authorization: Token $NEXORA_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"customer_id":1,"date":"2026-12-04","lines":[{"description":"Binding","quantity":"2","rate":"100.00","tax_rate":"18.00"}]}' \
  http://127.0.0.1:8000/api/v1/businesses/1/invoices/
```

With tax-exclusive pricing the example totals 236.00, including 36.00 tax. Monetary amounts are returned as decimal strings. Detail responses include the customer name, line snapshots, taxes, subtotal, total, amount paid and balance due.

Validation errors return 400, invalid credentials 401, insufficient role permissions or a failed session CSRF check 403, unknown or inaccessible records 404, and business conflicts such as insufficient stock or editing a posted invoice 409. A successful deletion returns 204. A create request makes a new draft each time. After a network timeout, check the invoice list before repeating a create request.
