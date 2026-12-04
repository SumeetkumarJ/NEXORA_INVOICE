# Decisions and assumptions

1. **Tenancy:** shared schema with a `business` column (see `MULTITENANCY.md`).
2. **Tax region:** India GST (CGST/SGST/IGST, HSN/SAC, GSTIN with checksum validation, GSTR-1/3B style summaries).
   Other regions would replace `apps/core/gst.py`, the tax lines and the GST reports.
3. **Own ledger instead of `django-ledger`/`django-accounting`:** the posting map is short, specific to this
   product, and needs append-only guarantees and tenant scoping that third-party packages do not provide.
4. **No DRF API in this iteration:** HTMX server-rendered UI first; an API can reuse the service layer unchanged.
5. **Logic lives in services** (`apps/*/services.py`); views parse input and call a service; models hold fields and
   constraints only.
6. **Single Invoice / PurchaseBill table per side** with a `doc_type` (invoice, credit note, quotation / bill, debit
   note, purchase order). They share totals, numbering and printing but differ in posting.
7. **Drafts are editable, posted documents are not.** To change a posted document: void it (reversal) and
   re-issue, or raise a credit/debit note.
8. **Customer advances** are not a separate object: an unallocated payment is simply a credit on the party's AR
   account, applied later with `allocate_payment`.
9. **Expense categories are ledger accounts** of type Expense, so reports and the chart of accounts stay in sync.
10. **Weighted-average costing** only.
11. **Migrations** are generated with `make migrations` and committed (see README).
12. **Scope.** Dark mode and the versioned billing REST API are included. Recurring documents, bank reconciliation workflows and MFA are outside this build.
