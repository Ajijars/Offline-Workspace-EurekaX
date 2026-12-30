/**
 * useDocuments — CRUD operations for RAG documents.
 *
 * Loads, uploads, and deletes documents through the RAG API.
 * Updates the Zustand store with the current document list.
 */

'use client';

import { useEffect, useCallback, useRef, useState } from 'react';
import { useAppStore } from '@/stores/appStore';
import { pushToast } from '@/hooks/useToast';
import {
  listDocuments,
  uploadDocument,
  deleteDocument as apiDeleteDocument,
} from '@/lib/api';

export function useDocuments() {
  const documents = useAppStore((s) => s.documents);
  const setDocuments = useAppStore((s) => s.setDocuments);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState('');
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    };
  }, []);

  const scheduleReset = useCallback((delayMs: number) => {
    if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    resetTimerRef.current = setTimeout(() => {
      setUploading(false);
      setUploadProgress('');
      resetTimerRef.current = null;
    }, delayMs);
  }, []);

  const loadDocuments = useCallback(async () => {
    try {
      const data = await listDocuments();
      setDocuments(data.documents || []);
    } catch (err) {
      pushToast({
        type: 'error',
        title: 'Failed to load documents',
        message: err instanceof Error ? err.message : undefined,
      });
    }
  }, [setDocuments]);

  const upload = useCallback(
    async (file: File) => {
      setUploading(true);
      setUploadProgress(`Uploading ${file.name}...`);
      try {
        const result = await uploadDocument(file);
        setUploadProgress(
          `✓ ${file.name} indexed (${result.chunk_count} chunks)`,
        );
        await loadDocuments();
        scheduleReset(2000);
        return result;
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Upload failed';
        setUploadProgress(`✗ ${message}`);
        pushToast({ type: 'error', title: 'Upload failed', message });
        scheduleReset(3000);
        throw err;
      }
    },
    [loadDocuments, scheduleReset],
  );

  const remove = useCallback(
    async (docId: string) => {
      try {
        await apiDeleteDocument(docId);
        await loadDocuments();
        pushToast({ type: 'success', title: 'Document deleted' });
      } catch (err) {
        pushToast({
          type: 'error',
          title: 'Delete failed',
          message: err instanceof Error ? err.message : 'Could not delete document',
        });
      }
    },
    [loadDocuments],
  );

  // Initial load
  useEffect(() => {
    loadDocuments();
  }, [loadDocuments]);

  return {
    documents,
    uploading,
    uploadProgress,
    upload,
    remove,
    reload: loadDocuments,
  };
}
