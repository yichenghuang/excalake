import React, { useState, useEffect, useRef, lazy, Suspense } from 'react';
import { useTranslation } from 'react-i18next';

// Symmetrically dynamically import the heavy AG Grid component for lazy-loading / bundle splitting
const VirtualTable = lazy(() => import('./VirtualTable'));

import { fetchStorageNamespaces, fetchDatabases, fetchSchemas } from '../services/api';
import { submitStatement, cancelTask, useTaskPolling, deleteTask } from '../services/tasks';
import { useDatabaseSession } from '../context/DatabaseSessionContext';

interface Message {
  id: string;
  sender: 'user' | 'system';
  message: string;
  sql?: string;
  status?: 'loading' | 'success' | 'error';
  timestamp: string;
  data?: {
    taskId: string;
    meta: { name: string; type: string }[];
    rowCount: number;
    duration_ms?: number;
  };
  chunks?: { url: string }[];
}

// Custom hook to detect window size for responsive layouts
function useWindowSize() {
  const [size, setSize] = useState({
    width: window.innerWidth,
    height: window.innerHeight,
  });

  useEffect(() => {
    const handleResize = () => {
      setSize({ width: window.innerWidth, height: window.innerHeight });
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  return size;
}

export const QueryTerminal: React.FC = () => {
  const { t } = useTranslation();
  const [inputSql, setInputSql] = useState('');
  const [namespaces, setNamespaces] = useState<string[]>(['excalake']);
  const [selectedNamespace, setSelectedNamespace] = useState<string>('excalake');
  const [databases, setDatabases] = useState<string[]>(['default']);
  const [selectedDatabase, setSelectedDatabase] = useState<string>('default');
  const [schemas, setSchemas] = useState<string[]>(['public']);
  const [selectedSchema, setSelectedSchema] = useState<string>('public');
  const streamEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const { task, elapsed } = useTaskPolling(activeTaskId);

  const { remoteNamespaces, sessionToken } = useDatabaseSession();

  const matchedNamespace = remoteNamespaces.find(
    (ns) => ns.name.toLowerCase().trim() === selectedNamespace.toLowerCase().trim()
  );
  const isOracle = matchedNamespace && matchedNamespace.type.toLowerCase().trim() === 'oracle';
  const is3TierCatalog = matchedNamespace && ['mysql', 'sqlite'].includes(matchedNamespace.type.toLowerCase().trim());

  // Auto-synchronize schema name to database name for 3-tier connections
  useEffect(() => {
    if (is3TierCatalog && selectedDatabase && selectedSchema !== selectedDatabase) {
      setSelectedSchema(selectedDatabase);
    }
  }, [selectedDatabase, is3TierCatalog]);

  // Dynamically update window.__sessionToken when selectedNamespace changes in the SQL Worksheet
  useEffect(() => {
    const activeNamespace = (selectedNamespace || '').toLowerCase().trim();
    const matched = remoteNamespaces.find((ns) => ns.name === activeNamespace);
    if (matched && matched.sessionToken) {
      window.__sessionToken = matched.sessionToken;
    } else {
      window.__sessionToken = sessionToken;
    }
  }, [selectedNamespace, remoteNamespaces, sessionToken]);

  // Responsive state
  const { width } = useWindowSize();
  const isMobile = width < 768;

  const [messages, setMessages] = useState<Message[]>([]);
  const activeTasksRef = useRef<string[]>([]);

  // Cleanup completed backend tasks on window unload or component unmount
  useEffect(() => {
    const handleUnload = (eventType: string) => {
      activeTasksRef.current.forEach((tId) => {
        console.log(`[Lifecycle] Triggered DELETE for task: ${tId} via event:${eventType}`);
        deleteTask(tId, { keepalive: true }).catch(() => {});
      });
    };

    const onBeforeUnload = () => handleUnload('beforeunload');
    const onVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        handleUnload('visibilitychange');
      }
    };

    window.addEventListener('beforeunload', onBeforeUnload);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.removeEventListener('beforeunload', onBeforeUnload);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      handleUnload('unmount');
    };
  }, []);

  // Chat-like auto-scroll: smoothly scroll to bottom when queries are submitted or results complete
  useEffect(() => {
    const timer = setTimeout(() => {
      streamEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }, 150);
    return () => clearTimeout(timer);
  }, [messages, activeTaskId]);

  // Auto-resize textarea from 1 line initially up to 7 lines max (Gemini style)
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const singleLineHeight = 22;
    const maxHeight = 22 * 7; // ~154px (7 lines)
    const nextHeight = Math.min(Math.max(el.scrollHeight, singleLineHeight), maxHeight);
    el.style.height = `${nextHeight}px`;
    el.style.overflowY = el.scrollHeight > maxHeight ? 'auto' : 'hidden';
  }, [inputSql]);

  // Load and listen for selected queries from Query History
  useEffect(() => {
    const checkSelectedQuery = () => {
      const sql = localStorage.getItem('excalake_selected_query');
      if (sql) {
        setInputSql(sql);
        localStorage.removeItem('excalake_selected_query');
      }
    };
    checkSelectedQuery();
    
    window.addEventListener('excalake_query_selected', checkSelectedQuery);
    return () => {
      window.removeEventListener('excalake_query_selected', checkSelectedQuery);
    };
  }, []);

  // Load Namespaces
  useEffect(() => {
    let active = true;
    const loadNamespaces = async () => {
      try {
        const list = await fetchStorageNamespaces();
        if (active && list.length > 0) {
          setNamespaces(list);
          setSelectedNamespace(list.includes('excalake') ? 'excalake' : list[0]);
        }
      } catch (err) {
        console.warn('Failed to fetch storage namespaces:', err);
      }
    };
    loadNamespaces();
    return () => {
      active = false;
    };
  }, []);

  // Load Databases
  useEffect(() => {
    let active = true;
    const loadDatabases = async () => {
      try {
        const list = await fetchDatabases(selectedNamespace);
        if (active) {
          setDatabases(list);
          setSelectedDatabase((prev) => {
            if (list.includes(prev)) return prev;
            return list.length > 0 ? list[0] : '';
          });
        }
      } catch (err) {
        if (active) {
          setDatabases([]);
          setSelectedDatabase('');
        }
      }
    };
    loadDatabases();
    return () => {
      active = false;
    };
  }, [selectedNamespace]);

  // Load Schemas
  useEffect(() => {
    let active = true;
    const isIcebergCatalog = !remoteNamespaces.some(
      (ns) => ns.name.toLowerCase().trim() === selectedNamespace.toLowerCase().trim()
    );
    if (!selectedNamespace || !selectedDatabase || (!isIcebergCatalog && selectedDatabase === 'default')) {
      setSchemas([]);
      setSelectedSchema('');
      return;
    }

    if (is3TierCatalog) {
      setSchemas([selectedDatabase]);
      setSelectedSchema(selectedDatabase);
      return;
    }

    const loadSchemasList = async () => {
      try {
        const list = await fetchSchemas(selectedNamespace, selectedDatabase);
        if (active) {
          setSchemas(list);
          setSelectedSchema((prev) => {
            if (list.includes(prev)) return prev;
            return list.length > 0 ? list[0] : '';
          });
        }
      } catch (err) {
        if (active) {
          setSchemas([]);
          setSelectedSchema('');
        }
      }
    };
    loadSchemasList();
    return () => {
      active = false;
    };
  }, [selectedNamespace, selectedDatabase]);

  // Handle Statement Polling updates
  useEffect(() => {
    if (task) {
      if (['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(task.status)) {
        setMessages((prev) => {
          const list = [...prev];
          const lastIndex = list.map((m) => m.id).lastIndexOf(activeTaskId || '');
          if (lastIndex !== -1) {
            if (task.status === 'SUCCEEDED') {
              list[lastIndex].status = 'success';
              list[lastIndex].message = 'Query compiled and executed successfully.';
              list[lastIndex].data = {
                taskId: task.task_id,
                meta: task.columns || [],
                rowCount: task.row_count || 0,
                duration_ms: task.duration_ms
              };
              list[lastIndex].chunks = task.chunks;
              
              // Symmetrically cache active successfully completed task IDs for later explicit resource cleanup
              activeTasksRef.current.push(task.task_id);
            } else if (task.status === 'CANCELLED') {
              list[lastIndex].status = 'error';
              list[lastIndex].message = 'Query execution was cancelled.';
            } else {
              list[lastIndex].status = 'error';
              list[lastIndex].message = task.error || 'Query compilation / execution failed.';
            }
          }
          return list;
        });
        setActiveTaskId(null);
      }
    }
  }, [task]);

  const fallbackCopyTextToClipboard = (text: string) => {
    const textArea = document.createElement('textarea');
    textArea.value = text;
    textArea.style.position = 'fixed';
    textArea.style.left = '-999999px';
    textArea.style.top = '-999999px';
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    try {
      document.execCommand('copy');
    } catch (err) {
      console.error('Fallback copy failed', err);
    }
    document.body.removeChild(textArea);
  };

  const handleCopySql = (sql: string) => {
    if (!sql) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(sql).catch(() => {
        fallbackCopyTextToClipboard(sql);
      });
    } else {
      fallbackCopyTextToClipboard(sql);
    }
  };

  const handleCloseResultCard = async (msgId: string, taskId: string) => {
    console.log(`[Lifecycle] Triggered DELETE for task: ${taskId} via event:closeCard`);
    
    // Symmetrically release the single clicked result card task resources on the backend
    deleteTask(taskId).catch((err) => console.error("Failed to delete task on card close:", err));

    activeTasksRef.current = activeTasksRef.current.filter((id) => id !== taskId);

    // Filter out the closed message card from the active UI message stream
    setMessages((prev) => prev.filter((m) => m.id !== msgId));
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const query = inputSql.trim();
    if (!query) return;

    // Symmetrically release all previous task resources on the backend before running a new statement
    activeTasksRef.current.forEach((tId) => {
      console.log(`[Lifecycle] Triggered DELETE for task: ${tId} via event:newQuery`);
      deleteTask(tId).catch((err) => console.error("Failed to release old task:", err));
    });
    activeTasksRef.current = [];

    // Dispatch event to dynamically append to Query History sidebar list
    window.dispatchEvent(new CustomEvent('excalake_query_run', { detail: { sql: query } }));

    setInputSql('');

    try {
      // 1. Submit statement first to retrieve the actual, real backend-assigned task ID
      const res = await submitStatement(query, selectedNamespace, selectedDatabase, selectedSchema);
      const real_task_id = res.task_id;

      // 2. Append user cards using the real task ID as the reference key
      setMessages((prev) => [
        ...prev,
        {
          id: real_task_id,
          sender: 'user',
          message: 'Dispatched analytical query statement.',
          sql: query,
          timestamp: new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' }).format(new Date()),
        },
        {
          id: real_task_id,
          sender: 'system',
          status: 'loading',
          message: 'Compiling query statement...',
          timestamp: new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' }).format(new Date()),
        },
      ]);

      setActiveTaskId(real_task_id);
    } catch (err: any) {
      // If submission fails before a task ID is assigned, append an error card with a timestamp key
      const fail_id = `fail_${Date.now()}`;
      setMessages((prev) => [
        ...prev,
        {
          id: fail_id,
          sender: 'user',
          message: 'Dispatched analytical query statement.',
          sql: query,
          timestamp: new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' }).format(new Date()),
        },
        {
          id: fail_id,
          sender: 'system',
          status: 'error',
          message: err.message || 'An error occurred during query submission.',
          timestamp: new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' }).format(new Date()),
        },
      ]);
      setActiveTaskId(null);
    }
  };

  const handleCancel = async () => {
    if (activeTaskId) {
      try {
        await cancelTask(activeTaskId);
      } catch (err) {
        console.error('Cancel failed:', err);
      }
    }
  };

  const responsiveFormStyle: React.CSSProperties = {
    position: 'sticky',
    bottom: 0,
    zIndex: 30,
    backgroundColor: 'transparent',
    border: 'none',
    boxShadow: 'none',
    display: 'flex',
    justifyContent: 'center',
    alignItems: 'center',
    padding: isMobile ? '8px 12px 14px 12px' : '10px 24px 20px 24px',
    width: '100%',
    boxSizing: 'border-box',
    pointerEvents: 'none',
  };

  return (
    <div style={styles.container}>
      {/* Worksheet Header Menu */}
      <div style={styles.header}>
        <div style={styles.namespaceArea}>
          <div style={styles.selectorGroup}>
            <span style={styles.nsLabel}>{t('catalog.catalog')}:</span>
            <select
              value={selectedNamespace}
              onChange={(e) => setSelectedNamespace(e.target.value)}
              style={styles.nsSelect}
              disabled={!!activeTaskId}
            >
              {namespaces.map((ns) => (
                <option key={ns} value={ns}>
                  {ns}
                </option>
              ))}
            </select>
          </div>

          <div style={styles.selectorGroup}>
            <span style={styles.nsLabel}>{isOracle ? 'Service:' : 'Database:'}</span>
            <select
              value={selectedDatabase}
              onChange={(e) => setSelectedDatabase(e.target.value)}
              style={styles.nsSelect}
              disabled={!!activeTaskId || databases.length === 0}
            >
              {databases.map((db) => (
                <option key={db} value={db}>
                  {db}
                </option>
              ))}
            </select>
          </div>

          {!is3TierCatalog && (
            <div style={styles.selectorGroup}>
              <span style={styles.nsLabel}>{isOracle ? 'Owner:' : 'Schema:'}</span>
              <select
                value={selectedSchema}
                onChange={(e) => setSelectedSchema(e.target.value)}
                style={styles.nsSelect}
                disabled={!!activeTaskId || schemas.length === 0}
              >
                {schemas.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </div>

      <div style={styles.messageStream}>
        {messages.map((msg) => (
          <div key={msg.id} style={styles.logRow}>
            {msg.sql && (
              <div style={styles.userSqlWrapper}>
                <div style={styles.sqlCodeBlock}>
                  <pre style={styles.preCode}>{msg.sql}</pre>
                </div>
                {/* Symmetrically position action icon row underneath the user SQL speech bubble */}
                <div style={styles.userSqlActionBar}>
                  <button
                    onClick={() => handleCopySql(msg.sql!)}
                    style={styles.copyIconBtnOutside}
                    title="Copy SQL"
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                    </svg>
                  </button>
                </div>
              </div>
            )}

            {msg.status === 'loading' && (
              <div style={styles.loadingIndicator}>
                <span style={styles.spinner}>◆</span> Evaluating SQL AST and running DuckDB execution...
              </div>
            )}

            {msg.status === 'error' && (
              <div style={styles.errorBox}>
                <span style={styles.errorTitle}>{t('query.errorHeader')}</span>
                <pre style={styles.errorText}>{msg.message}</pre>
              </div>
            )}

            {msg.status === 'success' && !msg.data && !msg.chunks && (
              <div style={styles.systemMessage}>
                <p style={styles.messageText}>{msg.message}</p>
              </div>
            )}

            {msg.status === 'success' && msg.data && (
              <div style={tableStyles.resultsContainer}>
                <div style={tableStyles.resultsHeaderRow}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <span style={tableStyles.resultsTitle}>Results</span>
                    <span style={tableStyles.resultsMetadata}>
                      {msg.data.rowCount.toLocaleString()} {msg.data.rowCount === 1 ? 'row' : 'rows'}
                      {msg.data?.duration_ms !== undefined ? ` · ${msg.data.duration_ms} ms` : ''}
                    </span>
                  </div>
                  <button
                    onClick={() => msg.data?.taskId && handleCloseResultCard(msg.id, msg.data.taskId)}
                    style={{
                      border: 'none',
                      backgroundColor: 'transparent',
                      color: '#94A3B8',
                      cursor: 'pointer',
                      fontSize: '12px',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      padding: '4px 6px',
                      borderRadius: '4px',
                      transition: 'all 150ms ease',
                    }}
                    title="Close and release result"
                  >
                    ✕
                  </button>
                </div>
                <div style={tableStyles.tableContainer}>
                  <Suspense fallback={
                    <div style={{
                      minHeight: '120px',
                      padding: '24px',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      backgroundColor: '#F8FAFC',
                      borderRadius: '8px',
                      color: '#64748B',
                      fontSize: '13px',
                      boxSizing: 'border-box'
                    }}>
                      Loading Snowflake-style Results Grid...
                    </div>
                  }>
                    <VirtualTable taskId={msg.data.taskId} meta={msg.data.meta} rowCount={msg.data.rowCount} />
                  </Suspense>
                </div>
              </div>
            )}

            {msg.status === 'success' && msg.chunks && (
              <div style={styles.systemMessage}>
                <p style={styles.messageText}>
                  Query results size exceeded memory limit. Compiled data written directly to downloadable Parquet chunk.
                </p>
                <div style={{ marginTop: '10px' }}>
                  <a
                    href={msg.chunks[0].url}
                    download
                    style={{
                      backgroundColor: '#2563EB',
                      color: '#FFFFFF',
                      fontSize: '12px',
                      fontWeight: 600,
                      padding: '8px 14px',
                      borderRadius: '6px',
                      textDecoration: 'none',
                    }}
                  >
                    Download Parquet Chunk (ZSTD)
                  </a>
                </div>
              </div>
            )}
          </div>
        ))}
        <div ref={streamEndRef} style={{ height: '140px', width: '100%', flexShrink: 0 }} />
      </div>

      {/* Task Polling Overlay */}
      {activeTaskId && (
        <div style={styles.loadingOverlay}>
          <div style={styles.loadingOverlayContent}>
            <div style={styles.loadingPulse}></div>
            <span style={styles.timerText}>{t('common.loading')} {t('transfer.seconds', { count: elapsed })}</span>
            <button onClick={handleCancel} style={styles.cancelBtn}>{t('common.cancel')}</button>
          </div>
        </div>
      )}

      {/* Editor & Action Button Area */}
      <form onSubmit={handleSend} style={responsiveFormStyle}>
        <div style={styles.editorWrapper}>
          <textarea
            ref={textareaRef}
            value={inputSql}
            onChange={(e) => setInputSql(e.target.value)}
            placeholder="SELECT * FROM products LIMIT 10;"
            rows={1}
            required
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                handleSend(e);
              }
            }}
            style={styles.inputArea}
            disabled={!!activeTaskId}
          />
          <button
            type="submit"
            disabled={!!activeTaskId}
            style={!!activeTaskId ? styles.sendBtnDisabled : styles.sendBtn}
          >
            {t('query.runBtn')}
          </button>
        </div>
      </form>
    </div>
  );
};

