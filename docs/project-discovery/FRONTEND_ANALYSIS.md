# EurekaX — Frontend Deep Analysis (`frontend/`)

**Audit Date:** 2026-12-21  
**Stack:** Next.js `16.3.4` (App Router, `output: "standalone"`), React `19.2.8`, TypeScript `^5` (`strict: true`), Zustand `5.0.15`, `react-markdown` `10.1.0`, `remark-gfm` `4.0.1`, `lucide-react` `1.39.0`, ESLint `^9`.  
**Build Verification (from `task-357`):** `tsc 0` | ESLint `0` errors / **`57` warnings** | `next build` **`19` routes** (`18` `page.tsx` + `/_not-found`; NOT `20`!).  
**Offline Fonts:** Active `frontend/` has **zero** external font CDNs (`globals.css` uses local fallback stacks). Only external URL in `src/` is the GitHub link in `app/page.tsx:19`.

---

## 1. Config & Build Files

- **`next.config.ts`:** `BACKEND_URL` (default `http://localhost:8000`), `output: "standalone"`, `rewrites()` `/api/:path*` & unused `/ws/:path*`, `experimental.proxyTimeout = 600_000`.
- **`Dockerfile` (`BROKEN`):** `L31 COPY --from=builder /app/public ./public` — **`frontend/public/` does NOT exist (`False`)**, so `docker build` fails!
- **`eslint.config.mjs`:** Downgrades `no-explicit-any`, `no-unused-vars`, and 5 `react-hooks/*` rules to `"warn"`.
- **`README.md`:** Unmodified create-next-app boilerplate.

---

## 2. Systemic Cross-Page Defects

1. **12 pages fetch API data BEFORE `<AuthGuard>` finishes verifying auth/role:** `admin`, `admin-home`, `audit`, `dashboard`, `databases`, `employee-home`, `governance`, `jobs`, `okf`, `pipelines`, `security`, `sql-editor`. Only `chat`, `history`, `monitoring`, `workspace` properly put fetches inside an inner `*Content` child of `<AuthGuard>`.
2. **12 undefined CSS variables** (`70+` refs in `globals.css`/TSX): `--text-muted` (34), `--text-primary` (12), `--bg-secondary` (10), `--bg-card` (7), `--font-mono` (5), `--text-secondary` (4), `--bg-2` (3), `--accent` (3), `--accent-blue` (2), `--bg-3` (1), `--font-inter` (1), `--node-color-rgb` (1). Also undefined `.btn`, `.btn-primary` (`/history`), `.modal-overlay` (`useKeyboardShortcuts`), wrong `.ambient-orb` override (`AmbientBackground` uses `.orb`).
3. **Missing `encodeURIComponent`** on dynamic path/query IDs across `api.ts`, `auth.ts`, `admin`, `databases`, `sql-editor`, `workspace`, `pipelines`, `history`, `okf`.
4. **Refresh-token race:** `authFetch` 401 retry & `fetchDirectWithAuth` do NOT share `_refreshPromise`; `authStore.ts:81` clears session even on transient network errors.
5. **Tokens in `localStorage` (`lib/auth.ts:44-74`):** XSS-exfiltratable (no `HttpOnly` cookie flow).
6. **Direct `:8000` `STREAM_BASE` calls:** SSE/uploads/`generate-sql` bypass Next.js `/api` proxy, breaking behind HTTPS reverse proxies without `NEXT_PUBLIC_STREAM_BASE`.
7. **Accessibility & responsiveness:** Non-keyboard clickable `<div>`/`<tr>`/SVG elements, missing `aria-label`s, missing `htmlFor`, hardcoded grid widths (`repeat(3,1fr)`, `1fr 1fr`, `280px`), no mobile sidebar close/backdrop, duplicate `#theme-toggle-btn` DOM ID on `/chat`.
8. **Remaining 57 ESLint warnings (`task-400`):** `17` `no-explicit-any`, `15` `set-state-in-effect`, `11` `no-unused-vars`, `8` `immutability`, `2` `no-location-assign-relative-destination`, `2` `exhaustive-deps`, `1` `purity`, `1` `no-img-element`.

