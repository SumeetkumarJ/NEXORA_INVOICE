# Architecture

```
config/                 settings (base/dev/test/prod), urls, celery
apps/
  core/                 tenancy context, abstract models, permissions, money/GST/pricing (pure Python), CRUD factory,
                        document form helpers, export, middleware, dashboard
  accounts/             custom User (email login), signup/login/logout
  tenants/              Business, Membership (roles), NumberSeries, plan limits, onboarding + sample data
  parties/              customers & suppliers, opening balances, statements
  inventory/            items, units, categories, warehouses, stock ledger/levels, adjustments, transfers, costing
  ledger/               chart of accounts, append-only journal, posting engine, trial balance, GL, manual vouchers
  billing/              sales invoice / credit note / quotation: services, views, print/PDF, notifications
  purchases/            purchase bill / debit note / purchase order
  payments/             receipts & payments, FIFO/auto allocation, voids, fund transfers
  expenses/             expense entries (categories are ledger accounts)
  reports/              financial, receivable/payable, register, inventory and GST reports + CSV/XLSX export
templates/              Django templates (Tailwind + HTMX + Alpine)
static/js/              nexora-pricing.js (BigInt pricing, mirrors the server) + nexora.js (Alpine components)
tools/                  static_check.py, orm_check.py (consistency checks that need no Django install)
tests/                  unit (pure Python, JS parity) and integration (Django)
```

## Layers

```
HTTP request
  -> ActiveBusinessMiddleware        sets request.business + tenancy ContextVar (only via an active Membership)
  -> view (require_perm)             parses/validates input (forms), calls exactly one service
  -> service  (transaction.atomic)   rules, locking, numbering, stock, posting
       -> inventory.services         stock ledger + levels + weighted-average cost
       -> ledger.services            balanced, append-only journal
       -> tenants.services           gap-free numbering
  -> model                           fields + DB constraints only
```

Business rules live in `services.py` modules. The pricing, rounding, GSTIN, numbering and costing maths are pure
Python modules in `apps/core` so they can be tested without Django (54 unit cases, plus a randomized check of 1,500
documents that the browser's BigInt implementation equals the server's Decimal one).

## Finalizing an invoice (`billing.services.finalize_invoice`)

One `transaction.atomic` block:

1. lock the invoice row (`SELECT ... FOR UPDATE`), require `draft`, check the period lock
2. re-price the stored lines with the pricing engine and refuse if stored totals differ
3. plan quota check
4. lock the touched items in ascending id order (deadlock-safe) and check stock for all lines together
5. allocate the next number from `NumberSeries` (row lock; gap-free; rolls back with the transaction)
6. write stock ledger rows, update levels + item cache, capture COGS at average cost
7. post the balanced journal entry (re-verified from the DB)
8. mark posted; settle a credit note against its invoice if applicable
9. optionally record the counter payment (allocated to this invoice)
10. after commit: queue an email notification (best effort, never fails the invoice)

Any exception rolls back all of it, including the number.

## Frontend

Server-rendered Django templates. **HTMX** swaps partials (add-row, item autocomplete, party info, list filtering).
**Alpine.js** holds the invoice form state and computes totals live with `nexora-pricing.js`; the server always
recomputes on save. Each line is `items-<n>-<field>`; the server accepts gaps in `<n>` so rows can be added and
removed freely.
