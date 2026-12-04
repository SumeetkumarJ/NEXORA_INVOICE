# NEXORA Unified

A Django billing and accounting app with one login, business switcher and database. Start here to try it with fictional customers, stock and invoices.

## Run locally

From the directory containing `manage.py`, on macOS or Linux with Python 3.12:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open http://127.0.0.1:8000/ and sign in using the email and generated password printed by `seed_demo`. Run the seed command once. On Windows, create the environment with `py -3.12 -m venv .venv` and activate it with `.venv\Scripts\activate`. To start with an empty business instead, skip the seed command and select **Create an account**.

## REST API and invoice preview

Open **Sales → Invoices**. Search by invoice number or customer, filter by payment or status, then choose **Preview** to see line items, GST and the balance. Select **Edit draft** or **Print invoice** from the preview when available. The preview uses the same authenticated REST API as external clients.

The API starts at `/api/v1/`. Sign in to the app to open this address in your browser. For an external client, see [API endpoints, authentication and examples](docs/REST_API.md). When upgrading a previous install, back up your database, install the updated requirements and run `python manage.py migrate` before restarting. Keep your existing database and attachments in their configured locations.

## Billing

Select **New invoice**, choose a customer and enter an item, quantity and rate. **Save as draft** keeps the invoice editable. Open the draft from **Sales → Invoices** to edit or delete it. **Save & post** issues the numbered invoice and posts the stock and accounting entries. A posted invoice supports receipts, A4 or 80 mm printing, and controlled reversal or credit notes. For PDF generation on the server, install the optional dependencies in `requirements-pdf.txt` and the native libraries described in the Dockerfile.

## Included workflows

This package combines the billing core from `nexora.zip` with the REST API and workspace from `NEXORA-Unified-REST(1).zip`. The browser and API share the same invoices, business permissions, stock movements and journal entries.

| Area | What you can do |
|---|---|
| Sales and purchases | Convert quotations to invoices and purchase orders to bills. Record sales returns with credit notes and purchase returns with debit notes. |
| Counter billing | Search the item catalog, see live totals, record payment at checkout and print on A4 or 80 mm paper. Use Ctrl+S to save a draft, Ctrl+Enter to post, and Alt+N for another line. |
| Inventory | Manage items, units, categories and warehouses. Check low stock, adjust quantities, transfer stock and review movements and weighted-average valuations. |
| Payments and accounting | Record receipts, advances, supplier payments, fund transfers and expenses. Review party statements, the double-entry ledger, trial balance, balance sheet and profit and loss. |
| Dashboard and reports | Compare monthly sales and purchases, inspect receivables and payables, and export reports as CSV or XLSX. GST reports include a GSTR-3B-style summary, GSTR-1 B2B and B2C sales, and HSN/SAC totals. Government filing and e-invoice submission require separate integrations. |
| Team and workspace | Switch businesses, manage roles and branches, upload private documents, review invoice activity, update a profile and change a password after signing in. |
| REST access | Read customers and items. Create, edit, delete, post and void invoices according to document status and the user's permissions. |

The browser assets are bundled for local use. The project also includes database models for banking, POS registers, sales orders, notifications, support, integrations and subscriptions. These modules have limited user-facing workflows. Both source archives contain application code. Use `seed_demo` to generate sample business records.

## Verification

```sh
python -m pip install -r requirements-dev.txt
python manage.py check
python manage.py makemigrations --check --dry-run
python -m pytest -q
```

SQLite is the default for development. The two tests for concurrent transactions require PostgreSQL. Set `DATABASE_URL` to a test PostgreSQL instance to run them. `docs/previews/` contains screenshots of the running app using demo records.

Private attachments default to `private_documents/`. In deployment use persistent storage for that directory, keep it outside the public media root, and include it in backups. The library can be relocated with `PRIVATE_DOCUMENT_ROOT`.
