/**
 * useChat — manages conversation logic, message sending, and SSE streaming.
 *
 * Automatically routes to the correct API endpoint based on the current mode
 * (Chat → /api/chat/stream, RAG → /api/rag/query/stream, Agent → /api/agent/run/stream).
 */

'use client';

import { useCallback, useRef } from 'react';
import { useAppStore } from '@/stores/appStore';
import { useAuthStore } from '@/stores/authStore';
import { authFetch } from '@/lib/auth';
import { pushToast } from '@/hooks/useToast';
import { streamChat, streamRAGQuery, streamAgent } from '@/lib/api';
import { API_BASE, DEFAULT_RAG_TOP_K } from '@/lib/constants';
import type { AppMode, ChatMessage, AgentStep, SourceChunk } from '@/lib/types';

function generateId(): string {
  return `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

async function ensureConversation(title: string, targetMode: AppMode, model: string): Promise<string | null> {
  if (!useAuthStore.getState().isAuthenticated) return null;
  const existing = useAppStore.getState().conversationId;
  if (existing) return existing;

  try {
    const res = await authFetch(`${API_BASE}/conversations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: title.slice(0, 80) || 'New Conversation',
        mode: targetMode,
        model,
      }),
    });
    if (!res.ok) {
      pushToast({ type: 'warning', title: 'History not saved', message: 'Could not create conversation record' });
      return null;
    }
    const created = await res.json();
    const convId = typeof created?.id === 'string' ? created.id : null;
    if (convId) {
      useAppStore.getState().setConversationId(convId);
      if (typeof window !== 'undefined' && window.location.pathname === '/chat') {
        const params = new URLSearchParams(window.location.search);
        params.set('conv', convId);
        window.history.replaceState(null, '', `/chat?${params.toString()}`);
      }
    }
    return convId;
  } catch {
    pushToast({ type: 'warning', title: 'History not saved', message: 'Backend unreachable for persistence' });
    return null;
  }
}

