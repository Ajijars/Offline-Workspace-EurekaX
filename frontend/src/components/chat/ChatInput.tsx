'use client';

/**
 * ChatInput — auto-resizing textarea with send button, and keyboard shortcuts.
 */

import { useState, useRef, useCallback, useEffect } from 'react';
import { Send, Square, Mic, MicOff, ImagePlus, X } from 'lucide-react';
import { useAppStore } from '@/stores/appStore';
import { pushToast } from '@/hooks/useToast';
import { MAX_FILE_SIZE_MB, MAX_MESSAGE_LENGTH } from '@/lib/constants';

interface ChatInputProps {
  onSend: (text: string, images?: string[]) => void;
  onStop?: () => void;
}

interface AttachedImage {
  dataUrl: string;
  base64: string;
  name: string;
}

const MODE_PLACEHOLDER = {
  chat: 'Type your message...',
  rag: 'Ask a question about your documents...',
  agent: 'Ask anything — agents will handle it automatically...',
} as const;

interface SpeechRecognitionResultItem {
  isFinal: boolean;
  0: { transcript: string };
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultItem>;
}

interface SpeechRecognitionErrorEventLike {
  error: string;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

interface SpeechWindow extends Window {
  SpeechRecognition?: SpeechRecognitionCtor;
  webkitSpeechRecognition?: SpeechRecognitionCtor;
}

const MAX_IMAGE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024;

export default function ChatInput({ onSend, onStop }: ChatInputProps) {
  const mode = useAppStore((s) => s.mode);
  const isStreaming = useAppStore((s) => s.isStreaming);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [images, setImages] = useState<AttachedImage[]>([]);

  // Voice state
  const [speechSupported, setSpeechSupported] = useState(false);
  const [isListening, setIsListening] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  const autoResize = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 150) + 'px';
  }, []);

  useEffect(() => {
    // Initialize Web Speech API
    if (typeof window === 'undefined') return;
    const win = window as SpeechWindow;
    const SpeechRecognition = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      const t = window.setTimeout(() => setSpeechSupported(false), 0);
      return () => window.clearTimeout(t);
    }

    const t = window.setTimeout(() => setSpeechSupported(true), 0);
    const recognition = new SpeechRecognition();
    recognition.continuous = true;
    recognition.interimResults = true;

    recognition.onresult = (event) => {
      let finalTranscript = '';
      for (let i = event.resultIndex; i < event.results.length; i++) {
        if (event.results[i].isFinal) {
          finalTranscript += event.results[i][0].transcript;
        }
      }
      if (finalTranscript && textareaRef.current) {
        const currentVal = textareaRef.current.value;
        textareaRef.current.value = currentVal ? `${currentVal} ${finalTranscript}` : finalTranscript;
        autoResize();
      }
    };

    recognition.onerror = (event) => {
      pushToast({ type: 'error', title: 'Voice input error', message: event.error });
      setIsListening(false);
    };

    recognition.onend = () => {
      setIsListening(false);
    };

    recognitionRef.current = recognition;
    return () => {
      window.clearTimeout(t);
      try {
        recognition.stop();
      } catch {
        // Ignore if not running
      }
      recognitionRef.current = null;
    };
  }, [autoResize]);

  const toggleListen = useCallback(() => {
    const rec = recognitionRef.current;
    if (!rec) return;
    if (isListening) {
      try {
        rec.stop();
      } catch {
        // Ignore
      }
      setIsListening(false);
    } else {
      try {
        rec.start();
        setIsListening(true);
      } catch (err) {
        pushToast({
          type: 'error',
          title: 'Could not start voice input',
          message: err instanceof Error ? err.message : undefined,
        });
        setIsListening(false);
      }
    }
  }, [isListening]);

  const handleImageUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (mode === 'rag') {
      pushToast({ type: 'warning', title: 'Images not supported in RAG mode', message: 'Switch to Chat or Agent mode to analyze images' });
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }
    const files = Array.from(e.target.files || []);
    if (!files.length) return;

    files.forEach((file) => {
      if (!file.type.startsWith('image/')) {
        pushToast({ type: 'warning', title: 'Unsupported file', message: `${file.name} is not an image` });
        return;
      }
      if (file.size > MAX_IMAGE_SIZE_BYTES) {
        pushToast({
          type: 'warning',
          title: 'File too large',
          message: `${file.name} exceeds the ${MAX_FILE_SIZE_MB} MB limit`,
        });
        return;
      }
      const reader = new FileReader();
      reader.onload = (ev) => {
        if (typeof ev.target?.result === 'string') {
          const dataUrl = ev.target.result;
          const b64 = dataUrl.split(',')[1];
          if (b64) {
            setImages((prev) => [...prev, { dataUrl, base64: b64, name: file.name }]);
          }
        }
      };
      reader.readAsDataURL(file);
    });
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const removeImage = (index: number) => {
    setImages((prev) => prev.filter((_, i) => i !== index));
  };

  const handleSend = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    const text = el.value.trim();
    const usableImages = mode === 'rag' ? [] : images;
    if (mode === 'rag' && images.length > 0) {
      pushToast({ type: 'warning', title: 'Images skipped in RAG mode', message: 'Switch to Chat or Agent mode to send images' });
    }
    if (!text && !usableImages.length) return;
    if (isStreaming) return;
    onSend(text, usableImages.map((img) => img.base64));
    el.value = '';
    el.style.height = 'auto';
    setImages([]);
  }, [onSend, isStreaming, images, mode]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend();
      }
    },
    [handleSend],
  );

  const isRagMode = mode === 'rag';

  return (
    <div className="input-area">
      {images.length > 0 && (
        <div style={{ display: 'flex', gap: 8, padding: '8px 16px', flexWrap: 'wrap' }}>
          {images.map((img, i) => (
            <div key={`${img.name}-${i}`} style={{ position: 'relative' }}>
              <img src={img.dataUrl} alt={img.name} style={{ height: 60, borderRadius: 4 }} />
              <button
                type="button"
                onClick={() => removeImage(i)}
                aria-label={`Remove ${img.name}`}
                style={{ position: 'absolute', top: -4, right: -4, background: 'var(--bg-card)', borderRadius: '50%', padding: 2, cursor: 'pointer', border: '1px solid var(--border)' }}
              >
                <X size={12} />
              </button>
            </div>
          ))}
        </div>
      )}
      <div className="input-wrapper">
        <textarea
          ref={textareaRef}
          className="chat-textarea"
          placeholder={MODE_PLACEHOLDER[mode]}
          rows={1}
          maxLength={MAX_MESSAGE_LENGTH}
          onInput={autoResize}
          onKeyDown={handleKeyDown}
          autoFocus
        />
        <button
          type="button"
          className={`mic-btn ${isListening ? 'listening' : ''}`}
          onClick={toggleListen}
          disabled={!speechSupported}
          title={
            !speechSupported
              ? 'Voice input unavailable in this browser'
              : isListening
                ? 'Stop listening'
                : 'Start voice input'
          }
          aria-label={
            !speechSupported
              ? 'Voice input unavailable'
              : isListening
                ? 'Stop voice input'
                : 'Start voice input'
          }
          style={{
            background: 'none',
            border: 'none',
            color: isListening ? '#ef4444' : 'var(--text-muted)',
            opacity: speechSupported ? 1 : 0.4,
            cursor: speechSupported ? 'pointer' : 'not-allowed',
            padding: '0 8px',
          }}
        >
          {isListening ? <MicOff size={18} /> : <Mic size={18} />}
        </button>
        <input
          type="file"
          accept="image/*"
          multiple
          ref={fileInputRef}
          style={{ display: 'none' }}
          onChange={handleImageUpload}
        />
        <button
          type="button"
          className="attach-btn"
          onClick={() => {
            if (isRagMode) {
              pushToast({ type: 'warning', title: 'Images not supported in RAG mode', message: 'Switch to Chat or Agent mode to analyze images' });
              return;
            }
            fileInputRef.current?.click();
          }}
          disabled={isRagMode}
          title={isRagMode ? 'Images not supported in RAG mode' : 'Attach Image'}
          aria-label={isRagMode ? 'Images not supported in RAG mode' : 'Attach image'}
          style={{
            background: 'none',
            border: 'none',
            color: 'var(--text-muted)',
            opacity: isRagMode ? 0.35 : 1,
            cursor: isRagMode ? 'not-allowed' : 'pointer',
            padding: '0 8px',
          }}
        >
          <ImagePlus size={18} />
        </button>
        {isStreaming && onStop ? (
          <button
            type="button"
            className="send-btn"
            onClick={onStop}
            title="Stop generation"
            aria-label="Stop generation"
            style={{ background: 'var(--red)' }}
          >
            <Square size={16} />
          </button>
        ) : (
          <button
            type="button"
            className="send-btn"
            onClick={handleSend}
            disabled={isStreaming}
            title="Send"
            aria-label="Send message"
          >
            <Send size={18} />
          </button>
        )}
      </div>
      <div style={{ display: 'flex', justifyContent: 'center', marginTop: 12 }}>
        <p style={{ fontSize: '0.75rem', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'center' }}>
          <span className="kbd">Enter</span> Send
          &nbsp;·&nbsp;
          <span className="kbd">Shift+Enter</span> New line
          &nbsp;·&nbsp;
          Mode: <strong style={{ color: 'var(--text-secondary)' }}>{mode.charAt(0).toUpperCase() + mode.slice(1)}</strong>
        </p>
      </div>
    </div>
  );
}
