/**
 * useHealth — polls public `/api/health` every 30 seconds.
 *
 * Updates API, Ollama, Qdrant, and LangGraph health statuses from the
 * single aggregated backend health endpoint without hitting authenticated routes.
 */

'use client';

import { useEffect, useCallback } from 'react';
import { useAppStore } from '@/stores/appStore';
import { getHealth } from '@/lib/api';
import { HEALTH_POLL_INTERVAL } from '@/lib/constants';

export function useHealth() {
  const setHealth = useAppStore((s) => s.setHealth);
  const health = useAppStore((s) => s.health);

  const checkHealth = useCallback(async () => {
    try {
      const data = await getHealth();
      const services = (data as unknown as { services?: Record<string, { status?: string }> }).services || {};
      const ollamaOk = data.ollama === 'healthy' || services.ollama?.status === 'healthy';
      const qdrantOk = data.qdrant === 'healthy' || services.qdrant?.status === 'healthy';
      const graphOk = data.langgraph === 'healthy' || services.langgraph?.status === 'healthy';
      setHealth({
        api: 'healthy',
        ollama: ollamaOk ? 'healthy' : 'unhealthy',
        qdrant: qdrantOk ? 'healthy' : 'unhealthy',
        langgraph: graphOk ? 'healthy' : 'unhealthy',
      });
    } catch {
      setHealth({
        api: 'unhealthy',
        ollama: 'unhealthy',
        qdrant: 'unhealthy',
        langgraph: 'unhealthy',
      });
    }
  }, [setHealth]);

  useEffect(() => {
    checkHealth();
    const interval = setInterval(checkHealth, HEALTH_POLL_INTERVAL);
    return () => clearInterval(interval);
  }, [checkHealth]);

  return { health, refresh: checkHealth };
}