// Muted, Minimal, Pure-Light themed CSS Spacing and Alignment tokens
const styles: { [key: string]: React.CSSProperties } = {
  container: {
    backgroundColor: '#F8FAFC',
    boxSizing: 'border-box',
    width: '100%',
    height: '100%',
    display: 'flex',
    flexDirection: 'column',
    position: 'relative',
    overflow: 'hidden',
  },
  header: {
    position: 'sticky',
    top: 0,
    zIndex: 10,
    borderBottom: '1px solid #E2E8F0',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.04)',
    padding: '12px 24px',
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    flexWrap: 'wrap',
    backgroundColor: '#F8FAFC', // solid background matching page background
    boxSizing: 'border-box',
    flexShrink: 0,
  },
  subtitle: {
    margin: 0,
    fontSize: '13.5px',
    color: '#64748B',
  },
  namespaceArea: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    flexWrap: 'wrap',
    boxSizing: 'border-box',
  },
  selectorGroup: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
  },
  nsLabel: {
    fontSize: '11.5px',
    fontWeight: 500,
    color: '#64748B',
  },
  nsSelect: {
    height: '32px',
    padding: '0 10px',
    fontSize: '12.5px',
    borderRadius: '8px', // consistent 8px corners
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#111827',
    outline: 'none',
    fontFamily: 'inherit',
    fontWeight: 500,
    transition: 'all 150ms ease',
  },
  // Status Badge capsule redesign (neutral light teal/green)
  badge: {
    backgroundColor: '#DCFCE7',
    color: '#166534',
    fontSize: '11.5px',
    fontWeight: 600,
    padding: '5px 12px',
    borderRadius: '999px', // fully capsule
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
    boxSizing: 'border-box',
  },
  badgeDot: {
    color: '#10B981',
    fontSize: '10px',
  },
  messageStream: {
    flex: 1,
    padding: '16px 24px',
    overflowY: 'auto',
    overflowX: 'hidden',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    backgroundColor: 'transparent',
    boxSizing: 'border-box',
    minHeight: 0,
  },
  logRow: {
    display: 'flex',
    flexDirection: 'column',
    borderBottom: 'none',
    paddingBottom: '4px',
    boxSizing: 'border-box',
  },
  logHeader: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: '6px',
    fontSize: '12px',
  },
  senderUser: {
    fontWeight: 600,
    color: '#2563EB', // vibrant action blue
    letterSpacing: '0.1px',
  },
  senderSystem: {
    fontWeight: 600,
    color: '#475569',
    letterSpacing: '0.1px',
  },
  timestamp: {
    color: '#94A3B8',
    fontSize: '10px',
  },
  userSqlWrapper: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'flex-end',
    width: '100%',
    marginBottom: '2px',
  },
  userSqlActionBar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'flex-end',
    gap: '4px',
    marginTop: '2px',
    paddingRight: '4px',
  },
  copyIconBtnOutside: {
    border: 'none',
    backgroundColor: 'transparent',
    color: '#94A3B8',
    cursor: 'pointer',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '4px',
    borderRadius: '4px',
    transition: 'all 150ms ease',
    outline: 'none',
  },
  // Light-themed SQL Code Block user message bubble (ChatGPT style)
  sqlCodeBlock: {
    backgroundColor: '#F1F5F9', // subtle ChatGPT-style light gray user bubble
    borderRadius: '16px 16px 4px 16px', // right-aligned speech bubble corners
    padding: '10px 16px',
    maxWidth: '85%',
    boxSizing: 'border-box',
    border: 'none',
  },
  preCode: {
    margin: 0,
    fontFamily: 'SFMono-Regular, Consolas, Liberation Mono, Menlo, monospace',
    fontSize: '13px',
    color: '#0F172A', // dark high-contrast text
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-word',
    width: '100%',
  },
  loadingIndicator: {
    color: '#2563EB',
    fontSize: '13px',
    fontWeight: 600,
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '5px 0',
  },
  spinner: {
    fontSize: '14px',
    fontWeight: 'bold',
  },
  errorBox: {
    backgroundColor: '#FEF2F2',
    border: '1px solid #FEE2E2',
    borderRadius: '8px',
    padding: '14px 18px',
    marginTop: '5px',
    color: '#991B1B',
    boxSizing: 'border-box',
  },
  errorTitle: {
    fontSize: '12px',
    fontWeight: 700,
    display: 'block',
    marginBottom: '6px',
  },
  errorText: {
    margin: 0,
    fontFamily: 'monospace',
    fontSize: '12px',
    whiteSpace: 'pre-wrap',
  },
  systemMessage: {
    padding: '4px 0',
  },
  messageText: {
    margin: 0,
    fontSize: '13.5px',
    color: '#475569',
    lineHeight: '1.5',
  },
  tableContainer: {
    marginTop: '8px',
    boxSizing: 'border-box',
    width: '100%',
  },
  inputForm: {
    borderTop: 'none',
    display: 'flex',
    alignItems: 'flex-start',
    backgroundColor: 'transparent',
    boxSizing: 'border-box',
    width: '100%',
  },
  editorWrapper: {
    display: 'flex',
    alignItems: 'flex-end',
    backgroundColor: '#FFFFFF',
    border: '1px solid #CBD5E1',
    borderRadius: '26px',
    boxShadow: '0 4px 20px rgba(0, 0, 0, 0.08), 0 1px 4px rgba(0, 0, 0, 0.04)',
    padding: '7px 10px 7px 20px',
    boxSizing: 'border-box',
    width: '100%',
    maxWidth: '860px',
    gap: '12px',
    pointerEvents: 'auto',
    transition: 'border-color 150ms ease, box-shadow 150ms ease',
  },
  inputArea: {
    flex: 1,
    padding: '6px 0',
    backgroundColor: 'transparent',
    border: 'none',
    color: '#0F172A',
    fontSize: '13.5px',
    fontFamily: 'SFMono-Regular, Consolas, Liberation Mono, Menlo, monospace',
    outline: 'none',
    resize: 'none',
    lineHeight: '22px',
    boxSizing: 'border-box',
    height: '22px',
    maxHeight: '154px',
    overflowY: 'hidden',
  },
  // Flat Primary Button
  sendBtn: {
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    border: 'none',
    height: '34px',
    padding: '0 18px',
    borderRadius: '18px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'all 150ms ease',
    boxSizing: 'border-box',
    whiteSpace: 'nowrap',
    flexShrink: 0,
    marginBottom: '1px',
  },
  sendBtnDisabled: {
    backgroundColor: '#E2E8F0',
    color: '#94A3B8',
    border: 'none',
    height: '34px',
    padding: '0 18px',
    borderRadius: '18px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'not-allowed',
    boxSizing: 'border-box',
    whiteSpace: 'nowrap',
    flexShrink: 0,
    marginBottom: '1px',
  },
  loadingOverlay: {
    position: 'fixed',
    bottom: '90px',
    left: '50%',
    transform: 'translateX(-50%)',
    backgroundColor: 'rgba(255, 255, 255, 0.95)',
    backdropFilter: 'blur(8px)',
    padding: '12px 24px',
    borderRadius: '30px',
    border: '1px solid #E2E8F0',
    boxShadow: '0 4px 12px rgba(0,0,0,0.05)',
    zIndex: 40,
    boxSizing: 'border-box',
  },
  loadingOverlayContent: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    boxSizing: 'border-box',
  },
  loadingPulse: {
    width: '12px',
    height: '12px',
    backgroundColor: '#2563EB',
    borderRadius: '50%',
  },
  timerText: {
    fontFamily: 'monospace',
    fontWeight: 600,
    color: '#111827',
    fontSize: '13.5px',
  },
  cancelBtn: {
    backgroundColor: '#DC2626',
    color: '#FFFFFF',
    border: 'none',
    padding: '6px 14px',
    borderRadius: '16px',
    fontSize: '12px',
    fontWeight: 600,
    cursor: 'pointer',
    boxSizing: 'border-box',
  },
};

