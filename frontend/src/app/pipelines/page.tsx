'use client';

/**
 * Pipelines Page — ETL pipeline builder, execution, scheduling.
 */

import { useState, useEffect, useCallback } from 'react';
import Link from 'next/link';
import { ArrowLeft, Plus, Play, Trash2, Clock, CheckCircle, XCircle, GitBranch, Calendar, Edit2, Pause } from 'lucide-react';
import AmbientBackground from '@/components/layout/AmbientBackground';
import Sidebar from '@/components/layout/Sidebar';
import AuthGuard from '@/components/auth/AuthGuard';
import { authFetch } from '@/lib/auth';
import { pushToast } from '@/hooks/useToast';

interface PipelineStep { type: string; sql?: string; code?: string; message?: string; source?: string; }
interface PipelineItem { id: string; name: string; description: string; steps: PipelineStep[]; created_at: string; }
interface RunItem { id: number; status: string; started_at: string; duration_ms?: number; error?: string; step_results: Array<{ type: string; success: boolean; output?: string; error?: string; row_count?: number; }>; }
interface ScheduleItem { id: string; name: string; job_type: string; cron_expression: string; is_active: boolean; last_status?: string; }
interface SourceOption { id: string; name: string; source_type?: string; }

export default function PipelinesPage() {
  const [pipelines, setPipelines] = useState<PipelineItem[]>([]);
  const [schedules, setSchedules] = useState<ScheduleItem[]>([]);
  const [runs, setRuns] = useState<RunItem[]>([]);
  const [selectedPipeline, setSelectedPipeline] = useState<PipelineItem | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [sources, setSources] = useState<SourceOption[]>([{ id: 'local', name: 'Local SQLite (Default)' }]);
  const [newPipeline, setNewPipeline] = useState({ name: '', description: '', steps: [{ type: 'query', sql: '', source: 'local' }] as PipelineStep[] });
  const [showSchedule, setShowSchedule] = useState(false);
  const [newSchedule, setNewSchedule] = useState({ name: '', cron_expression: '0 * * * *' });
  const [runningPipelineId, setRunningPipelineId] = useState<string | null>(null);
  const [editingPipelineId, setEditingPipelineId] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [pRaw, sRaw, srcResRaw] = await Promise.all([
        authFetch('/api/pipelines'),
        authFetch('/api/pipelines/schedules/all'),
        authFetch('/api/governance/sources'),
      ]);
      if (pRaw.ok) {
        const pRes = await pRaw.json();
        setPipelines(Array.isArray(pRes) ? pRes : []);
      }
      if (sRaw.ok) {
        const sRes = await sRaw.json();
        setSchedules(Array.isArray(sRes) ? sRes : []);
      }
      if (srcResRaw.ok) {
        const srcRes = await srcResRaw.json();
        if (Array.isArray(srcRes)) {
          const sqlSources = srcRes.filter((s: SourceOption) => s.source_type === 'sql' || s.source_type === 'csv');
          setSources([{ id: 'local', name: 'Local SQLite (Default)' }, ...sqlSources]);
        }
      }
    } catch {
      pushToast({ type: 'error', title: 'Failed to load pipelines' });
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void loadAll(); }, 0);
    return () => window.clearTimeout(timer);
  }, [loadAll]);

  const savePipeline = async () => {
    if (!newPipeline.name.trim()) return;
    const res = editingPipelineId
      ? await authFetch(`/api/pipelines/${editingPipelineId}`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(newPipeline),
        })
      : await authFetch('/api/pipelines', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(newPipeline),
        });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      pushToast({ type: 'error', title: 'Save failed', message: err.detail });
      return;
    }
    pushToast({ type: 'success', title: editingPipelineId ? 'Pipeline updated' : 'Pipeline created' });
    setShowCreate(false);
    setEditingPipelineId(null);
    setNewPipeline({ name: '', description: '', steps: [{ type: 'query', sql: '', source: 'local' }] });
    loadAll();
  };

  const startEditPipeline = (p: PipelineItem) => {
    setNewPipeline({ name: p.name, description: p.description, steps: p.steps });
    setEditingPipelineId(p.id);
    setShowCreate(true);
  };

  const runPipeline = async (id: string) => {
    setRunningPipelineId(id);
    const p = pipelines.find(x => x.id === id);
    if (p && selectedPipeline?.id !== id) {
      setSelectedPipeline(p);
    }
    try {
      await authFetch(`/api/pipelines/${id}/run`, { method: 'POST' });
      await loadRuns(id);
      await loadAll();
    } finally {
      setRunningPipelineId(null);
    }
  };

  const loadRuns = async (id: string) => {
    try {
      const res = await authFetch(`/api/pipelines/${encodeURIComponent(id)}/runs`);
      if (!res.ok) {
        pushToast({ type: 'error', title: 'Failed to load pipeline runs' });
        return;
      }
      setRuns(await res.json());
    } catch {
      pushToast({ type: 'error', title: 'Network error loading pipeline runs' });
    }
  };

  const selectPipeline = (p: PipelineItem) => {
    setSelectedPipeline(p);
    loadRuns(p.id);
  };

  const deletePipeline = async (id: string) => {
    await authFetch(`/api/pipelines/${id}`, { method: 'DELETE' });
    if (selectedPipeline?.id === id) { setSelectedPipeline(null); setRuns([]); }
    loadAll();
  };

  const createSchedule = async () => {
    if (!selectedPipeline || !newSchedule.name.trim()) return;
    const res = await authFetch('/api/pipelines/schedules', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...newSchedule, job_type: 'pipeline', target_id: selectedPipeline.id }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      pushToast({ type: 'error', title: 'Schedule failed', message: err.detail });
      return;
    }
    pushToast({ type: 'success', title: 'Schedule created' });
    setShowSchedule(false);
    setNewSchedule({ name: '', cron_expression: '0 * * * *' });
    loadAll();
  };

  const toggleSchedule = async (jobId: string) => {
    const res = await authFetch(`/api/pipelines/schedules/${jobId}/toggle`, { method: 'PUT' });
    if (!res.ok) {
      pushToast({ type: 'error', title: 'Toggle failed' });
      return;
    }
    loadAll();
  };

  const deleteSchedule = async (jobId: string) => {
    const res = await authFetch(`/api/pipelines/schedules/${jobId}`, { method: 'DELETE' });
    if (!res.ok) {
      pushToast({ type: 'error', title: 'Delete schedule failed' });
      return;
    }
    pushToast({ type: 'success', title: 'Schedule deleted' });
    loadAll();
  };

  const addStep = () => {
    setNewPipeline(p => ({ ...p, steps: [...p.steps, { type: 'query', sql: '', source: 'local' }] }));
  };

  const removeStep = (idx: number) => {
    setNewPipeline(p => ({
      ...p,
      steps: p.steps.length > 1 ? p.steps.filter((_, i) => i !== idx) : p.steps,
    }));
  };

  const updateStep = (idx: number, field: string, value: string) => {
    const steps = [...newPipeline.steps];
    (steps[idx] as unknown as Record<string, string>)[field] = value;
    setNewPipeline(p => ({ ...p, steps }));
  };

  return (
    <AuthGuard>
      <AmbientBackground />
      <div className="app-layout">
        <Sidebar />
        <main className="chat-main">
          <div className="dashboard-page">
            <Link href="/chat" className="back-link"><ArrowLeft size={16} /> Back to Chat</Link>
            <h1 className="dashboard-title">Pipelines</h1>
            <p className="dashboard-subtitle">Build, run, and schedule ETL pipelines</p>

            <div style={{ display: 'flex', gap: 8, marginBottom: 16 }}>
              <button className="sql-run-btn" onClick={() => {
                setShowCreate(!showCreate);
                if (!showCreate) {
                  setEditingPipelineId(null);
                  setNewPipeline({ name: '', description: '', steps: [{ type: 'query', sql: '', source: 'local' }] });
                }
              }}><Plus size={14} /> New Pipeline</button>
            </div>

            {/* Create Form */}
            {showCreate && (
              <div className="pipeline-create-form">
                <input placeholder="Pipeline name" value={newPipeline.name} onChange={e => setNewPipeline(p => ({ ...p, name: e.target.value }))} className="sql-save-input" />
                <input placeholder="Description" value={newPipeline.description} onChange={e => setNewPipeline(p => ({ ...p, description: e.target.value }))} className="sql-save-input" />

                <p className="section-label" style={{ marginTop: 12 }}>Steps</p>
                {newPipeline.steps.map((step, i) => (
                  <div key={i} className="pipeline-step-row">
                    <select value={step.type} onChange={e => updateStep(i, 'type', e.target.value)} className="styled-select" style={{ width: 120 }}>
                      <option value="query">SQL Query</option>
                      <option value="python">Python</option>
                      <option value="notify">Notify</option>
                    </select>
                    {step.type === 'query' && (
                      <select value={step.source || 'local'} onChange={e => updateStep(i, 'source', e.target.value)} className="styled-select" style={{ width: 180 }}>
                        {sources.map(s => (
                          <option key={s.id} value={s.id}>{s.name}</option>
                        ))}
                      </select>
                    )}
                    {step.type === 'query' && <input placeholder="SQL query..." value={step.sql || ''} onChange={e => updateStep(i, 'sql', e.target.value)} className="sql-save-input" style={{ flex: 1 }} />}
                    {step.type === 'python' && <input placeholder="Python code..." value={step.code || ''} onChange={e => updateStep(i, 'code', e.target.value)} className="sql-save-input" style={{ flex: 1 }} />}
                    {step.type === 'notify' && <input placeholder="Message..." value={step.message || ''} onChange={e => updateStep(i, 'message', e.target.value)} className="sql-save-input" style={{ flex: 1 }} />}
                    {newPipeline.steps.length > 1 && (
                      <button className="icon-btn icon-btn-sm" onClick={() => removeStep(i)} title="Remove Step"><Trash2 size={14} /></button>
                    )}
                  </div>
                ))}
                <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                  <button className="governance-add-btn" onClick={addStep}><Plus size={14} /> Add Step</button>
                  <button className="sql-run-btn" onClick={savePipeline}>{editingPipelineId ? 'Update Pipeline' : 'Create Pipeline'}</button>
                  <button className="governance-add-btn" onClick={() => { setShowCreate(false); setEditingPipelineId(null); setNewPipeline({ name: '', description: '', steps: [{ type: 'query', sql: '', source: 'local' }] }); }}>Cancel</button>
                </div>
              </div>
            )}

            {/* Pipeline List */}
            <div className="dashboard-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
              <div>
                <p className="section-label">Pipelines ({pipelines.length})</p>
                <div className="nb-list">
                  {pipelines.map(p => (
                    <div key={p.id} className={`nb-list-item ${selectedPipeline?.id === p.id ? 'selected' : ''}`} onClick={() => selectPipeline(p)}>
                      <GitBranch size={18} />
                      <div className="nb-list-info">
                        <div className="nb-list-name">{p.name}</div>
                        <div className="nb-list-meta">{p.steps.length} steps · {new Date(p.created_at).toLocaleDateString()}</div>
                      </div>
                      <button className="icon-btn icon-btn-sm" disabled={runningPipelineId === p.id} onClick={e => { e.stopPropagation(); runPipeline(p.id); }} title="Run">
                        {runningPipelineId === p.id ? <Clock size={14} className="spin" /> : <Play size={14} />}
                      </button>
                      <button className="icon-btn icon-btn-sm" onClick={e => { e.stopPropagation(); startEditPipeline(p); }} title="Edit"><Edit2 size={14} /></button>
                      <button className="icon-btn icon-btn-sm" onClick={e => { e.stopPropagation(); deletePipeline(p.id); }} title="Delete"><Trash2 size={14} /></button>
                    </div>
                  ))}
                  {pipelines.length === 0 && <p style={{ color: 'var(--text-3)', fontSize: '0.82rem', padding: 16 }}>No pipelines yet</p>}
                </div>
              </div>

              {/* Runs & Schedule */}
              <div>
                {selectedPipeline && (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <p className="section-label">Run History</p>
                      <button className="governance-add-btn" onClick={() => setShowSchedule(!showSchedule)}><Calendar size={14} /> Schedule</button>
                    </div>

                    {showSchedule && (
                      <div className="pipeline-create-form" style={{ marginBottom: 12 }}>
                        <input placeholder="Schedule name" value={newSchedule.name} onChange={e => setNewSchedule(s => ({ ...s, name: e.target.value }))} className="sql-save-input" />
                        <input placeholder="Cron expression (e.g. 0 * * * *)" value={newSchedule.cron_expression} onChange={e => setNewSchedule(s => ({ ...s, cron_expression: e.target.value }))} className="sql-save-input" />
                        <button className="sql-run-btn" onClick={createSchedule} style={{ marginTop: 8 }}>Create Schedule</button>
                      </div>
                    )}

                    <div className="pipeline-runs-list">
                      {runs.map(run => (
                        <div key={run.id} className={`pipeline-run-item ${run.status}`}>
                          <div className="pipeline-run-header">
                            {run.status === 'success' ? <CheckCircle size={14} style={{ color: 'var(--green)' }} /> : run.status === 'failed' ? <XCircle size={14} style={{ color: 'var(--red)' }} /> : <Clock size={14} />}
                            <span className={`audit-action-badge ${run.status === 'failed' ? 'danger' : ''}`}>{run.status}</span>
                            <span className="nb-list-meta">{run.duration_ms != null ? `${run.duration_ms}ms` : ''}</span>
                            <span className="nb-list-meta">{new Date(run.started_at).toLocaleString()}</span>
                          </div>
                          {run.error && <div className="sql-error" style={{ marginTop: 4 }}>{run.error}</div>}
                          {run.step_results && run.step_results.length > 0 && (
                            <div style={{ marginTop: 6, fontSize: '0.74rem', color: 'var(--text-2)' }}>
                              {run.step_results.map((sr, sIdx) => (
                                <div key={sIdx}>
                                  Step {sIdx + 1} ({sr.type}): {sr.success ? 'ok' : 'failed'}
                                  {sr.row_count != null ? ` · ${sr.row_count} rows` : ''}
                                  {sr.output ? ` · ${sr.output.slice(0, 120)}` : ''}
                                  {sr.error ? ` · ${sr.error}` : ''}
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                      {runs.length === 0 && <p style={{ color: 'var(--text-3)', fontSize: '0.82rem' }}>No runs yet</p>}
                    </div>
                  </>
                )}

                {/* Schedules */}
                {schedules.length > 0 && (
                  <>
                    <p className="section-label" style={{ marginTop: 16 }}>Schedules</p>
                    {schedules.map(s => (
                      <div key={s.id} className="pipeline-run-item">
                        <div className="pipeline-run-header">
                          <Calendar size={14} />
                          <span className="nb-list-name">{s.name}</span>
                          <code style={{ fontSize: '0.75rem', color: 'var(--text-2)' }}>{s.cron_expression}</code>
                          <span className={`audit-action-badge ${s.is_active ? '' : 'danger'}`}>{s.is_active ? 'active' : 'paused'}</span>
                          <button className="icon-btn icon-btn-sm" onClick={() => toggleSchedule(s.id)} title={s.is_active ? 'Pause' : 'Resume'}>
                            {s.is_active ? <Pause size={13} /> : <Play size={13} />}
                          </button>
                          <button className="icon-btn icon-btn-sm" onClick={() => deleteSchedule(s.id)} title="Delete Schedule">
                            <Trash2 size={13} />
                          </button>
                        </div>
                      </div>
                    ))}
                  </>
                )}
              </div>
            </div>
          </div>
        </main>
      </div>
    </AuthGuard>
  );
}
