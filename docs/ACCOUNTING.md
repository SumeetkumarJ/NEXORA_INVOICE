# Accounting model

NEXORA is double-entry underneath. Documents are convenient views; the **journal is the source of truth**.

## Invariants

* Every posted document creates **one balanced journal entry** (sum of debits == sum of credits). This is checked
  before insert, and re-checked from the database after insert inside the same transaction.
* `JournalEntry` and `JournalLine` are **append-only** (`AppendOnlyModel`): `save()` on an existing row,
  `delete()`, and bulk `update()`/`delete()` raise `ImmutableRecord`.
* Corrections are **reversals**: voiding a document posts a mirror entry (and mirror stock movements). An entry
  can be reversed once; a reversal cannot be reversed.
* **Period lock:** nothing may be posted (or reversed) on or before `Business.books_locked_until`.
* A `CHECK` constraint forces each line to be strictly one-sided and positive.
* Party balances are derived from journal lines on the Accounts Receivable / Payable control accounts, tagged with
  the party. Stock quantity is derived from the stock ledger. `manage.py reconcile_balances` re-derives and compares.

## Posting map

| Document | Debit | Credit |
|---|---|---|
| Sales invoice | Accounts Receivable (party) = total | Sales = taxable; Other Income = extra charges; Output CGST/SGST/IGST/Cess |
|  | Round Off (if rounded down) | Round Off (if rounded up) |
|  | COGS (stock lines, at average cost) | Inventory |
| Credit note | Sales Returns; Output taxes; Inventory (at original cost) | Accounts Receivable (party); COGS |
| Purchase bill | Inventory (landed cost); Purchases (non-stock, residue); Input CGST/SGST/IGST/Cess (if ITC eligible) | Accounts Payable (party) |
| Debit note | Accounts Payable (party) | Inventory (at original landed cost); Input taxes |
| Payment received | Cash/Bank | Accounts Receivable (party) |
| Payment made | Accounts Payable (party) | Cash/Bank |
| Expense | Expense account (category) | Cash/Bank |
| Stock adjustment | Inventory (gain) / Stock Adjustment (loss) | Stock Adjustment (gain) / Inventory (loss) |
| Opening stock | Inventory | Opening Balance Equity |
| Party opening balance | AR / AP (party) | Opening Balance Equity (or reversed) |
| Fund transfer | Destination cash/bank | Source cash/bank |

Quotations and purchase orders are numbered but never post.

## Tax

* Rates are percentages per line. Intra-state supply splits GST equally into CGST + SGST; inter-state uses IGST.
  Place of supply defaults to the party's state, else the business state. Unknown means intra-state.
* Inclusive pricing back-calculates the taxable value; exclusive adds tax. Cess is carved out of the inclusive amount.
* Non-ITC purchase tax is capitalised into stock/purchase cost. Additional charges on a bill are allocated to stock
  lines pro-rata to taxable value (landed cost).

## Rounding

All money is `Decimal`, quantized with `ROUND_HALF_UP` to 2 places (quantity 3, unit cost 4). The document total is rounded to a whole unit (switchable per
business) and the difference posts to the Round Off account. The browser preview (`static/js/nexora-pricing.js`)
uses BigInt integer maths and is tested against the Python engine on 1,500 random documents.

## Inventory costing

Weighted average, per item across warehouses. Receipts re-average; sales leave at the current average and record
the cost for COGS; returns and voids use the original cost. FIFO and batch/serial tracking are not implemented.

## Numbering

`NumberSeries` has one row per business / document type / financial year, locked with `SELECT ... FOR UPDATE`
inside the posting transaction: numbers are unique, gap-free, and a rolled-back posting gives its number back.
Format and prefixes are configurable per business.
