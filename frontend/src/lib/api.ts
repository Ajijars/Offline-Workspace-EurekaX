/**
 * API Client — typed authenticated fetch wrappers for FastAPI endpoints.
 *
 * JSON calls use `authFetch` (proxied through Next.js `/api` rewrites).
 * SSE streaming and large file uploads go directly to `STREAM_BASE` with
 * explicit Bearer token + 401 refresh handling to avoid proxy buffering/timeouts.
 */

import { API_BASE, STREAM_BASE } from './constants';
import { authFetch, ensureFreshToken, getStoredToken, tryRefreshWithStatus } from './auth';
import type {
  ChatRequest,
  ChatResponse,
  HealthResponse,
  ModelsResponse,
  DocumentUploadResponse,
  RAGQueryRequest,
  RAGQueryResponse,
  DocumentListResponse,
  RAGStatsResponse,
  AgentRequest,
  AgentResponse,
  AgentStatusResponse,
  AgentFileInfo,
} from './types';

// ── Helpers ──

async function json<T>(url: string, init?: RequestInit, useAuth = true): Promise<T> {
  const res = useAuth ? await authFetch(url, init) : await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `API error ${res.status}`);
  }
  return res.json();
}

async function fetchDirectWithAuth(url: string, init: RequestInit): Promise<Response> {
  await ensureFreshToken();
  const headers = new Headers(init.headers);
  const token = getStoredToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  let res = await fetch(url, { ...init, headers });
  if (res.status === 401) {
    const result = await tryRefreshWithStatus();
    if (result === 'ok') {
      const retryHeaders = new Headers(init.headers);
      const newToken = getStoredToken();
      if (newToken) {
        retryHeaders.set('Authorization', `Bearer ${newToken}`);
      }
      res = await fetch(url, { ...init, headers: retryHeaders });
    }
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `API error ${res.status}`);
  }
  return res;
}

// ── Chat (Step 1) ──

export async function chatGenerate(req: ChatRequest): Promise<ChatResponse> {
  return json<ChatResponse>(`${API_BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
}

/**
 * Initiate a streaming chat request and yield parsed SSE chunks.
 */
export async function* streamChat(
  req: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<Record<string, unknown>> {
  const res = await fetchDirectWithAuth(`${STREAM_BASE}/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
    signal,
  });
  yield* parseSSEStream(res);
}

// ── Health (public endpoint for login & health checks) ──

export async function getHealth(): Promise<HealthResponse> {
  return json<HealthResponse>(`${API_BASE}/health`, undefined, false);
}

// ── Models ──

export async function getModels(): Promise<ModelsResponse> {
  return json<ModelsResponse>(`${API_BASE}/models`);
}

// ── RAG (Step 2) ──

export async function uploadDocument(file: File): Promise<DocumentUploadResponse> {
  const formData = new FormData();
  formData.append('file', file);
  const uploadUrl = typeof window !== 'undefined' ? `${STREAM_BASE}/rag/upload` : `${API_BASE}/rag/upload`;
  const res = await fetchDirectWithAuth(uploadUrl, {
    method: 'POST',
    body: formData,
  });
  return res.json();
}

export async function ragQuery(req: RAGQueryRequest): Promise<RAGQueryResponse> {
  return json<RAGQueryResponse>(`${API_BASE}/rag/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
}

export async function* streamRAGQuery(
  req: RAGQueryRequest,
  signal?: AbortSignal,
): AsyncGenerator<Record<string, unknown>> {
  const res = await fetchDirectWithAuth(`${STREAM_BASE}/rag/query/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
    signal,
  });
  yield* parseSSEStream(res);
}

export async function listDocuments(): Promise<DocumentListResponse> {
  return json<DocumentListResponse>(`${API_BASE}/rag/documents`);
}

export async function deleteDocument(docId: string): Promise<void> {
  const res = await authFetch(`${API_BASE}/rag/documents/${encodeURIComponent(docId)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw new Error(`Failed to delete document: ${res.status}`);
  }
}

export async function getRAGStats(): Promise<RAGStatsResponse> {
  return json<RAGStatsResponse>(`${API_BASE}/rag/stats`);
}

// ── Agent (Step 3) ──

export async function uploadAgentFile(file: File): Promise<AgentFileInfo> {
  const formData = new FormData();
  formData.append('file', file);
  const uploadUrl = typeof window !== 'undefined' ? `${STREAM_BASE}/agent/upload` : `${API_BASE}/agent/upload`;
  const res = await fetchDirectWithAuth(uploadUrl, {
    method: 'POST',
    body: formData,
  });
  const data = await res.json();
  return {
    filename: data.filename,
    path: data.path,
    size_bytes: data.size_bytes,
  };
}

export async function runAgent(req: AgentRequest): Promise<AgentResponse> {
  return json<AgentResponse>(`${API_BASE}/agent/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
}

export async function* streamAgent(
  req: AgentRequest,
  signal?: AbortSignal,
): AsyncGenerator<Record<string, unknown>> {
  const res = await fetchDirectWithAuth(`${STREAM_BASE}/agent/run/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
    signal,
  });
  yield* parseSSEStream(res);
}

export async function getAgentStatus(): Promise<AgentStatusResponse> {
  return json<AgentStatusResponse>(`${API_BASE}/agent/status`);
}

// ── SSE Stream Parser ──

async function* parseSSEStream(
  response: Response,
): AsyncGenerator<Record<string, unknown>> {
  if (!response.body) return;

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const dataStr = line.slice(6).trim();
          if (!dataStr) continue;
          try {
            yield JSON.parse(dataStr);
          } catch {
            // Skip unparseable lines
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}