const tableStyles: { [key: string]: React.CSSProperties } = {
  wrapper: {
    border: 'none',
    backgroundColor: '#FFFFFF',
    maxWidth: '100%',
    boxSizing: 'border-box',
  },
  scrollContainer: {
    overflowX: 'auto',
    boxSizing: 'border-box',
  },
  table: {
    width: '100%',
    borderCollapse: 'collapse',
    textAlign: 'left',
    fontSize: '13px',
  },
  th: {
    backgroundColor: '#F8FAFC',
    color: '#475569',
    position: 'sticky',
    top: 0,
    zIndex: 1,
    padding: '6px 10px',
    borderBottom: '2px solid #E2E8F0',
  },
  thHeader: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
  },
  thName: {
    fontWeight: 600,
    color: '#111827',
  },
  thType: {
    fontSize: '9.5px',
    fontWeight: 700,
    color: '#2563EB', // blue types
    fontFamily: 'monospace',
  },
  trOdd: {
    backgroundColor: '#FFFFFF',
  },
  trEven: {
    backgroundColor: '#F8FAFC',
  },
  resultsContainer: {
    display: 'flex',
    flexDirection: 'column',
    marginTop: '4px', // Minimal vertical gap to the SQL query block
    boxSizing: 'border-box',
    width: '100%',
  },
  resultsHeaderRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '2px 0 4px 0', // Compact header row padding
    boxSizing: 'border-box',
  },
  resultsFooterRow: {
    display: 'flex',
    alignItems: 'center',
    marginTop: '8px',
  },
  resultsTitle: {
    fontSize: '12.5px',
    fontWeight: 600,
    color: '#334155',
  },
  resultsMetadata: {
    fontSize: '10.5px',
    fontWeight: 500,
    color: '#94A3B8',
  },
  td: {
    padding: '6px 10px',
    borderBottom: '1px solid #E2E8F0',
    color: '#334155',
    whiteSpace: 'nowrap',
    fontFamily: 'monospace',
    fontSize: '12.5px',
  },
  emptyTd: {
    padding: '20px',
    textAlign: 'center',
    color: '#94A3B8',
  },
  nullVal: {
    color: '#cbd5e1',
    fontStyle: 'italic',
    fontWeight: 500,
  },
  paginationArea: {
    borderTop: '1px solid #E2E8F0',
    padding: '10px 16px',
    backgroundColor: '#F8FAFC',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    boxSizing: 'border-box',
  },
  summary: {
    fontSize: '12px',
    color: '#475569',
    fontWeight: 500,
  },
  buttons: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  pageBtn: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px', // consistent 8px corners
    padding: '5px 12px',
    fontSize: '11.5px',
    fontWeight: 600,
    color: '#475569',
    cursor: 'pointer',
    transition: 'all 150ms ease',
  },
  pageBtnDisabled: {
    backgroundColor: '#F1F5F9',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '5px 12px',
    fontSize: '11.5px',
    color: '#94A3B8',
    cursor: 'not-allowed',
  },
  pageLabel: {
    fontSize: '11px',
    fontWeight: 700,
    color: '#111827',
    fontFamily: 'monospace',
  },
};

export default QueryTerminal;
