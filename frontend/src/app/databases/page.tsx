'use client';

/**
 * Databases Page — unified MongoDB + SQL connectivity management.
 * Admins can manage connections; all users can query.
 */

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import {
  ArrowLeft, Database, HardDrive, Server, Play, RefreshCw,
  CheckCircle2, XCircle, Table2, ChevronRight, ChevronDown,
  Search, Clock, Copy, AlertTriangle, Loader2,
  FolderOpen, Code, BarChart3, Sparkles,
} from 'lucide-react';
import AmbientBackground from '@/components/layout/AmbientBackground';
import Sidebar from '@/components/layout/Sidebar';
import AuthGuard from '@/components/auth/AuthGuard';
import { useAuthStore } from '@/stores/authStore';
import { useAppStore } from '@/stores/appStore';
import { authFetch } from '@/lib/auth';
import { STREAM_BASE } from '@/lib/constants';
import { pushToast } from '@/hooks/useToast';

type Tab = 'mongodb' | 'sql';

interface SchemaField {
  name: string;
  types: string[];
}

interface QueryResult {
  success: boolean;
  documents?: Record<string, unknown>[];
  columns?: string[];
  rows?: Record<string, unknown>[];
  count?: number;
  row_count?: number;
  duration_ms?: number;
  error?: string;
  truncated?: boolean;
}

interface HistoryEntry {
  id: number;
  source_name: string;
  query_text: string;
  status: string;
  row_count: number | null;
  duration_ms: number | null;
  error_message: string | null;
  created_at: string;
}