---

## 3. Page-by-Page Inventory (All 18 `page.tsx` Routes)

| Route | Lines | Auth Gate | Key APIs Called | Status | Key Defects / Fake / Broken Controls |
|---|---:|---|---|---|---|
| `/` (`page.tsx`) | 286 | Public | None | `PARTIAL` | GitHub link lacks `noopener noreferrer`; `/login?role=...` ignored by `/login`; light-mode contrast broken; `v4.0` hardcoded |
| `/login` | 241 | Public | `/api/auth/{login,register}` | `PARTIAL` | Ignores `?role=`; eye toggle `tabIndex=-1` & no `aria-label`; no confirm-password/ThemeToggle |
| `/admin-home` | 336 | `requireAdmin` (late) | `users`, `audit?limit=5`, `db/status`, `health` | `PARTIAL` | `"Open Query Editor"` links to `/databases` not `/sql-editor`; silent catches; raw `fetch('/api/health')` |
| `/employee-home` | 257 | `AuthGuard` (late) | `governance/catalog`, `db/status` | `PARTIAL` | Silent catches; omits Agent, `/history`, `/okf`, `/pipelines`, `/jobs` tiles |
| `/dashboard` | 176 | `AuthGuard` (late) | `health`, `models`, `rag/stats`, `agent/status` | `PARTIAL` | Silent catches (shows `—`); no loading/retry |
| `/chat` | 163 | `AuthGuard` (proper) | `conversations/:id`, SSE streams | `PARTIAL` | **Never saves new messages to `/api/conversations`**; `TypingIndicator` dead; no Stop button; `WelcomeScreen` stale-closure bug |
| `/admin` | 371 | `requireAdmin` (late) | `auth/users*`, `governance/{catalog,permissions*}` | `PARTIAL` | Self-lockout allowed; native `confirm()`; silent `loadUserPermissions` |
| `/audit` | 115 | `requireAdmin` (late) | `governance/audit?limit=100` | `PARTIAL` | No pagination; CSV omits `details` (uses safe `csv.ts`!) |
| `/databases` | 828 | `AuthGuard` (late) | `sources`, `mongodb/*`, `query/{schema,sql,generate-sql}`, `db/sql/history` | `PARTIAL` | Hardcoded green `"Connected"` SQL badge; missing `res.ok` checks; dup `generateSql` (divergent schema!); unused `Trash2`; no Mongo disconnect |
| `/governance` | 213 | `AuthGuard` (late) | `governance/{sources,catalog}` | `PARTIAL` | Search only checks name/desc (claims cols/tags); no edit/delete; no `r.ok` checks |
| `/history` | 359 | `AuthGuard` (proper) | `conversations*` | `PARTIAL` | **`New Chat` creates server conv then discards ID**; mode strip counts only current page; no delete confirm; undefined `.btn`/`.btn-primary` |
| `/jobs` | 121 | `AuthGuard` (late) | `jobs` | `PARTIAL` | Clicking pipeline omits `?id=`; no run/cancel controls; console-only errors |
| `/monitoring` | 203 | `requireAdmin` (proper) | `health` (10s poll) | `PARTIAL` | **System Resources hardcodes `status:'healthy'`**; silent catch leaves blank screen |
| `/okf` | 898 | `AuthGuard` (late) | `okf/*` (13 calls) | **`BROKEN`** | **`source_url` `javascript:` XSS (`L726`)**; **wheel zoom dead**; drag triggers click; panel collision; wrong incoming arrow; **12 empty catches**; `suggested_edges` no Add button; 8 unused imports |
| `/pipelines` | 335 | `AuthGuard` (late) | `pipelines*`, `schedules*`, `sources` | `PARTIAL` | Missing error handling & delete confirm; mutates `steps[idx]` in place; schedules unfiltered; ignores `?id=` |
| `/security` | 140 | `requireAdmin` (late) | `security/{alerts,resolve,policies}` | `PARTIAL` | Read-only (no policy CRUD despite docs); missing `injection_patterns` & Mongo list; unguarded `resolveAlert` |
| `/sql-editor` | 463 | `AuthGuard` (late) | `sources`, `query/*`, `pipelines` | `PARTIAL` | Plain `<textarea>` (no syntax highlighting); **6× `alert()`**; no delete/edit saved queries; dup `generateSql` |
| `/workspace` | 333 | `AuthGuard` (proper) | `workspace/notebooks*` | **`BROKEN`** | **`addCell` calls `openNotebook()` without saving → discards unsaved edits!** Unawaited save on Back; no dirty badge / Run All / Ctrl+Enter |

