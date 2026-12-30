'use client';

/**
 * Main Chat Page — assembles Sidebar + ChatHeader + Messages + ChatInput.
 * Renders WelcomeScreen when no messages exist.
 * In RAG mode, shows a collapsible document panel beside the chat area.
 * Protected by AuthGuard — redirects to /login if unauthenticated.
 */

import { Suspense, useEffect, useRef } from 'react';
import { useSearchParams } from 'next/navigation';
import AmbientBackground from '@/components/layout/AmbientBackground';
import Sidebar from '@/components/layout/Sidebar';
import ChatHeader from '@/components/layout/ChatHeader';
import WelcomeScreen from '@/components/chat/WelcomeScreen';
import MessageBubble from '@/components/chat/MessageBubble';
import TypingIndicator from '@/components/chat/TypingIndicator';
import ChatInput from '@/components/chat/ChatInput';
import AuthGuard from '@/components/auth/AuthGuard';
import RAGPanel from '@/components/rag/RAGPanel';
import AgentPanel from '@/components/agent/AgentPanel';
import { useChat } from '@/hooks/useChat';
import { useHealth } from '@/hooks/useHealth';
import { authFetch } from '@/lib/auth';
import { pushToast } from '@/hooks/useToast';
import { useAppStore } from '@/stores/appStore';
import type { AppMode, ChatMessage } from '@/lib/types';

interface ApiConversationMessage {
  id?: number | string;
  role: string;
  content: string;
  mode?: string | null;
  created_at?: string | null;
  metadata?: {
    sources?: ChatMessage['sources'];
    agent_steps?: ChatMessage['agentSteps'];
  } | null;
}

function ChatContent() {
  const { messages, isStreaming, sendMessage, resumeAgentMessage } = useChat();
  const mode = useAppStore((s) => s.mode);
  const setMode = useAppStore((s) => s.setMode);
  const setMessages = useAppStore((s) => s.setMessages);
  const searchParams = useSearchParams();
  const convId = searchParams.get('conv');
  const loadedConvRef = useRef<string | null>(null);
  useHealth(); // Start health polling

  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Hydrate conversation when navigated from /history?conv=<id>
  useEffect(() => {
    if (!convId || loadedConvRef.current === convId) return;
    loadedConvRef.current = convId;
    let cancelled = false;

    authFetch(`/api/conversations/${encodeURIComponent(convId)}`)
      .then(async (res) => {
        if (!res.ok) {
          throw new Error('Could not load conversation');
        }
        const data = await res.json();
        if (cancelled) return;
        const convMode: AppMode =
          data.mode === 'rag' || data.mode === 'agent' ? data.mode : 'chat';
        const rawMsgs: ApiConversationMessage[] = Array.isArray(data.messages)
          ? data.messages
          : [];
        const hydrated: ChatMessage[] = rawMsgs
          .filter((m) => m.role === 'user' || m.role === 'assistant')
          .map((m, idx) => ({
            id: String(m.id ?? `${convId}_${idx}`),
            role: m.role === 'user' ? 'user' : 'assistant',
            content: String(m.content ?? ''),
            mode: (m.mode === 'chat' || m.mode === 'rag' || m.mode === 'agent'
              ? m.mode
              : convMode) as AppMode,
            timestamp: m.created_at ? new Date(m.created_at) : new Date(),
            sources: Array.isArray(m.metadata?.sources) ? m.metadata.sources : undefined,
            agentSteps: Array.isArray(m.metadata?.agent_steps)
              ? m.metadata.agent_steps
              : undefined,
          }));
        setMode(convMode);
        setMessages(hydrated);
      })
      .catch(() => {
        if (!cancelled) {
          pushToast({ type: 'error', title: 'History load failed', message: 'Could not resume conversation' });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [convId, setMessages, setMode]);

  // Filter messages to isolate each mode's conversation (Chat vs RAG vs Agent)
  const currentMessages = messages.filter((m) => m.mode === mode);
  const hasMessages = currentMessages.length > 0;

  // Auto-scroll on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [currentMessages]);

  return (
    <>
      <AmbientBackground />
      <div className="app-layout">
        <Sidebar />
        <div className="chat-with-panel" style={{ display: 'flex', flex: 1, minWidth: 0 }}>
          {/* RAG Document Panel — only in RAG mode */}
          {mode === 'rag' && <RAGPanel />}

          {/* Agent File Panel — only in Agent mode */}
          {mode === 'agent' && <AgentPanel />}

          <main className="chat-main">
            <ChatHeader />

            <div className="messages-area">
              {!hasMessages ? (
                <WelcomeScreen onSend={sendMessage} />
              ) : (
                <>
                  {currentMessages.map((msg) => (
                    <MessageBubble key={msg.id} message={msg} onApprove={resumeAgentMessage} />
                  ))}
                  {isStreaming && !currentMessages.some((m) => m.isStreaming) && (
                    <TypingIndicator />
                  )}
                  <div ref={messagesEndRef} />
                </>
              )}
            </div>

            <ChatInput onSend={sendMessage} />
          </main>
        </div>
      </div>
    </>
  );
}

export default function HomePage() {
  return (
    <AuthGuard>
      <Suspense
        fallback={
          <div className="auth-loading">
            <div className="auth-loading-spinner" />
            <p>Loading...</p>
          </div>
        }
      >
        <ChatContent />
      </Suspense>
    </AuthGuard>
  );
}
