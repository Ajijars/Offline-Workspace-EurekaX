# EurekaX — Multi-Tenancy Architecture Proposal

**Current Reality:** EurekaX is **single-tenant, multi-user** (`users` has no `tenant_id` column; Qdrant ACLs and API routes default `tenant_id="default"`). Do **not** market or deploy EurekaX as multi-tenant SaaS until the migration below is executed with verified backups.

## 1. Target Tenancy Model (Logical Isolation, Shared Control Plane)

| Layer | Current State | Target Multi-Tenant Design |
|---|---|---|
| Identity & JWT | `User(id, role, ...)` | Add `tenants(id, slug, status, plan)` table, `User.tenant_id NOT NULL FK`, embed `tid` claim in signed JWTs, never accept `tenant_id` from request bodies |
| RBAC | 5-role hierarchy (`restricted`..`super_admin`) | Split `tenant_admin` (scoped to `user.tenant_id`) vs `super_admin` (global control plane); forbid `tenant_admin` from reading other tenants' users/audits |
| Relational DB | Shared SQLite (`data/eurekax.db`) | PostgreSQL with mandatory `tenant_id` column + **Row-Level Security (`FORCE ROW LEVEL SECURITY`)** bound to `SET LOCAL app.tenant_id` per transaction |
| Vector Store (Qdrant) | Single `sih_documents` collection (`tenant_id="default"`) | Mandatory non-empty `tenant_id` payload filter (fail closed if missing) OR per-tenant collections (`docs_<tenant_id>`) for regulated tiers |
| Filesystem & Sandbox | `workspace/users/<uid>/` | `workspace/tenants/<tid>/users/<uid>/` with canonical containment + per-tenant Docker volume mounts & CPU/RAM quotas |
| Checkpoints & HITL | `_scoped_thread_id(tenant, user, thread)` | Already tenant-prefixed; migrate `langgraph_checkpoints.db` to Postgres checkpointer for HA |
| Background Jobs | `ScheduledJob.created_by` | Add `tenant_id` NOT NULL; re-verify tenant active status + creator active status at execution time |
| Model & Quotas | Global Ollama / rate limits | Per-tenant token/upload/storage quotas, model allowlists, and SlowAPI keys scoped by `tid` |

## 2. Non-Destructive Migration Sequence
1. Backup live DB + Qdrant + `.env` (SHA-256 verified).
2. Add `tenants` table and seed `"default"` tenant; add nullable `tenant_id`, backfill `"default"`, verify row counts, then enforce `NOT NULL`.
3. Backfill Qdrant payloads where `tenant_id` is absent to `"default"` before enforcing strict `must` tenant matching.
4. Roll out cross-tenant negative integration tests across auth, RAG, streaming, WS, files, SQL, HITL, notebooks, pipelines, OKF, and audit logs.