---

## 4. Components (`19`), Hooks (`5`), Libs (`6`), Stores (`3`)

- **Components highlights:**
  - `MarkdownRenderer.tsx` (`COMPLETE`, **XSS-safe**: no `rehype-raw`).
  - `WelcomeScreen.tsx` (**`BROKEN`**: stale-closure `setMode` + `setTimeout` sends under old mode).
  - `ChatInput.tsx` (`PARTIAL`: hardcodes `data:image/jpeg`, dead mic when unsupported, no Stop button, lets image attach in RAG mode).
  - `MessageBubble.tsx` (`PARTIAL`: never calls `speechSynthesis.cancel()` on unmount; `<think>` regex matches inside code blocks).
  - `Sidebar.tsx` vs `ChatHeader.tsx` (`DUPLICATED`: duplicate `getModels()`, model picker, `<ThemeToggle>` `#theme-toggle-btn`; **`ChatHeader` divides backend GB `size` by `1024**3`!**).
  - `DocumentUpload.tsx` (`PARTIAL`: fake `60%`/`100%` bar; ignores `MAX_FILE_SIZE_MB`).
  - `TypingIndicator.tsx` (`UNUSED CANDIDATE`: unreachable during streaming).
- **Hooks:** `useChat.ts` (`stopStreaming` unused, mutates `agentSteps.push()` in place), `useKeyboardShortcuts.ts` (`Ctrl+K` does NOT open a palette; only focuses `.governance-search input` on 2 pages; `Ctrl+Shift+N` conflicts with Incognito), `useToast.ts` (single `_externalPush` overwritten if >1 consumer), `useDocuments.ts` (silent delete errors, uncleared timers), `useHealth.ts` (`COMPLETE`).
- **Libs:** `csv.ts` (`COMPLETE`, CWE-1236 protected), `api.ts` (3 unused exports: `chatGenerate`, `ragQuery`, `runAgent`), `auth.ts` (`getMe`, `changePassword` unused; refresh race; `localStorage`), `constants.ts` (`MAX_FILE_SIZE_MB` unused), `resilientFetch.ts` (`makeResilientAuthFetch` unused; `600_000` ms timeout, NOT `15s`!), `types.ts` (3 unused `SSE*Chunk` types; `HealthResponse` omits `services`).
- **Stores:** `appStore.ts` (`clearAgentFiles`, `setSidebarOpen` unused; ephemeral messages), `authStore.ts` (dup `decodeJWTPayload`, clears session on network error), `themeStore.ts` (`localStorage` init SSR risk).
- **78 distinct REST frontend calls** (plus 0 WebSocket calls). Mismatches vs backend: `/api/db/sql/history` (`databases`) vs `/api/query/history` (`sql-editor`); `/api/query/generate-sql` divergent `schema_context` shape; backend routes with **0 UI callers**: `/api/rag/compare`, `/api/rag/documents/{id}/download`, `/api/rag/documents/{id}/acl`, `/api/rag/admin/backfill-acl`, `/api/agent/tools`, `/api/db/mongodb/aggregate`, `/api/query/mongodb`, `/api/security/scan/*`, `/api/auth/me`, `/api/auth/change-password`, `WS /ws/chat/{id}`.
