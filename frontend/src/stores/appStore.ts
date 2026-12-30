/**
 * Zustand global store for application state.
 *
 * Manages mode, model selection, temperature, conversation history,
 * documents, agent files, sidebar state, and service health.
 */

import { create } from 'zustand';
import type { AppMode, ChatMessage, DocumentInfo, ModelInfo, ServiceHealth, AgentFileInfo } from '@/lib/types';
import { DEFAULT_MODEL, DEFAULT_TEMPERATURE } from '@/lib/constants';
import { getModels } from '@/lib/api';

let _modelsPromise: Promise<void> | null = null;

interface AppState {
  // ── Mode ──
  mode: AppMode;
  setMode: (mode: AppMode) => void;

  // ── Model & Temperature ──
  currentModel: string;
  setCurrentModel: (model: string) => void;
  availableModels: ModelInfo[];
  modelsLoaded: boolean;
  loadModels: () => Promise<void>;
  temperature: number;
  setTemperature: (temp: number) => void;

  // ── Conversation Persistence ──
  conversationId: string | null;
  setConversationId: (id: string | null) => void;

  // ── Chat ──
  messages: ChatMessage[];
  addMessage: (msg: ChatMessage) => void;
  updateMessage: (id: string, patch: Partial<ChatMessage>) => void;
  setMessages: (messages: ChatMessage[]) => void;
  clearMessages: (mode?: AppMode) => void;
  isStreaming: boolean;
  setIsStreaming: (v: boolean) => void;

  // ── RAG Documents ──
  documents: DocumentInfo[];
  setDocuments: (docs: DocumentInfo[]) => void;

  // ── Agent Files ──
  agentFiles: AgentFileInfo[];
  addAgentFile: (file: AgentFileInfo) => void;
  removeAgentFile: (index: number) => void;
  clearAgentFiles: () => void;

  // ── Sidebar ──
  sidebarOpen: boolean;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;

  // ── Health ──
  health: ServiceHealth;
  setHealth: (patch: Partial<ServiceHealth>) => void;
}

export const useAppStore = create<AppState>((set, get) => ({
  // ── Mode ──
  mode: 'chat',
  setMode: (mode) => set({ mode }),

  // ── Model & Temperature ──
  currentModel: DEFAULT_MODEL,
  setCurrentModel: (currentModel) => set({ currentModel }),
  availableModels: [],
  modelsLoaded: false,
  loadModels: async () => {
    if (get().modelsLoaded) return;
    if (_modelsPromise) return _modelsPromise;
    _modelsPromise = getModels()
      .then((data) => {
        const models = data.models || [];
        const storeModel = get().currentModel;
        const hasCurrent = models.some((m) => m.name === storeModel);
        const nextModel =
          data.default_model && (!storeModel || !hasCurrent)
            ? data.default_model
            : storeModel;
        set({ availableModels: models, modelsLoaded: true, currentModel: nextModel });
      })
      .catch(() => {
        const fallbackModel = get().currentModel || DEFAULT_MODEL;
        set({
          availableModels: [{ name: fallbackModel, size: null, modified_at: null }],
          modelsLoaded: false,
        });
      })
      .finally(() => {
        _modelsPromise = null;
      });
    return _modelsPromise;
  },
  temperature: DEFAULT_TEMPERATURE,
  setTemperature: (temperature) => set({ temperature }),

  // ── Conversation Persistence ──
  conversationId: null,
  setConversationId: (conversationId) => set({ conversationId }),

  // ── Chat ──
  messages: [],
  addMessage: (msg) => set((s) => ({ messages: [...s.messages, msg] })),
  updateMessage: (id, patch) =>
    set((s) => ({
      messages: s.messages.map((m) => (m.id === id ? { ...m, ...patch } : m)),
    })),
  setMessages: (messages) => set({ messages }),
  clearMessages: (mode) =>
    set((s) => ({
      messages: mode ? s.messages.filter((m) => m.mode !== mode) : [],
      conversationId: null,
    })),
  isStreaming: false,
  setIsStreaming: (isStreaming) => set({ isStreaming }),

  // ── RAG Documents ──
  documents: [],
  setDocuments: (documents) => set({ documents }),

  // ── Agent Files ──
  agentFiles: [],
  addAgentFile: (file) =>
    set((s) => {
      if (s.agentFiles.some((f) => f.path === file.path || f.filename === file.filename)) return s;
      return { agentFiles: [...s.agentFiles, file] };
    }),
  removeAgentFile: (index) =>
    set((s) => ({ agentFiles: s.agentFiles.filter((_, i) => i !== index) })),
  clearAgentFiles: () => set({ agentFiles: [] }),

  // ── Sidebar ──
  sidebarOpen: true,
  toggleSidebar: () => set((s) => ({ sidebarOpen: !s.sidebarOpen })),
  setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),

  // ── Health ──
  health: {
    api: 'checking',
    ollama: 'checking',
    qdrant: 'checking',
    langgraph: 'checking',
  },
  setHealth: (patch) => set((s) => ({ health: { ...s.health, ...patch } })),
}));
