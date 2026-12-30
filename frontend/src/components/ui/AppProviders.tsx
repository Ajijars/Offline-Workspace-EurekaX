'use client';

/**
 * AppProviders — client-side global providers mounted in root layout.
 * Handles: toast notifications, keyboard shortcuts, connection resilience indicator.
 */

import { useSyncExternalStore } from 'react';
import ToastContainer from '@/components/ui/ToastContainer';
import { useKeyboardShortcuts } from '@/hooks/useKeyboardShortcuts';

function subscribeOnlineStatus(callback: () => void) {
  window.addEventListener('online', callback);
  window.addEventListener('offline', callback);
  return () => {
    window.removeEventListener('online', callback);
    window.removeEventListener('offline', callback);
  };
}

function GlobalSetup({ children }: { children: React.ReactNode }) {
  useKeyboardShortcuts();
  return <>{children}</>;
}

function OfflineBanner() {
  const offline = useSyncExternalStore(
    subscribeOnlineStatus,
    () => !navigator.onLine,
    () => false,
  );

  if (!offline) return null;

  return (
    <div
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        background: 'rgba(245, 158, 11, 0.92)',
        color: '#111827',
        textAlign: 'center',
        padding: '6px 12px',
        fontSize: '12px',
        fontWeight: 600,
        zIndex: 10000,
        letterSpacing: '0.01em',
      }}
      role="status"
    >
      Offline mode — local AI, RAG, SQL, and notebook features continue working without internet.
    </div>
  );
}

export default function AppProviders({ children }: { children: React.ReactNode }) {
  return (
    <GlobalSetup>
      <OfflineBanner />
      {children}
      <ToastContainer />
    </GlobalSetup>
  );
}
