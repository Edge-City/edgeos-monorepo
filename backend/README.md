# Backend

FastAPI backend with PostgreSQL Row-Level Security (RLS) for multi-tenant data isolation.

## Tech Stack

- **Framework**: FastAPI 0.115+
- **Database**: PostgreSQL 15+ with RLS
- **ORM**: SQLModel (SQLAlchemy + Pydantic)
- **Migrations**: Alembic
- **Package Manager**: uv
- **Testing**: pytest + testcontainers

## Quick Start

### With Docker (Recommended)

From the project root:

```bash
# Copy environment template (works out of the box)
cp .env.example .env

# Start all services with hot reload
docker compose watch

# View logs
docker compose logs -f backend

# Shell into container
docker compose exec backend bash
```

The default `.env.example` is pre-configured for local development. No changes needed.

### Local Development (without Docker)

If you prefer running outside Docker, you need a PostgreSQL database running separately:

```bash
# Install dependencies
uv sync
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate   # Windows

# Set environment variables (or use .env file)
export POSTGRES_SERVER=localhost
export POSTGRES_USER=postgres
export POSTGRES_PASSWORD=yourpassword
export POSTGRES_DB=edgeos
export SECRET_KEY=dev-secret-key
export SUPERADMIN=admin@example.com

# Run development server
fastapi dev app/main.py

# Server runs at http://localhost:8000
```

## Project Structure

```
backend/
├── app/
│   ├── api/                    # API modules
│   │   ├── router.py           # Main router aggregation
│   │   ├── shared/             # Shared utilities
│   │   │   ├── crud.py         # BaseCRUD generic class
│   │   │   ├── dependencies.py # FastAPI dependencies
│   │   │   ├── enums.py        # UserRole, CredentialType, etc.
│   │   │   └── response.py     # ListModel, Paging types
│   │   └── {resource}/         # Resource modules
│   │       ├── router.py       # FastAPI router
│   │       ├── crud.py         # Database operations
│   │       ├── models.py       # SQLModel table definitions
│   │       └── schemas.py      # Pydantic schemas
│   ├── core/
│   │   ├── config.py           # Settings from environment
│   │   ├── db.py               # Database engine
│   │   ├── security.py         # JWT handling
│   │   ├── tenant_db.py        # Tenant connection manager + RLS
│   │   └── dependencies/       # Core dependencies
│   │       └── users.py        # SessionDep, TenantSession, CurrentUser
│   ├── services/
│   │   ├── email/              # Email service
│   │   ├── storage.py          # S3 file storage
│   │   └── approval/           # Approval logic
│   ├── alembic/                # Database migrations
│   │   └── versions/           # Migration files
│   ├── templates/emails/       # Jinja2 email templates
│   ├── utils/                  # Utility functions
│   └── models.py               # Model re-exports for Alembic
├── tests/                      # Test suite
└── scripts/                    # Development scripts
```

## API Modules

Each resource follows this pattern:

| File | Purpose |
|------|---------|
| `models.py` | SQLModel table definitions with relationships |
| `schemas.py` | Pydantic schemas (Base, Create, Update, Public) |
| `crud.py` | Database operations extending BaseCRUD |
| `router.py` | FastAPI endpoints |

### Available Resources

| Resource | Endpoint | Description |
|----------|----------|-------------|
| Auth | `/v1/auth` | Authentication (login, verify, logout) |
| Tenants | `/v1/tenants` | Tenant management (superadmin only) |
| Users | `/v1/users` | Backoffice user management |
| Humans | `/v1/humans` | End-user/attendee accounts |
| Popups | `/v1/popups` | Event configuration |
| Applications | `/v1/applications` | Event applications |
| Attendees | `/v1/attendees` | Approved attendees |
| Products | `/v1/products` | Purchasable items/tickets |
| Payments | `/v1/payments` | Payment records |
| Groups | `/v1/groups` | Group registrations |
| Coupons | `/v1/coupons` | Discount codes |
| FormFields | `/v1/form-fields` | Custom form fields |
| Dashboard | `/v1/dashboard` | Analytics endpoints |

## Dependencies (DI)

### Database Sessions

| Dependency | Use Case | RLS |
|------------|----------|-----|
| `SessionDep` | Superadmin operations, tenant management | No |
| `TenantSession` | Tenant-scoped operations (ADMIN/VIEWER) | Yes |

### Authentication

