# EurekaX — Database & Data Flow Analysis

**Audit Date:** 2026-12-21  
**Verified Live Integrity (Read-Only):** Zero database mutations performed during discovery.

---

## 1. Storage Systems Inventory

| System | Path / Config | Size / Rows | Integrity | Issues |
|---|---|---|---|---|
| **Primary SQLite** | `data/eurekax.db` *(hardcoded in `app/db/database.py:19`; ignores `Settings.DATABASE_URL`)* | `245,760` B, **17 ORM tables + 1 orphan** (`sample_products`: 3 rows) | `ok` | **`PRAGMA foreign_keys=ON` NOT enabled**; no Alembic migrations; no backup/retention; plaintext DB creds in `data_sources` |
| **Sample SQLite** | `data/chinook.sqlite` | `1,007,616` B, 11 tables (8,715 `PlaylistTrack`, 3,503 `Track`, etc.) | `ok` | Sample dataset |
| **Local Qdrant** | `qdrant_data/collection/sih_documents/storage.sqlite` (`meta.json`: `dim=384`, `Cosine`, sparse `"sparse"`) | `2,105,344` B, **`0` points**, `0` payload indexes | `ok` | Empty while `uploads/` holds 17 orphaned files; silent fallback split-brain risk |
| **File Storage — Uploads** | `uploads/` | `17` files (**only 5 unique SHA-256** — 12 duplicates!) | Present | Orphaned personal resumes & academic reports (PII on disk) |
| **File Storage — Workspace** | `workspace/agent_files/` (7 files) & `workspace/notebooks/` (1 JSON + 1 snapshot) | ~1.2 MB | Present | **Shared across all users** (cross-user R/W via `file_agent`); delete orphans `.versions_{id}/` |
| **Secure Storage** | `secure_storage/dataset/` (2 files: Reliance Retail `.xlsx`/`.json`) | 17.5 KB | Present | **NOT in `.gitignore`**; Dockerfile bakes into image; `Amazon*.csv` deleted in working tree |
| **External (optional)** | MySQL, MongoDB, Databricks | N/A | `NOT TESTED` | Plaintext creds in `data_sources.connection_config`; no TLS/RO defaults |

---

## 2. Live Row Counts in `data/eurekax.db`

`audit_logs`: 102 | `catalog_entries`: 4 | `conversations`: 0 | `data_sources`: 9 | `messages`: 0 | `okf_edges`: 0 | `okf_nodes`: 0 | `okf_packages`: 0 | `permissions`: 5 | `pipeline_runs`: 16 | `pipelines`: 1 | `query_history`: 111 | `revoked_tokens`: 0 | `sample_products` *(orphan)*: 3 | `saved_queries`: 0 | `scheduled_jobs`: 0 | `security_alerts`: 4 | `users`: 6.

**Existing Indexes (11):** `ix_audit_logs_action`, `ix_audit_logs_timestamp`, `ix_conversations_user_id`, `ix_messages_conversation_id`, `ix_okf_edges_package_id`, `ix_okf_nodes_node_type`, `ix_okf_nodes_package_id`, `ix_okf_packages_name`, `ix_revoked_tokens_expires_at`, `ix_users_email`, `ix_users_username`.

---

## 3. Entity-Relationship Diagram (17 ORM Tables)

```mermaid
erDiagram
    users ||--o{ permissions : "FK user_id CASCADE"
    users ||--o{ audit_logs : "FK user_id SET NULL (BUG: ORM delete-orphan!)"
    conversations ||--o{ messages : "FK conversation_id CASCADE"
    okf_packages ||--o{ okf_nodes : "FK package_id CASCADE"
    okf_packages ||--o{ okf_edges : "FK package_id CASCADE"
    okf_nodes ||--o{ okf_edges : "FK source_node_id CASCADE"
    okf_nodes ||--o{ okf_edges : "FK target_node_id CASCADE"
    data_sources ||..o{ catalog_entries : "NO FK (data_source_id)"
    pipelines ||..o{ pipeline_runs : "NO FK (pipeline_id)"

    users {
        string id PK
        string email UK
        string username UK
        string hashed_password
        enum role
        bool is_active
    }
    revoked_tokens {
        string token_hash PK
        datetime expires_at
    }
    security_alerts {
        int id PK
        string user_id "NO FK"
        string alert_type
        string severity
        bool resolved
    }
    query_history {
        int id PK
        string user_id "NO FK"
        string source_name
        text query_text "LEAKS plaintext MySQL pw!"
    }
    saved_queries {
        int id PK
        string user_id "NO FK"
        text query_text
    }
    scheduled_jobs {
        string id PK
        string job_type
        string target_id
        string cron_expression
        string created_by "NO FK"
    }
```

---

## 4. Critical Data, Isolation & Integrity Findings

1. **Unenforced Foreign Keys:** `app/db/database.py` never runs `PRAGMA foreign_keys=ON`. Plus `catalog_entries.data_source_id`, `pipeline_runs.pipeline_id`, `security_alerts.user_id`, `query_history.user_id`, `saved_queries.user_id`, `scheduled_jobs.created_by`, `conversations.user_id`, `okf_packages.created_by` have NO `ForeignKey` declarations.
2. **Compliance Audit Destruction (`app/db/models.py:59`):** `User.audit_logs` has `cascade="all, delete-orphan"`, contradicting `ondelete="SET NULL"` — hard-deleting a user wipes their audit records.
3. **Plaintext Secrets in DB:** `data_sources.connection_config` stores raw JSON credentials (comment `# encrypted in prod`), and `query_history.query_text` stores plaintext `EUREKAX_MYSQL_USER_PASSWORD` from `governance_router.py:236`.
4. **No Tenant Column in SQLite:** Qdrant has `tenant_id` (always defaulted to `"default"`), whereas SQLite tables have zero `tenant_id` columns (single-tenant only).
5. **Orphaned Data Risks:** Deleting a `DataSource` orphans `CatalogEntry`/`Permission`; deleting a `Pipeline` orphans `PipelineRun`; deleting a notebook leaves `.versions_{id}/` on disk; `revoked_tokens`, `audit_logs`, `query_history`, `pipeline_runs`, `security_alerts` have zero retention/pruning.
6. **Unsafe Dynamic Queries:** `sql_service.execute()` commits local SQLite writes, ignores `internal_tables` (exposing `users`, `data_sources`, `query_history`), loads CSV/XLSX twice into `:memory:` SQLite without blocking `ATTACH DATABASE`, and leaks engines in `get_schema()`.
7. **Baseline SHA-256 (verified intact):**
   - `qdrant_data\meta.json`: `7806959A08DEDCC3EB5115D9128603AE4C6BEAEA60AD456A112410DB5EE9511D`
   - `qdrant_data\collection\sih_documents\storage.sqlite`: `705C76B7AC0B59722F01AEE99F8F799496424A18CDF74EA1436972F24506CB64`
   - `data\eurekax.db`: `3136D0446AE484A33B93215595A0D69FFB1ED7CD3283B302D4540B14E7F04E74`
