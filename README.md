# GrowthOS AI backend

FastAPI + SQLAlchemy 2 + Alembic modular monolith. This repo currently implements **Phases 1-4** (Foundation, Core workflows, Business operations, Integrations):
auth, workspace tenancy and roles, audit log, error envelope, rate limiting, dashboard, content CRUD,
AI draft generation, approval workflow, brand profile, publishing calendar, leads/CRM and research reports.

## Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # edit DATABASE_URL and SECRET_KEY
alembic upgrade head
uvicorn app.main:app --reload   # docs at /docs (disabled when APP_ENV=production)
pytest
```
Tests use in-memory SQLite and mocked providers; no services needed.

## Docker
`POSTGRES_PASSWORD=... docker compose up --build` (untested in the initial delivery; Docker was not available on the dev machine).

## Conventions
- Base path `/api/v1`; errors use `{"error": {code, message, details, request_id}}`.
- Pagination: `limit` (1-100) + opaque `cursor`; responses are `{items, next_cursor}`.
- Active workspace: `X-Workspace-Id` header (validated against membership), defaulting to the user's oldest active membership. Routes under `/workspaces/{id}` authorise against the path id.
- Refresh tokens are opaque, stored as SHA-256 hashes, rotated on every use. Reusing a rotated token revokes its whole family.
- Email is sent through `app/providers/email`; only a console provider exists (dev: logs the link; tests: in-memory outbox).

## Phase 1 decisions to confirm
- Inviting a member requires an existing registered user (no email-invite flow yet).
- Member invite/role changes require a verified email (`POST /auth/verify-email`).
- Rate limiter is in-process; use a Redis-backed one before running multiple API replicas.
- Refresh token is returned in the JSON body, not an HttpOnly cookie. Switch if the frontend prefers cookies (adds CSRF handling).
- Not yet built: Phase 5 (metric snapshots, analytics endpoints, exports, monitoring).

## Phase 2 notes
- AI: set `AI_PROVIDER=openai` with `OPENAI_API_KEY` and `OPENAI_MODEL`, or `AI_PROVIDER=mock` for offline dev. Unset returns 503 `AI_NOT_CONFIGURED`. Output is validated and saved as a `draft`; generation never submits, approves or publishes. Each call is recorded in `ai_generations` (model, tokens, cost). Cost is null unless `AI_INPUT_COST_PER_1M` and `AI_OUTPUT_COST_PER_1M` are set. Limit: `AI_DAILY_LIMIT_PER_WORKSPACE` per rolling 24 h.
- Content states: `draft -> awaiting_approval -> approved`; reject returns to `draft` with a comment. Editing approved content resets it to `draft`. Scheduled/published/failed transitions are defined in `content_state.py` for Phase 3/4. Approve/reject need `content:approve` (admin, owner).
- `ALLOW_SELF_APPROVAL=true` lets a submitter approve their own content (needed for solo workspaces). Set false to require a second person. Confirm the policy.
- `Idempotency-Key` header is supported on `POST /content`, `/content/generate` and `/content/{id}/duplicate`. Replays return the stored response with `Idempotency-Replayed: true`.
- Dashboard `leads` is `not_available` (null values) until Phase 3; `social_metrics` is `not_connected` until Phase 4. Priorities list pending approvals (medium) and failed publishes (high).
- `media_assets` exists only so the brand logo can reference it. Upload/presign comes with the storage provider.

## Phase 3 notes
- Calendar: only `approved` content can be scheduled; `scheduled_at` must be timezone-aware and in the future and is stored/returned in UTC (the list response carries the workspace timezone for display). Editing scheduled content requires cancelling the schedule first. `publish-now` needs a connected account that can publish to the content's platform (see Phase 4).
- Leads: `leads:manage` is admin/owner only, following the role table (editors work on content/research). Everyone in the workspace can read. Pipeline transitions are validated in `lead_state.py` (`won` is terminal; `lost` can reopen to `new`/`researched`). Stage changes are written to the audit log and the lead timeline. Drafting outreach stores an AI draft as a timeline activity (`outreach_draft`), moves `new`/`researched` leads to `contact_drafted`, and sends nothing. The prospect's email address is not sent to the AI provider.
- Research: `POST /research` returns 202 and runs the job in a FastAPI background task (lost if the process restarts; with `TASK_BACKEND=celery` it runs as the `run_research_job` Celery task). Sources come only from the configured research provider; no real provider is chosen yet, so `RESEARCH_PROVIDER` is empty (503 `RESEARCH_NOT_CONFIGURED`) or `mock` for development. AI analysis is stored separately from sources, and any finding that does not cite a stored source is dropped. If AI fails, the report still completes with its sources and `analysis.status="unavailable"`.
- `POST /research/{id}/mark-reviewed` is an addition to the spec: briefs and leads can only be created from a reviewed report.

## Phase 4 notes
- **No real social provider is enabled.** Only a `mock` adapter exists (refused in production). A real adapter (LinkedIn, Meta, ...) must be written against that provider's verified API access and app review, tested on a staging account, then registered in `providers/social/registry.py` and listed in `ENABLED_PROVIDERS`. Until then `GET /integrations` returns no providers and connect returns 404 `PROVIDER_NOT_AVAILABLE`.
- OAuth: `state` is single-use (10 min) and bound to provider, workspace and user; PKCE (S256) where the adapter supports it; the redirect URI is built server-side from `OAUTH_REDIRECT_BASE_URL` (the client cannot supply one); the callback re-checks that the initiator still has `integrations:manage` and then redirects the browser to `FRONTEND_ORIGIN/settings/integrations?status=...`.
- Tokens are Fernet-encrypted in the `secrets` table; `integrations.token_secret_ref` holds only the id. Set `TOKEN_ENCRYPTION_KEY` (required in production). Key rotation is not implemented. The `SecretStore` can be swapped for a cloud secrets manager.
- Publishing: `scheduled` items are published by the `publish_content` task. `dispatch_due_publications` (Celery beat, every 60 s) enqueues due items. A conditional-update claim makes redelivery safe. Transient errors retry with backoff (30 s doubling, max 1 h, `PUBLISH_MAX_ATTEMPTS`); permanent errors mark the content `failed` with `publish_error_code` and keep the draft. Approval and the integration are rechecked immediately before publishing. A crash after the provider accepted a post but before the database commit could cause one duplicate attempt after the lease expires; adapters receive a stable `idempotency_key` to prevent that where the provider API allows.
- `TASK_BACKEND=inline` (default) runs publish-now and research in the API process; scheduled publishing and token refresh need the Celery worker and beat (`docker-compose.yml` defines both; untested, no Redis or Docker here).
- Failed content can be retried with `publish-now` or `schedule` (no re-approval needed unless it was edited).
- Webhooks: `POST /webhooks/{provider}`, HMAC-SHA256 over `<X-Timestamp>.<body>` (`X-Signature`), 5 min tolerance, replayed event ids rejected with 409. Secrets come from `WEBHOOK_SECRETS`. Only `integration.revoked` has an effect (flags the integration `action_required`). Real providers have their own signature schemes; each adapter implements `verify_webhook`.
- Analytics sync (`sync_provider_analytics`) and metric snapshots belong to Phase 5.