| Dependency | Returns | Use Case |
|------------|---------|----------|
| `CurrentUser` | User object | Backoffice endpoints |
| `CurrentHuman` | Human object | Attendee-facing endpoints |
| `CurrentTenant` | Tenant object | Public endpoints (via X-Tenant-Id) |

### Example Usage

```python
from app.core.dependencies.users import TenantSession, CurrentUser
from app.api.shared.response import ListModel, Paging

@router.get("", response_model=ListModel[ProductPublic])
async def list_products(
    db: TenantSession,      # RLS-enabled session
    _: CurrentUser,         # Require authentication
    skip: int = 0,
    limit: int = 100,
) -> ListModel[ProductPublic]:
    results, total = product_crud.find(db, skip=skip, limit=limit)
    return ListModel(
        results=[ProductPublic.model_validate(r) for r in results],
        paging=Paging(skip=skip, limit=limit, total=total)
    )
```

## Database

### Migrations

```bash
# Inside backend container
docker compose exec backend bash

# Create migration after model changes
alembic revision --autogenerate -m "Add new field"

# Apply migrations
alembic upgrade head

# Rollback
alembic downgrade -1

# View migration history
alembic history
```

### Multi-Tenant RLS

Row-Level Security ensures tenant isolation:

1. All tenant-scoped tables have a `tenant_id` column
2. RLS policies filter rows: `tenant_id = (SELECT public.app_effective_tenant_id())`
3. `app_effective_tenant_id()` resolves the tenant from the database login
   (`session_user`). It uses the `app.tenant_id` setting only for logins that belong
   to no tenant. Policies must never read `app.tenant_id` directly: the client controls it

In the migration that creates a tenant-scoped table, call
`add_tenant_table_permissions("my_table")` (`app/alembic/utils.py`). It sets the grants,
RLS and policy; don't write the policy by hand.

```python
# Automatic tenant filtering
products = product_crud.find(tenant_session)  # Only returns tenant's products
```

## Testing

```bash
# Run all tests with coverage
bash scripts/test.sh

# Run specific test file
pytest tests/test_rls.py -v

# Run specific test
pytest tests/test_rls.py -k "test_tenant_isolation"

# Stop on first failure
pytest tests/ -x

# Whole suite in parallel, one worker per CPU (what CI runs)
uv run pytest -n auto
```

Tests use testcontainers for isolated PostgreSQL instances; under `-n` each
worker starts its own. SimpleFI and SMTP are replaced by in-memory fakes
(`simplefi` and `sent_emails` fixtures in `tests/conftest.py`), so tests never
reach the network.

## Code Quality

```bash
# Type checking + linting
bash scripts/lint.sh

# Auto-fix and format
bash scripts/format.sh

# Individual commands
uv run ruff check app     # Lint
uv run ruff format app    # Format
```

## Creating a New Resource

1. Create `api/{resource}/` directory
2. Add `models.py`:
   ```python
   from sqlmodel import SQLModel, Field
   from uuid import UUID

   class ResourceBase(SQLModel):
       name: str

   class Resources(ResourceBase, table=True):
       id: UUID | None = Field(default_factory=uuid4, primary_key=True)
       tenant_id: UUID = Field(foreign_key="tenants.id")
   ```
3. Add `schemas.py`:
   ```python
   class ResourceCreate(ResourceBase):
       pass

   class ResourceUpdate(SQLModel):
       name: str | None = None

   class ResourcePublic(ResourceBase):
       id: UUID
   ```
4. Add `crud.py`:
   ```python
   from app.api.shared.crud import BaseCRUD

   class ResourceCRUD(BaseCRUD[Resources, ResourceCreate, ResourceUpdate]):
       def __init__(self):
           super().__init__(Resources)

   resource_crud = ResourceCRUD()
   ```
5. Add `router.py` with endpoints
6. Register in `api/router.py`
7. Import model in `app/models.py`
8. Create migration: `alembic revision --autogenerate -m "Add resources"`

## Environment Variables

See the root `.env.example` for a complete list with defaults. Key variables:

### Required

| Variable | Default | Description |
|----------|---------|-------------|
| `POSTGRES_SERVER` | `db` | Database host (`db` for Docker) |
| `POSTGRES_PORT` | `5432` | Database port |
| `POSTGRES_USER` | `postgres` | Database user |
| `POSTGRES_PASSWORD` | - | Database password |
| `POSTGRES_DB` | `edgeos` | Database name |
| `SECRET_KEY` | - | JWT signing key (generate with `openssl rand -hex 32`) |
| `SUPERADMIN` | `admin@example.com` | Initial superadmin email |

### Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `POSTGRES_SSL_MODE` | `prefer` | SSL mode (`prefer`, `require`, `disable`) |
| `SMTP_HOST` | - | SMTP server (empty = emails disabled) |
| `SMTP_PORT` | `587` | SMTP port |
| `SMTP_USER` | - | SMTP username |
| `SMTP_PASSWORD` | - | SMTP password |
| `SENDER_EMAIL` | `noreply@example.com` | From address for emails |
| `STORAGE_ENDPOINT_URL` | `http://localhost:9000` | S3-compatible endpoint |
| `STORAGE_ACCESS_KEY` | `minioadmin` | S3 access key |
| `STORAGE_SECRET_KEY` | `minioadmin` | S3 secret key |
| `STORAGE_BUCKET` | `edgeos` | S3 bucket name |
| `REDIS_URL` | `redis://redis:6379` | Redis connection URL |
| `OUTBOUND_WEBHOOKS_ALLOW_PRIVATE` | `false` | In the `dev` environment only, allow HTTP and non-public webhook destinations |
| `SENTRY_DSN` | - | Sentry DSN for error tracking |
| `THIRD_PARTY_ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | SSO and third-party OTP JWT lifetime (1–60 minutes); old `SSO_ACCESS_TOKEN_EXPIRE_MINUTES` env name accepted as fallback |
| `THIRD_PARTY_REFRESH_TOKEN_IDLE_DAYS` | `8` | Refresh inactivity window (1–30 days), capped at absolute grant expiry |
| `THIRD_PARTY_GRANT_EXPIRE_DAYS` | `30` | Absolute third-party authorization lifetime (1–90 days), never extended by refresh |

For local development with Docker, all defaults work out of the box. For production, see the main README.

### Outbound webhooks

Tenant admins can configure an HTTPS destination for `payment.approved` and
limit it to a gathering or receive events for all gatherings. Slack incoming
webhook URLs work directly: Slack renders the payload's `text` field. Create
the webhook disabled, send a **TEST** delivery from the backoffice, then enable
it. Keep the URL private; the backoffice displays only the destination origin.

Live events follow the first committed approval, including manual approvals.
Free orders, admin grants, and application fees are excluded. Each event
contains the full order amount in its original currency, purchased items,
ticket count, and sale time, with no buyer information.

For custom receivers, verify `X-EdgeOS-Signature` (`t=<unix>,v1=<hex>`) using
HMAC-SHA256 and the exact bytes `t + "." + raw_body`. The signing secret is
shown only when created or rotated. EdgeOS retries HTTP 429, 5xx, and connection
failures, but not ambiguous read or write failures. Delivery is best-effort and
does not require Redis.

Each live event is sent once per webhook: only the request that commits the
payment's single `pending` → `approved` transition (serialized by a row lock)
schedules it, so provider replays and repeated approvals do not send again.
Receivers should still deduplicate by the `X-EdgeOS-Delivery` UUID, which is
derived from the webhook and the payment and stays stable across retries.

### Native waivers

Waivers are off by default. Create and publish an approved waiver before
setting the popup's `waivers_enabled` flag. Every publication freezes the text
and signing settings; an unchanged draft does not create a new version. The
template API can prepare drafts before the popup is enabled.

| Setting | Purpose |
| --- | --- |
| `WAIVER_HMAC_ACTIVE_KEY_ID` | Key ID for new publications, executions, voids, and legacy seals. These operations require a valid active key. |
| `WAIVER_HMAC_KEYS` | Secret JSON object mapping IDs to independently generated, random secrets of at least 32 bytes. Add the new key before changing the active ID. Keep old secrets under their original IDs to verify prior records. |
| `WAIVER_STORAGE_BUCKET` | Dedicated private S3 bucket, distinct from `STORAGE_BUCKET`. Use the normal `STORAGE_*` credentials, with `s3:GetBucketPolicyStatus`, `s3:GetBucketAcl`, `s3:PutObject`, and `s3:GetObject` access for the archive. Block public access and keep the bucket out of any uploads CDN. |

Signatures are committed before PDF generation or SMTP delivery. An authorized
download retries PDF generation if no archive exists yet. After a PDF has
been archived, a missing or mismatched object fails verification instead of
being overwritten; restore the original object from backup. Keep old HMAC
keys and PDF backups under the same retention policy as their executions.
Signed and reminder emails link to the authenticated portal; tenant email
template overrides are `waiver_signed` and `waiver_reminder`.

Clearance uses authenticated publications, executions and approved imports.
Missing or invalid evidence keys can show **Needs staff review**, not **Missing**.
Restore the original key or have an admin review and void the execution with a
reason. An unverifiable legacy approval can be rejected by an admin with a
reason. Until resolved, the affected attendee cannot re-sign or get a reminder.

For gathering-wide status filters, each API worker can reuse previously
verified native evidence. PostgreSQL fingerprints the service seals and
database-generated write revisions of the execution and every participant.
Changes to those rows, the verified publications, the re-sign boundary, or the keyring
prevent reuse. A cold worker verifies the evidence itself; there is no
tenant-writable clearance table or cache to rebuild after a restore.

Native waivers use one migration and one sealed evidence format. The current
publication comes from the verified history, not a writable draft pointer.
If the effective re-sign cutoff cannot be verified, collection, retries,
handoffs and reminders stop until the relevant key is restored or a newer
verified re-sign publication supersedes it. Downgrade is for an unused schema
only; use a forward fix or coordinated restore if waiver records exist.

In the backoffice waiver template editor, select **Start a draft** and enter
the gathering's approved text. Saving a draft does not publish or enable it.

Only admin and superadmin staff JWTs can enable or disable collection through
the API. The popup change and actor are audited there. As elsewhere in EdgeOS,
holders of a tenant read/write database credential are fully trusted. They can
change settings, reassign attendee links, and read that tenant's evidence
directly. Seals make direct edits to sealed records detectable. Raw audit rows
are not proof of who signed, approved, or published anything.
Existing check-in authorization is unchanged; waiver advice is included only
for staff JWTs.

Sentry request-body capture is disabled. The app drops waiver request logs
and traces from Sentry. Waiver error reports retain exception types and source
locations, not locals, exception text, parameters, attachments, or baggage.
The backend strips waiver query strings from Uvicorn access logs. Before
enabling collection in production, verify that CDN, ingress, and reverse-proxy
logs also omit query strings for `/api/v1/waivers` and its descendants.

#### SmartWaiver archive

Each worker accepts one import outside the normal request queue. Concurrent
imports on that worker return 429. Uploads time out after 180 seconds. Allow
temporary disk for the upload and up to 256 MiB of validated originals per
worker. With custom concurrency settings, reserve at least
`MAX_CONCURRENT_REQUESTS + 3` threads and `2 × MAX_CONCURRENT_REQUESTS + 3`
connections in each pool including overflow. Defaults already cover this.

Import a Participant CSV and either original PDFs named by waiver ID or a ZIP
of those PDFs. The CSV limit is 5,000,000 bytes and 20,000 rows. The PDF
limits are 24 MiB each, 2,000 files, and 256 MiB total. ZIPs also have a 256
MiB compressed limit and a central directory limit of 2 MiB and 2,000 entries,
checked before opening the ZIP. Use a single-disk, non-ZIP64 archive with
stored or deflated files. Entry paths are never extracted. Unsupported entries
and invalid PDFs are reported by index without returning the original names.

PDF validation on Linux uses pikepdf/QPDF with recovery disabled. The isolated
child checks unencrypted documents of 1–256 pages with no structural warnings:
384 MiB address space, 3 CPU seconds, 5 wall seconds, and zero-byte file-size
and core-dump limits. Split large imports if they exceed the 90-second
validation budget. Each API process runs at most two validators at a time.
This is a structural check, not a malware scan or proof that the original
applies. The private archive keeps the original bytes; staff receive
attachment-only downloads, never an inline preview.

Each validated link is sealed to the tenant, popup, imported record, CSV
provenance, object key and SHA-256 digest. Keep old signing keys available for
archive verification. For an old unsealed link, reimport the same CSV
provenance with the correct original PDF; the attachment change is audited.
A sealed link does not accept a replacement. Restore missing sealed bytes from
the original or a backup.

Confirming or manually matching an attendee records identity only. An admin
must review whether the original applies to that attendee and gathering, then
approve coverage separately with `POST /api/v1/waivers/{popup_id}/legacy/{record_id}/coverage`.
Submit the reviewed `approval_revision` as `expected_approval_revision`.
If the attendee could have been under 18 when signing, the imported record
must name a guardian. A filename that matches multiple CSV IDs is ambiguous,
even if one matches the whole stem.
The API verifies the archive seal and bytes and audits the approval. Rejection
or changing the matched attendee clears coverage. A forced re-sign invalidates
older approvals, and a document signed before the latest cutoff cannot be
approved again. Legacy listing audits the actor and result count, not the
search terms or participant data.

### Third-party refresh tokens

SSO exchange and third-party OTP authentication issue a short-lived JWT plus a
rotating refresh token. Normal portal/backoffice JWT lifetimes are unchanged.
See the [partner integration contract](../examples/third-party-sso/INTEGRATION.md)
for response fields, refresh/revoke routes, portal disconnect controls and
client rollout requirements.

Apply migration `a1d3f5b7c9e2` before deploying. Grant and refresh storage is
backend-private, with forced tenant RLS and no tenant application/viewer role
privileges. Only hashes of refresh credentials are persisted. Authentication of
new grant-bound JWTs performs online checks (no revocation cache), so the
database must be available; failures do not fall back to trusting JWTs alone.
Existing JWTs without a grant ID retain their previous expiry behavior and
cannot be converted into refresh credentials.

Run the retention job daily in the intended environment:

```bash
cd backend
uv run python scripts/purge_third_party_grants.py
```

It deletes grants more than one day past their **absolute** expiry in bounded
batches and cascades their refresh history. Consumed ancestors of a live grant
must remain available for replay detection. Revoking a grant does not revoke
separate personal/agent API keys; those keep their own lifecycle.

## Public tenant database endpoint

Set `TENANT_DB_PUBLIC_HOST` (for example, `db.edgeos.world`) only after the
tenant PostgreSQL listener on port 5432 has been verified. This setting
controls the host shown in tenant credentials and adds `sslmode=verify-full`
to copied backoffice URLs. Client drivers must trust the database server's CA.
The setting does not enable TLS on PostgreSQL, publish a port, or change the
backend's internal `POSTGRES_SERVER`, `POSTGRES_PORT`, or `POSTGRES_SSL_MODE`.
Leave it unset to preserve the existing credentials response and copied URL.

## Scheduled jobs

Some features rely on a background job that runs on a recurring schedule.
Jobs are exposed as plain Python module entrypoints (no HTTP endpoint, no
auth surface) so any scheduler that can run a container or invoke a Python
process on an interval is enough — the scheduler configuration lives in your
deployment, not in this repository.

### Available jobs

| Job | Module | Recommended interval | Description |
|-----|--------|----------------------|-------------|
| Check-in pass dispatch | `app.jobs.checkin_pass_dispatch` | Hourly | Sends the check-in pass email (with QR codes) to buyers whose popup is within the send window (`start_date - checkin_pass_lead_days <= now < end_date`). Idempotent. |

### Invoking a job

```bash
uv run python -m app.jobs.checkin_pass_dispatch
```

Exit code is `0` when the dispatch completes (possibly a no-op when nothing is
due) and `1` when at least one buyer failed. A Postgres advisory lock protects
against overlapping runs, so occasional schedule overlap is safe.

### Scheduling examples

These are reference snippets only — no infrastructure code ships in this repo.

Plain crontab:

```cron
0 * * * * docker run --rm --env-file /etc/edgeos.env edgeos-backend \
  uv run python -m app.jobs.checkin_pass_dispatch
```

Kubernetes CronJob:

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: checkin-pass-dispatch
spec:
  schedule: "0 * * * *"
  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
            - name: dispatch
              image: ghcr.io/your-org/edgeos-backend:latest
              command: ["uv", "run", "python", "-m", "app.jobs.checkin_pass_dispatch"]
              envFrom:
                - secretRef:
                    name: edgeos-env
```

AWS EventBridge Scheduler → ECS RunTask: target an ECS task definition that
shares the backend image and uses the command override
`["uv","run","python","-m","app.jobs.checkin_pass_dispatch"]`.

### Adding a new job

1. Create `app/jobs/<your_job>.py` with a `main() -> int` function and an
   `if __name__ == "__main__": sys.exit(main())` block.
2. Keep the heavy logic in `app/services/`. The job module should only
   orchestrate: open a session, call the service, log the result, return an
   exit code.
3. Add a row to the table above.

## API Documentation

When running, documentation is available at:

- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc
- **OpenAPI JSON**: http://localhost:8000/api/v1/openapi.json
