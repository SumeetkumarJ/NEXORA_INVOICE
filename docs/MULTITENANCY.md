# Multi-tenancy in NEXORA

## Decision

**Shared database, shared schema, `business` discriminator on every tenant-owned row.**

Every tenant-owned model inherits `TenantOwnedModel` (`apps/core/models.py`) which carries a
`business` foreign key (`on_delete=PROTECT`).

## Why not `django-tenants` (schema per tenant)?

| Concern | Shared schema (chosen) | Schema per tenant |
|---|---|---|
| Onboarding a new business | One INSERT plus seeding | `CREATE SCHEMA` + run every migration (seconds to minutes) |
| Running a migration | Once | Once **per tenant**; thousands of tenants means long, failure-prone deploys |
| Connections / catalog size | Small | `search_path` switching, huge `pg_catalog`, slower planning/backups past a few thousand schemas |
| Cross-tenant analytics (admin, billing, support) | One query | Needs UNION across schemas |
| Per-tenant backup / restore / export | Filter by `business_id` (needs tooling) | `pg_dump -n schema` is trivial |
| Hard isolation / noisy neighbours | Application-enforced (+ optional RLS) | Stronger; per-tenant database is stronger still |
| Data-leak blast radius of a bug | A missing filter leaks across tenants | A bug is contained to one schema |

NEXORA targets many small and medium businesses, where cheap onboarding and simple migrations matter more than
per-tenant dump convenience. The leak risk is the real price, so isolation is enforced in layers.

## Isolation layers

1. **Fail-closed default manager.** `Model.objects` filters by the business in a request-scoped
   `ContextVar` and returns **no rows** when no business is active. Forgetting a filter yields an empty result
   instead of a leak. `Model.all_objects` is the explicit escape hatch (used by services which always filter by
   `business=` themselves, plus admin and management commands).
2. **Middleware** (`apps/core/middleware.py`) resolves the active business only from a *live, active*
   `Membership`. A tampered session id for a business the user does not belong to is ignored.
3. **Explicit filtering in every view and service.** Views query `Model.all_objects.filter(business=request.business)`;
   services take `business=` and reject objects from another business (`ValidationFailed`).
4. **Forms re-scope `ModelChoiceField` querysets** per request (`TenantFormMixin`). This is required, not
   cosmetic: querysets built at import time are built by the fail-closed manager and would be permanently empty.
5. **Permissions** (`apps/core/permissions.py`): every view declares the permission it needs; roles map to
   permission sets.
6. **Tests** (`tests/integration/test_tenancy.py`) assert that other tenants' rows cannot be read, edited,
   posted or deleted through the manager, services or HTTP.

## Optional hardening: PostgreSQL Row Level Security (not enabled)

The usual next step is `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` with a policy on
`current_setting('app.current_business')`, set per request with `SET LOCAL`. It is not enabled here because it
needs per-table migrations and a non-superuser application role. The design leaves room for it: the single
choke point is `set_current_business()` in `apps/core/tenancy.py`.

## Migrating to schema-per-tenant later

Because every table already has `business_id`, moving a tenant out is a filtered copy. A tenant exceeding
shared-database limits can be moved to its own database by routing on `business_id`.