export default function DatabasesPage() {
  const user = useAuthStore((s) => s.user);
  const currentModel = useAppStore((s) => s.currentModel);
  const isAdmin = user?.role === 'admin';

  const [activeTab, setActiveTab] = useState<Tab>('mongodb');

  // MongoDB state
  const [mongoConnStr, setMongoConnStr] = useState('mongodb://localhost:27017');
  const [mongoConnected, setMongoConnected] = useState(false);
  const [mongoConnecting, setMongoConnecting] = useState(false);
  const [mongoDatabases, setMongoDatabases] = useState<string[]>([]);
  const [mongoSelectedDb, setMongoSelectedDb] = useState('');
  const [mongoCollections, setMongoCollections] = useState<string[]>([]);
  const [mongoSelectedColl, setMongoSelectedColl] = useState('');
  const [mongoSchema, setMongoSchema] = useState<SchemaField[]>([]);
  const [mongoQuery, setMongoQuery] = useState('{}');
  const [mongoLimit, setMongoLimit] = useState(50);
  const [mongoResult, setMongoResult] = useState<QueryResult | null>(null);
  const [mongoRunning, setMongoRunning] = useState(false);

  // SQL state
  const [sqlQuery, setSqlQuery] = useState('SELECT 1 AS ok;');
  const [sqlSource, setSqlSource] = useState('local');
  const [sqlResult, setSqlResult] = useState<QueryResult | null>(null);
  const [sqlRunning, setSqlRunning] = useState(false);
  const [sqlHistory, setSqlHistory] = useState<HistoryEntry[]>([]);
  const [sqlTables, setSqlTables] = useState<string[]>([]);
  const [sqlSelectedTable, setSqlSelectedTable] = useState('');
  const [sqlSchema, setSqlSchema] = useState<{ name: string; type: string }[]>([]);
  const [sqlStatus, setSqlStatus] = useState<'unknown' | 'connected' | 'error'>('unknown');
  const [showHistory, setShowHistory] = useState(false);
  const [aiPrompt, setAiPrompt] = useState('');
  const [generatingSql, setGeneratingSql] = useState(false);
  const [sources, setSources] = useState<{ id: string; name: string }[]>([{ id: 'local', name: 'Local SQLite (Default)' }]);

  // Error
  const [error, setError] = useState('');

  // ── Data Loading (hoisted via useCallback before effects) ──

  const loadSources = useCallback(async () => {
    try {
      const res = await authFetch('/api/governance/sources');
      const data: unknown = await res.json();
      if (res.ok && Array.isArray(data)) {
        const rows = data as Array<{ id: string; name: string; source_type: string }>;
        const sqlSources = rows.filter((s) => s.source_type === 'sql' || s.source_type === 'csv');
        setSources([{ id: 'local', name: 'Local SQLite (Default)' }, ...sqlSources.map((s) => ({ id: s.id, name: s.name }))]);
      }
    } catch (e) {
      console.error(e);
    }
  }, []);

  const loadMongoDatabases = useCallback(async () => {
    try {
      const res = await authFetch('/api/db/mongodb/databases');
      if (!res.ok) {
        pushToast({ type: 'error', title: 'Failed to list MongoDB databases' });
        return;
      }
      const data = await res.json();
      setMongoDatabases(data.databases || []);
    } catch {
      pushToast({ type: 'error', title: 'Network error listing MongoDB databases' });
    }
  }, []);

  const checkMongoStatus = useCallback(async () => {
    try {
      const res = await authFetch('/api/db/mongodb/status');
      if (!res.ok) return;
      const data = await res.json();
      setMongoConnected(Boolean(data.connected));
      if (data.connected) {
        loadMongoDatabases();
      }
    } catch {
      setMongoConnected(false);
    }
  }, [loadMongoDatabases]);

  const loadSqlHistory = useCallback(async () => {
    try {
      const res = await authFetch('/api/db/sql/history?limit=20');
      if (!res.ok) return;
      const data = await res.json();
      setSqlHistory(data.history || []);
    } catch {
      pushToast({ type: 'warning', title: 'Could not load SQL history' });
    }
  }, []);

  const loadSqlTables = useCallback(async () => {
    try {
      const res = await authFetch(`/api/query/schema?source_id=${encodeURIComponent(sqlSource)}`);
      const data = await res.json();
      if (res.ok && data.schema) {
        setSqlTables(data.schema.map((t: { table_name: string }) => t.table_name));
        setSqlSchema([]);
        setSqlSelectedTable('');
        setSqlStatus('connected');
      } else {
        setSqlTables([]);
        setSqlSchema([]);
        setSqlStatus('error');
      }
    } catch {
      setSqlTables([]);
      setSqlStatus('error');
    }
  }, [sqlSource]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void checkMongoStatus();
      void loadSqlHistory();
      void loadSources();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [checkMongoStatus, loadSqlHistory, loadSources]);

  useEffect(() => {
    if (activeTab !== 'sql' || !sqlSource) return;
    const timer = window.setTimeout(() => {
      void loadSqlTables();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [activeTab, sqlSource, loadSqlTables]);

  // ── MongoDB Functions ──

  const connectMongo = async () => {
    setMongoConnecting(true);
    setError('');
    try {
      const res = await authFetch('/api/db/mongodb/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ connection_string: mongoConnStr }),
      });
      const data = await res.json();
      if (res.ok) {
        setMongoConnected(true);
        setMongoDatabases(data.databases || []);
      } else {
        setError(data.detail || 'Failed to connect');
      }
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Connection failed');
    }
    setMongoConnecting(false);
  };

  const selectMongoDb = async (db: string) => {
    setMongoSelectedDb(db);
    setMongoSelectedColl('');
    setMongoSchema([]);
    setMongoResult(null);
    try {
      const res = await authFetch(`/api/db/mongodb/collections?database=${encodeURIComponent(db)}`);
      if (!res.ok) {
        pushToast({ type: 'error', title: 'Failed to list collections' });
        return;
      }
      const data = await res.json();
      setMongoCollections(data.collections || []);
    } catch {
      pushToast({ type: 'error', title: 'Network error listing collections' });
    }
  };

  const selectMongoColl = async (coll: string) => {
    setMongoSelectedColl(coll);
    setMongoResult(null);
    try {
      const res = await authFetch(
        `/api/db/mongodb/schema?database=${encodeURIComponent(mongoSelectedDb)}&collection=${encodeURIComponent(coll)}`
      );
      if (!res.ok) {
        pushToast({ type: 'error', title: 'Failed to inspect collection schema' });
        return;
      }
      const data = await res.json();
      setMongoSchema(data.fields || []);
    } catch {
      pushToast({ type: 'error', title: 'Network error inspecting collection schema' });
    }
  };

  const runMongoQuery = async () => {
    if (!mongoSelectedDb || !mongoSelectedColl) return;
    setMongoRunning(true);
    setError('');
    try {
      let filter = {};
      try { filter = JSON.parse(mongoQuery); } catch { setError('Invalid JSON filter'); setMongoRunning(false); return; }
      const res = await authFetch('/api/db/mongodb/query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          database: mongoSelectedDb,
          collection: mongoSelectedColl,
          filter,
          limit: mongoLimit,
        }),
      });
      const data = await res.json();
      setMongoResult(data);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'MongoDB query failed');
    }
    setMongoRunning(false);
  };

  // ── SQL Functions ──

  const selectSqlTable = async (table: string) => {
    setSqlSelectedTable(table);
    try {
      const res = await authFetch(`/api/query/schema?source_id=${encodeURIComponent(sqlSource)}`);
      const data = await res.json();
      if (res.ok && data.schema) {
        const found = data.schema.find((t: { table_name: string; columns: { name: string; type: string }[] }) => t.table_name === table);
        if (found) {
          setSqlSchema(found.columns.map((c: { name: string; type: string }) => ({ name: c.name, type: c.type })));
        } else {
          setSqlSchema([]);
        }
      }
    } catch {
      pushToast({ type: 'error', title: 'Failed to inspect table schema' });
    }
  };

  const runSqlQuery = async () => {
    if (!sqlQuery.trim()) return;
    setSqlRunning(true);
    setError('');
    try {
      const res = await authFetch('/api/query/sql', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ 
          sql: sqlQuery, 
          source_name: sqlSource
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data.detail || data.error || 'Query execution failed');
        setSqlResult({ success: false, error: data.detail || data.error });
      } else if (!data.success) {
        setError(data.error || 'Query execution failed');
        setSqlResult(data);
      } else {
        setSqlResult(data);
        loadSqlHistory();
      }
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'SQL query failed');
    }
    setSqlRunning(false);
  };

  const generateSql = async () => {
    if (!aiPrompt.trim()) return;
    setGeneratingSql(true);
    try {
      const schemaContext = sqlSelectedTable
        ? `${sqlSelectedTable} (${sqlSchema.map((c) => `${c.name}: ${c.type}`).join(', ')})`
        : sqlTables.join(', ');

      const payload = JSON.stringify({ question: aiPrompt, schema_context: schemaContext, model: currentModel });
      const reqHeaders = { 'Content-Type': 'application/json' };

      let res: Response;
      try {
        res = await authFetch(`${STREAM_BASE}/query/generate-sql`, {
          method: 'POST',
          headers: reqHeaders,
          body: payload,
        });
      } catch {
        res = await authFetch('/api/query/generate-sql', {
          method: 'POST',
          headers: reqHeaders,
          body: payload,
        });
      }
      
      if (!res.ok) {
        const contentType = res.headers.get('content-type');
        if (contentType && contentType.includes('application/json')) {
          const data = await res.json();
          setError(`AI Error: ${data.detail || 'Failed to generate SQL'}`);
        } else {
          setError(`Error (${res.status}): The local AI model took too long to respond. Please wait a moment and try again.`);
        }
        setGeneratingSql(false);
        return;
      }

      const data = await res.json();
      if (data.sql) {
        setSqlQuery(data.sql);
      } else {
        setError('Received empty response from the AI model.');
      }
    } catch (err) {
      setError(`Local server connection failed. Please ensure the local backend server is running on port 8000. (Note: No internet connection is needed — EurekaX operates 100% locally). Details: ${err instanceof Error ? err.message : 'Unknown error'}`);
    }
    setGeneratingSql(false);
  };

  return (
    <AuthGuard>
      <AmbientBackground />
      <div className="app-layout">
        <Sidebar />
        <main className="chat-main">
          <div className="dashboard-page databases-page">
            <Link href={user?.role === 'admin' ? '/admin-home' : '/employee-home'} className="back-link">
              <ArrowLeft size={16} /> Back to Home
            </Link>

            <h1 className="dashboard-title">
              <HardDrive size={24} style={{ verticalAlign: 'middle', marginRight: 8 }} />
              Database Connectivity
            </h1>
            <p className="dashboard-subtitle">
              Connect and query MongoDB and SQL databases from a unified interface
            </p>

            {/* Error Banner */}
            {error && (
              <div className="db-error-banner">
                <AlertTriangle size={16} />
                <span>{error}</span>
                <button onClick={() => setError('')}>×</button>
              </div>
            )}

            {/* Tab Switcher */}
            <div className="db-tabs">
              <button
                className={`db-tab ${activeTab === 'mongodb' ? 'active mongo-active' : ''}`}
                onClick={() => setActiveTab('mongodb')}
              >
                <Database size={16} />
                MongoDB
                <span className={`db-tab-dot ${mongoConnected ? 'connected' : 'disconnected'}`} />
              </button>
              <button
                className={`db-tab ${activeTab === 'sql' ? 'active sql-active' : ''}`}
                onClick={() => setActiveTab('sql')}
              >
                <BarChart3 size={16} />
                SQL
                <span className={`db-tab-dot ${sqlStatus === 'connected' ? 'connected' : 'disconnected'}`} />
              </button>
            </div>

            {/* ═══════════════════════════ MongoDB Tab ═══════════════════════════ */}
            {activeTab === 'mongodb' && (
              <div className="db-panel">
                {/* Connection Section */}
                <div className="db-section">
                  <h3 className="db-section-title">
                    <Server size={16} /> Connection
                  </h3>
                  <div className="db-connection-row">
                    {isAdmin ? (
                      <>
                        <input
                          type="text"
                          className="db-input"
                          placeholder="mongodb://localhost:27017"
                          value={mongoConnStr}
                          onChange={(e) => setMongoConnStr(e.target.value)}
                        />
                        <button
                          className="db-connect-btn"
                          onClick={connectMongo}
                          disabled={mongoConnecting}
                        >
                          {mongoConnecting ? (
                            <><Loader2 size={14} className="db-spin" /> Connecting...</>
                          ) : mongoConnected ? (
                            <><RefreshCw size={14} /> Reconnect</>
                          ) : (
                            <><Play size={14} /> Connect</>
                          )}
                        </button>
                      </>
                    ) : (
                      <div className="db-readonly-status">
                        <span className={`landing-db-badge ${mongoConnected ? 'connected' : 'disconnected'}`}>
                          {mongoConnected ? (
                            <><CheckCircle2 size={12} /> Connected</>
                          ) : (
                            <><XCircle size={12} /> Not Connected — Contact Admin</>
                          )}
                        </span>
                      </div>
                    )}
                  </div>
                </div>

                {mongoConnected && (
                  <>
                    {/* Database Browser */}
                    <div className="db-section">
                      <h3 className="db-section-title">
                        <FolderOpen size={16} /> Browser
                      </h3>
                      <div className="db-browser">
                        {/* Databases List */}
                        <div className="db-browser-col">
                          <div className="db-browser-header">Databases ({mongoDatabases.length})</div>
                          <div className="db-browser-list">
                            {mongoDatabases.map((db) => (
                              <button
                                key={db}
                                className={`db-browser-item ${mongoSelectedDb === db ? 'selected' : ''}`}
                                onClick={() => selectMongoDb(db)}
                              >
                                <Database size={13} />
                                <span>{db}</span>
                                {mongoSelectedDb === db ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              </button>
                            ))}
                          </div>
                        </div>

                        {/* Collections List */}
                        <div className="db-browser-col">
                          <div className="db-browser-header">
                            Collections {mongoSelectedDb && `(${mongoCollections.length})`}
                          </div>
                          <div className="db-browser-list">
                            {mongoCollections.map((coll) => (
                              <button
                                key={coll}
                                className={`db-browser-item ${mongoSelectedColl === coll ? 'selected' : ''}`}
                                onClick={() => selectMongoColl(coll)}
                              >
                                <Table2 size={13} />
                                <span>{coll}</span>
                              </button>
                            ))}
                            {mongoSelectedDb && mongoCollections.length === 0 && (
                              <div className="db-browser-empty">No collections</div>
                            )}
                          </div>
                        </div>

                        {/* Schema */}
                        <div className="db-browser-col">
                          <div className="db-browser-header">
                            Schema {mongoSelectedColl && `(${mongoSchema.length} fields)`}
                          </div>
                          <div className="db-browser-list">
                            {mongoSchema.map((field) => (
                              <div key={field.name} className="db-schema-item">
                                <Code size={11} />
                                <span className="db-schema-name">{field.name}</span>
                                <span className="db-schema-type">{field.types.join(' | ')}</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Query Editor */}
                    {mongoSelectedColl && (
                      <div className="db-section">
                        <h3 className="db-section-title">
                          <Search size={16} /> Query
                          <span className="db-query-target">
                            {mongoSelectedDb}.{mongoSelectedColl}
                          </span>
                        </h3>
                        <div className="db-query-editor">
                          <label className="db-label">Filter (JSON)</label>
                          <textarea
                            className="db-textarea"
                            value={mongoQuery}
                            onChange={(e) => setMongoQuery(e.target.value)}
                            rows={3}
                            placeholder='{"field": "value"}'
                          />
                          <div className="db-query-controls">
                            <div className="db-limit-row">
                              <label className="db-label">Limit:</label>
                              <input
                                type="number"
                                className="db-input db-input-sm"
                                value={mongoLimit}
                                onChange={(e) => setMongoLimit(Number(e.target.value))}
                                min={1}
                                max={1000}
                              />
                            </div>
                            <button className="db-run-btn" onClick={runMongoQuery} disabled={mongoRunning}>
                              {mongoRunning ? (
                                <><Loader2 size={14} className="db-spin" /> Running...</>
                              ) : (
                                <><Play size={14} /> Run Query</>
                              )}
                            </button>
                          </div>
                        </div>
                      </div>
                    )}

                    {/* MongoDB Results */}
                    {mongoResult && (
                      <div className="db-section">
                        <h3 className="db-section-title">
                          <Table2 size={16} /> Results
                          {mongoResult.success && (
                            <span className="db-result-meta">
                              {mongoResult.count} docs • {mongoResult.duration_ms}ms
                            </span>
                          )}
                        </h3>
                        {!mongoResult.success ? (
                          <div className="db-error-box">
                            <AlertTriangle size={14} />
                            {mongoResult.error}
                          </div>
                        ) : mongoResult.documents && mongoResult.documents.length > 0 ? (
                          <div className="db-results-table-wrap">
                            <table className="db-results-table">
                              <thead>
                                <tr>
                                  {Object.keys(mongoResult.documents[0]).map((k) => (
                                    <th key={k}>{k}</th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {mongoResult.documents.map((doc, i) => (
                                  <tr key={i}>
                                    {Object.values(doc).map((v, j) => (
                                      <td key={j}>
                                        {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}
                                      </td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : (
                          <div className="db-empty-result">No documents found</div>
                        )}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {/* ═══════════════════════════ SQL Tab ═══════════════════════════ */}
            {activeTab === 'sql' && (
              <div className="db-panel">
                {/* SQL Connection Info */}
                <div className="db-section">
                  <h3 className="db-section-title">
                    <Server size={16} /> Connection
                  </h3>
                  <div className="db-connection-info">
                    <div className="landing-db-card" style={{ marginBottom: 0 }}>
                      <div className="landing-db-header">
                        <div className="landing-db-icon sql">
                          <BarChart3 size={18} />
                        </div>
                        <div className="landing-db-name">
                          <span>{sources.find(s => s.id === sqlSource)?.name || 'Data Source'}</span>
                          <span className="landing-db-type">{sqlSource === 'local' ? 'data/eurekax.db (read-only/governed)' : 'Data Catalog Source'}</span>
                        </div>
                        <span className={`landing-db-badge ${sqlStatus === 'connected' ? 'connected' : 'disconnected'}`}>
                          {sqlStatus === 'connected' ? (
                            <><CheckCircle2 size={12} /> Connected</>
                          ) : sqlStatus === 'error' ? (
                            <><XCircle size={12} /> Unavailable</>
                          ) : (
                            <><Clock size={12} /> Checking...</>
                          )}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>

                {/* SQL Table Browser */}
                <div className="db-section">
                    <h3 className="db-section-title">
                      <FolderOpen size={16} /> Table Browser
                    </h3>
                    <div className="db-browser" style={{ gridTemplateColumns: '1fr 1fr' }}>
                      <div className="db-browser-col">
                        <div className="db-browser-header">Tables ({sqlTables.length})</div>
                        <div className="db-browser-list">
                          {sqlTables.map((t) => (
                            <button
                              key={t}
                              className={`db-browser-item ${sqlSelectedTable === t ? 'selected' : ''}`}
                              onClick={() => selectSqlTable(t)}
                            >
                              <Table2 size={13} />
                              <span>{t}</span>
                              {sqlSelectedTable === t ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            </button>
                          ))}
                        </div>
                      </div>
                      <div className="db-browser-col">
                        <div className="db-browser-header">
                          Schema {sqlSelectedTable && `(${sqlSchema.length} columns)`}
                        </div>
                        <div className="db-browser-list">
                          {sqlSchema.map((col) => (
                            <div key={col.name} className="db-schema-item">
                              <Code size={11} />
                              <span className="db-schema-name">{col.name}</span>
                              <span className="db-schema-type">{col.type}</span>
                            </div>
                          ))}
                          {sqlSelectedTable && sqlSchema.length === 0 && (
                            <div className="db-browser-empty">No columns found</div>
                          )}
                          {!sqlSelectedTable && (
                            <div className="db-browser-empty">Select a table to view schema</div>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>

                {/* SQL Query Editor */}
                <div className="db-section">
                  <h3 className="db-section-title">
                    <Code size={16} /> Query Editor
                  </h3>
                  <div className="db-query-editor">
                    {/* Ask AI */}
                    <div style={{ display: 'flex', gap: '8px', marginBottom: '16px' }}>
                      <input 
                        type="text" 
                        placeholder="Ask AI to generate a query (e.g., 'Show me all records from users')" 
                        value={aiPrompt} 
                        onChange={e => setAiPrompt(e.target.value)} 
                        onKeyDown={e => { if (e.key === 'Enter') generateSql(); }}
                        style={{ flex: 1, padding: '10px 14px', borderRadius: '8px', border: '1px solid var(--border)', background: 'var(--bg-2)', color: 'var(--text-1)' }}
                      />
                      <button 
                        className="db-run-btn" 
                        onClick={generateSql} 
                        disabled={generatingSql || !aiPrompt.trim()}
                        style={{ background: 'var(--primary)', padding: '0 16px', border: 'none' }}
                      >
                        {generatingSql ? <Loader2 size={14} className="db-spin" /> : <><Sparkles size={14} /> Generate SQL</>}
                      </button>
                    </div>

                    <textarea
                      className="db-textarea db-sql-textarea"
                      value={sqlQuery}
                      onChange={(e) => setSqlQuery(e.target.value)}
                      rows={5}
                      placeholder="SELECT * FROM users LIMIT 10;"
                      spellCheck={false}
                    />
                    <div className="db-query-controls">
                      <div className="db-source-row">
                        <label className="db-label">Source:</label>
                        <select
                          className="db-select"
                          value={sqlSource}
                          onChange={(e) => setSqlSource(e.target.value)}
                        >
                          {sources.map(s => (
                            <option key={s.id} value={s.id}>{s.name}</option>
                          ))}
                        </select>
                      </div>
                      <div style={{ display: 'flex', gap: 8 }}>
                        <button
                          className="db-history-btn"
                          onClick={() => setShowHistory(!showHistory)}
                        >
                          <Clock size={14} />
                          History
                        </button>
                        <button className="db-run-btn" onClick={runSqlQuery} disabled={sqlRunning}>
                          {sqlRunning ? (
                            <><Loader2 size={14} className="db-spin" /> Running...</>
                          ) : (
                            <><Play size={14} /> Run Query</>
                          )}
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                {/* SQL History */}
                {showHistory && (
                  <div className="db-section">
                    <h3 className="db-section-title">
                      <Clock size={16} /> Query History
                    </h3>
                    <div className="db-history-list">
                      {sqlHistory.length === 0 ? (
                        <div className="db-empty-result">No query history</div>
                      ) : (
                        sqlHistory.map((h) => (
                          <div key={h.id} className="db-history-item">
                            <div className="db-history-status">
                              {h.status === 'success' ? (
                                <CheckCircle2 size={12} style={{ color: 'var(--green)' }} />
                              ) : (
                                <XCircle size={12} style={{ color: 'var(--red)' }} />
                              )}
                            </div>
                            <div className="db-history-info">
                              <code className="db-history-query">{h.query_text}</code>
                              <span className="db-history-meta">
                                {h.row_count !== null && `${h.row_count} rows • `}
                                {h.duration_ms !== null && `${h.duration_ms}ms • `}
                                {h.source_name}
                              </span>
                            </div>
                            <button
                              className="db-history-use"
                              onClick={() => { setSqlQuery(h.query_text); setShowHistory(false); }}
                              title="Use this query"
                            >
                              <Copy size={12} />
                            </button>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                )}

                {/* SQL Results */}
                {sqlResult && (
                  <div className="db-section">
                    <h3 className="db-section-title">
                      <Table2 size={16} /> Results
                      {sqlResult.success && (
                        <span className="db-result-meta">
                          {sqlResult.row_count} rows • {sqlResult.duration_ms}ms
                          {sqlResult.truncated && ' (truncated)'}
                        </span>
                      )}
                    </h3>
                    {!sqlResult.success ? (
                      <div className="db-error-box">
                        <AlertTriangle size={14} />
                        {sqlResult.error}
                      </div>
                    ) : sqlResult.rows && sqlResult.rows.length > 0 ? (
                      <div className="db-results-table-wrap">
                        <table className="db-results-table">
                          <thead>
                            <tr>
                              {(sqlResult.columns || []).map((col) => (
                                <th key={col}>{col}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {sqlResult.rows.map((row, i) => (
                              <tr key={i}>
                                {(sqlResult.columns || []).map((col) => (
                                  <td key={col}>
                                    {typeof row[col] === 'object'
                                      ? JSON.stringify(row[col])
                                      : String(row[col] ?? '')}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <div className="db-empty-result">
                        Query executed successfully — {sqlResult.row_count || 0} rows affected
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </main>
      </div>
    </AuthGuard>
  );
}
