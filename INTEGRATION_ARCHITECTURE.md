# Decoupled Integration Architecture — EurekaX ↔ AEGIS

**Status:** Design blueprint only (NOT yet wired during remediation).  
**Hard Boundary Rule:** EurekaX (`C:\EurekaX_Offline_Workspace\EurekaX`) and AEGIS (`C:\AEGIS`) remain **completely independent** products — zero shared Python imports, zero shared virtual environments, zero shared databases, and independent deployment lifecycles.

## Transport & Authentication Boundary

- **Protocol:** Loopback HTTP (`http://127.0.0.1:9000` locally; HTTPS required for networked hosts) via the zero-dependency stdlib PEP client (`sdk/aegis_client/client.py`, or a thin vendored HTTP adapter in EurekaX).
- **Auth:** `X-AEGIS-Key: <AEGIS_API_KEY>` (or `Authorization: Bearer <AEGIS_API_KEY>`). Never forward across redirects (`_NoRedirectHandler`).
- **Capability Tokens:** Issued & attenuated by AEGIS (`aeg1.*`), scoped to `agent_id`, `role`, `session_id`, `allowed_tools`, `allowed_namespaces`, and `exp`.
- **Fail-Closed Rule:** If AEGIS is unreachable or times out, tool execution, memory writes, and memory reads return **`BLOCK`** (never silently proceed).

## Enforcement Points (PEP inside EurekaX → PDP inside AEGIS)

| # | EurekaX Boundary | AEGIS Endpoint / SDK Method | What Flows | Expected Verdict Handling |
|---|---|---|---|---|
| 1 | Incoming chat / agent prompt | `POST /v1/inspect/input` (`inspect_input`) | `text`, `session_id`, server-derived `user_id`/`user_role`, optional attested token | Attach `envelope.envelope_id` to turn lineage; `BLOCK` → HTTP `400`; `REVIEW` → human confirmation |
| 2 | Document upload & RAG ingest | `POST /v1/inspect/document` + `POST /v1/rag/scan-ingestion` | Raw bytes (base64) before extraction; chunk texts before embedding | Quarantine/reject before `embedding_service` or Qdrant upsert |
| 3 | Pre-prompt RAG retrieval | `POST /v1/inspect/context` (`inspect_context`) | ACL-filtered chunks + `parent_envelopes` | Drop `quarantined_chunks`; inject `spotlighted_context` + propagate returned `envelope_id`s |
| 4 | Multi-agent handoff | `POST /v1/identity/delegate` + `POST /v1/inspect/input(origin="agent_msg")` | Parent token + attenuated tool/namespace scope + handoff message + `parent_envelopes` | Reject privilege expansion (`403`); propagate taint (`QUARANTINED` stays `QUARANTINED`) |
| 5 | Tool execution (`execute_python`, `file_agent`, SQL/catalog) | `POST /v1/authorize/tool` (`authorize_tool`) | `tool_name`, `arguments`, `agent_id`, `user_id`, `user_role`, `capability_token`, `parent_envelopes` | Execute **only** on `ALLOW`; persist `REVIEW` HITL ticket; deny on `BLOCK` |
| 6 | Memory write & retrieval | `POST /v1/memory/validate`, `POST /v1/memory/retrieve/validate` | Content, authoritative `owner_user_id`/`entry_namespace` from backend DB, `agent_id` | Store `sanitized_text` only when allowed; `BLOCK` cross-user/namespace or untrusted directives |
| 7 | LLM output (REST & stream) | `POST /v1/inspect/output` (`inspect_output`) | Response text + server `user_role` | Return `sanitized_text`; pair with local `StreamingPIIRedactor` for low-latency SSE/WS |

## Security Rules

- Backend identity (`user_id`, `user_role`, `tenant_id`, `owner_user_id`) comes strictly from EurekaX JWT + DB, never from LLM output or client JSON bodies.
- EurekaX retains its own defense-in-depth guards (Qdrant ACL, SQLite authorizer, `execute_python` Docker fail-closed, per-user workspace root) even when AEGIS is enabled.
