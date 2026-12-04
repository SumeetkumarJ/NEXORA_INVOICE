# Security notes

Checklist against the OWASP Top 10, and what is and is not covered.

| Area | Status |
|---|---|
| Broken access control | Per-view permission decorator + role matrix; tenant manager fails closed; object lookups always include `business`. Covered by tests. |
| Cryptographic failures | Django password hashing (PBKDF2), min 10 chars + common/numeric validators. Secrets from the environment; `prod.py` refuses the default `SECRET_KEY`. |
| Injection | ORM only, no raw SQL. Spreadsheet exports neutralise formula injection. Templates autoescape; JSON for Alpine/HTMX data is passed through autoescaped attributes or `json_script`. |
| Insecure design | Posted accounting records are immutable; money is Decimal; state transitions are explicit and tested. |
| Security misconfiguration | Production settings: HTTPS redirect, HSTS, secure cookies, `X-Frame-Options: DENY`, nosniff, referrer policy. |
| Vulnerable components | Pinned lower bounds; run `pip-audit` in CI for your own environment. |
| Authentication failures | Email login. **Not included:** MFA/TOTP, login throttling, account lockout, email verification. Add `django-axes` / `django-allauth` before launch. |
| Integrity failures | CSRF on all forms (HTMX sends the token header). Logout is POST-only. Open-redirect check on `next`. |
| Logging | Request errors go to the console/Sentry; no secrets or personal data are logged deliberately. **No immutable audit-log UI** beyond the append-only journal and stock ledger. |
| SSRF | No server-side fetch of user-supplied URLs. |

## Known gaps to close before production

* **Uploaded files** (logos, signatures, expense attachments, item images) are tenant data. In `DEBUG` they are
  served by Django; in production serve them from private object storage with signed URLs. Do **not** expose
  `MEDIA_ROOT` through the web server.
* **CDN scripts** (`NEXORA_USE_CDN=true`) are convenient for development. For production run `make vendor css`,
  set `NEXORA_USE_CDN=false`, and add a Content-Security-Policy.
* Add rate limiting on `/accounts/login/` and `/accounts/signup/`.
* PostgreSQL Row Level Security is a recommended second line of defence (see `MULTITENANCY.md`).