async function persistMessage(
  convId: string,
  payload: {
    role: 'user' | 'assistant';
    content: string;
    mode: AppMode;
    model?: string;
    metadata?: Record<string, unknown>;
  },
): Promise<void> {
  if (!payload.content.trim()) return;
  try {
    const res = await authFetch(`${API_BASE}/conversations/${encodeURIComponent(convId)}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      pushToast({ type: 'warning', title: 'History sync warning', message: 'Message kept locally only' });
    }
  } catch {
    pushToast({ type: 'warning', title: 'History sync warning', message: 'Message kept locally only' });
  }
}

export function useChat() {
  const {
    mode,
    messages,
    addMessage,
    updateMessage,
    clearMessages,
    isStreaming,
    setIsStreaming,
    currentModel,
    temperature,
    agentFiles,
  } = useAppStore();

  const abortRef = useRef<AbortController | null>(null);

  // ── Chat mode streaming ──
  const handleChatStream = useCallback(
    async (text: string, msgId: string, signal: AbortSignal, images?: string[]) => {
      // Build conversation history from previous messages (excluding current)
      const history = useAppStore
        .getState()
        .messages.filter((m) => m.mode === 'chat' && m.id !== msgId)
        .map((m) => ({ role: m.role, content: m.content }));

      // Remove the last user message (it's the prompt, not history)
      history.pop();

      let fullContent = '';
      for await (const chunk of streamChat(
        {
          message: text,
          conversation_history: history,
          model: currentModel,
          temperature,
          images,
        },
        signal,
      )) {
        if (chunk.error) {
          updateMessage(msgId, { content: `⚠️ ${chunk.error}` });
          return;
        }
        if (chunk.content) {
          fullContent += chunk.content as string;
          updateMessage(msgId, { content: fullContent });
        }
        if (chunk.done && chunk.tokens_per_second) {
          updateMessage(msgId, {
            stats: {
              tokens_per_second: chunk.tokens_per_second as number,
              model: chunk.model as string,
            },
          });
        }
      }
    },
    [currentModel, temperature, updateMessage],
  );

  // ── RAG mode streaming ──
  const handleRAGStream = useCallback(
    async (text: string, msgId: string, signal: AbortSignal) => {
      // Build conversation history from previous messages (excluding current)
      const history = useAppStore
        .getState()
        .messages.filter((m) => m.mode === 'rag' && m.id !== msgId)
        .map((m) => ({ role: m.role, content: m.content }));
      history.pop();

      let fullContent = '';
      let sources: SourceChunk[] = [];

      for await (const chunk of streamRAGQuery(
        {
          question: text,
          top_k: DEFAULT_RAG_TOP_K,
          model: currentModel,
          temperature,
          conversation_history: history,
        },
        signal,
      )) {
        if (chunk.type === 'sources') {
          sources = (chunk.sources as SourceChunk[]) || [];
          updateMessage(msgId, { sources });
        }
        if (chunk.error) {
          updateMessage(msgId, { content: `⚠️ ${chunk.error}` });
          return;
        }
        if (chunk.content) {
          fullContent += chunk.content as string;
          updateMessage(msgId, { content: fullContent });
        }
        if (chunk.done && chunk.tokens_per_second) {
          updateMessage(msgId, {
            stats: {
              tokens_per_second: chunk.tokens_per_second as number,
              model: chunk.model as string,
            },
          });
        }
      }
    },
    [currentModel, temperature, updateMessage],
  );

  // ── Agent mode streaming ──
  const handleAgentStream = useCallback(
    async (text: string, msgId: string, signal: AbortSignal, images?: string[]) => {
      // Build conversation history from previous messages (excluding current)
      const history = useAppStore
        .getState()
        .messages.filter((m) => m.mode === 'agent' && m.id !== msgId)
        .map((m) => ({ role: m.role, content: m.content }));
      history.pop();

      const filePaths = agentFiles.map((f) => f.path);
      const threadId = `thread-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      let steps: AgentStep[] = [];
      updateMessage(msgId, { threadId });

      for await (const chunk of streamAgent(
        { query: text, file_paths: filePaths, conversation_history: history, images, thread_id: threadId },
        signal,
      )) {
        if (chunk.type === 'step') {
          steps = [...steps, chunk.step as AgentStep];
          updateMessage(msgId, { agentSteps: steps });
        } else if (chunk.type === 'paused') {
          updateMessage(msgId, {
            content: `⚠️ Paused: Human-in-the-loop approval required before executing: ${chunk.pending_node}.`,
            isPaused: true,
            pendingNode: chunk.pending_node as string,
            isStreaming: false,
          });
          setIsStreaming(false);
          return;
        } else if (chunk.type === 'answer') {
          updateMessage(msgId, {
            content: (chunk.answer as string) || '',
            intent: chunk.intent as string,
            activeAgent: chunk.active_agent as string,
          });
        } else if (chunk.type === 'error') {
          updateMessage(msgId, {
            content: `⚠️ ${chunk.error}`,
          });
        }
      }
    },
    [agentFiles, updateMessage, setIsStreaming],
  );

  const sendMessage = useCallback(
    async (text: string, images?: string[], modeOverride?: AppMode) => {
      const targetMode: AppMode = modeOverride ?? mode;
      if (modeOverride && modeOverride !== mode) {
        useAppStore.getState().setMode(modeOverride);
      }
      const hasImages = Boolean(images && images.length > 0 && targetMode !== 'rag');
      if ((!text.trim() && !hasImages) || isStreaming) return;
      const effectiveText = text.trim() ? text : 'Analyze the attached image(s).';

      // ── Add user message ──
      const userMsg: ChatMessage = {
        id: generateId(),
        role: 'user',
        content: effectiveText,
        mode: targetMode,
        timestamp: new Date(),
      };
      addMessage(userMsg);

      // ── Create placeholder assistant message ──
      const assistantId = generateId();
      const assistantMsg: ChatMessage = {
        id: assistantId,
        role: 'assistant',
        content: '',
        mode: targetMode,
        timestamp: new Date(),
        isStreaming: true,
      };
      addMessage(assistantMsg);

      setIsStreaming(true);
      abortRef.current = new AbortController();
      const signal = abortRef.current.signal;

      // Ensure conversation exists & persist user message asynchronously (non-blocking for UX)
      const convPromise = ensureConversation(effectiveText, targetMode, currentModel).then(async (convId) => {
        if (convId) {
          await persistMessage(convId, {
            role: 'user',
            content: effectiveText,
            mode: targetMode,
            model: currentModel,
          });
        }
        return convId;
      });

      try {
        if (targetMode === 'chat') {
          await handleChatStream(effectiveText, assistantId, signal, images);
        } else if (targetMode === 'rag') {
          await handleRAGStream(effectiveText, assistantId, signal);
        } else if (targetMode === 'agent') {
          await handleAgentStream(effectiveText, assistantId, signal, images);
        }
      } catch (err) {
        if ((err as Error).name !== 'AbortError') {
          const errorMsg = err instanceof Error ? err.message : 'Unknown error';
          updateMessage(assistantId, {
            content: `⚠️ Error: ${errorMsg}`,
            isStreaming: false,
          });
        } else {
          const current = useAppStore.getState().messages.find((m) => m.id === assistantId);
          if (!current?.content) {
            updateMessage(assistantId, { content: '[Generation stopped]' });
          }
        }
      } finally {
        setIsStreaming(false);
        updateMessage(assistantId, { isStreaming: false });
        abortRef.current = null;

        // Persist completed assistant response (non-blocking)
        const finalMsg = useAppStore.getState().messages.find((m) => m.id === assistantId);
        if (finalMsg && finalMsg.content.trim() && !finalMsg.isPaused) {
          const convId = await convPromise;
          if (convId) {
            const metadata: Record<string, unknown> = {};
            if (finalMsg.sources?.length) metadata.sources = finalMsg.sources;
            if (finalMsg.agentSteps?.length) metadata.agent_steps = finalMsg.agentSteps;
            await persistMessage(convId, {
              role: 'assistant',
              content: finalMsg.content,
              mode: targetMode,
              model: finalMsg.stats?.model || currentModel,
              metadata: Object.keys(metadata).length > 0 ? metadata : undefined,
            });
          }
        }
      }
    },
    [
      mode,
      isStreaming,
      currentModel,
      addMessage,
      updateMessage,
      setIsStreaming,
      handleChatStream,
      handleRAGStream,
      handleAgentStream,
    ],
  );

  const stopStreaming = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const resumeAgentMessage = useCallback(
    async (msgId: string) => {
      if (mode !== 'agent') return;
      setIsStreaming(true);
      updateMessage(msgId, {
        content: '',
        isPaused: false,
        pendingNode: undefined,
        isStreaming: true,
      });

      abortRef.current = new AbortController();
      const signal = abortRef.current.signal;

      const existingMsg = useAppStore.getState().messages.find((m) => m.id === msgId);
      let steps: AgentStep[] = [...(existingMsg?.agentSteps || [])];
      const threadId = existingMsg?.threadId || 'default_thread';

      try {
        for await (const chunk of streamAgent(
          { query: '', file_paths: [], resume: true, thread_id: threadId },
          signal,
        )) {
          if (chunk.type === 'step') {
            steps = [...steps, chunk.step as AgentStep];
            updateMessage(msgId, { agentSteps: steps });
          } else if (chunk.type === 'paused') {
            updateMessage(msgId, {
              content: `⚠️ Paused: Human-in-the-loop approval required before executing: ${chunk.pending_node}.`,
              isPaused: true,
              pendingNode: chunk.pending_node as string,
              isStreaming: false,
            });
            setIsStreaming(false);
            return;
          } else if (chunk.type === 'answer') {
            updateMessage(msgId, {
              content: (chunk.answer as string) || '',
              intent: chunk.intent as string,
              activeAgent: chunk.active_agent as string,
            });
          } else if (chunk.type === 'error') {
            updateMessage(msgId, { content: `⚠️ ${chunk.error}` });
          }
        }
      } catch (error: unknown) {
        const err = error as Error;
        if (err?.name === 'AbortError') {
          updateMessage(msgId, { content: '[Generation cancelled]' });
        } else {
          updateMessage(msgId, { content: `Error: ${err?.message || 'Unknown error'}` });
        }
      } finally {
        setIsStreaming(false);
        updateMessage(msgId, { isStreaming: false });
        abortRef.current = null;

        const finalMsg = useAppStore.getState().messages.find((m) => m.id === msgId);
        const convId = useAppStore.getState().conversationId;
        if (convId && finalMsg?.content.trim() && !finalMsg.isPaused) {
          await persistMessage(convId, {
            role: 'assistant',
            content: finalMsg.content,
            mode: 'agent',
            model: currentModel,
            metadata: finalMsg.agentSteps?.length ? { agent_steps: finalMsg.agentSteps } : undefined,
          });
        }
      }
    },
    [mode, currentModel, updateMessage, setIsStreaming],
  );

  return {
    messages,
    isStreaming,
    sendMessage,
    stopStreaming,
    resumeAgentMessage,
    clearMessages: () => clearMessages(mode),
  };
}
