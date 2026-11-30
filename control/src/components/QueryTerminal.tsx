import React, { useState, useEffect, useRef, lazy, Suspense } from 'react';
import { useTranslation } from 'react-i18next';

// Symmetrically dynamically import the heavy AG Grid component for lazy-loading / bundle splitting
const VirtualTable = lazy(() => import('./VirtualTable'));

import { fetchStorageNamespaces, fetchDatabases, fetchSchemas, fetchTablesWithCache, fetchSchemaWithCache, fetchAppStorages } from '../services/api';
import { submitStatement, cancelTask, useTaskPolling, submitJob, getTaskStatus } from '../services/tasks';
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

  const { remoteNamespaces, sessionToken, triggerCatalogRefresh } = useDatabaseSession();

  // Save Query Result as Iceberg Table Modal State
  const [isSaveModalOpen, setIsSaveModalOpen] = useState(false);
  const [saveSourceTaskId, setSaveSourceTaskId] = useState('');
  const [saveTargetCatalog, setSaveTargetCatalog] = useState('excalake');
  const [saveTargetStorage, setSaveTargetStorage] = useState('');
  const [saveTargetDatabase, setSaveTargetDatabase] = useState('default');
  const [saveTargetSchema, setSaveTargetSchema] = useState('public');
  const [saveTargetTableName, setSaveTargetTableName] = useState('');
  const [saveTargetMode, setSaveTargetMode] = useState<'overwrite' | 'append'>('overwrite');

  const [saveAvailableCatalogs, setSaveAvailableCatalogs] = useState<string[]>([]);
  const [saveAvailableStorages, setSaveAvailableStorages] = useState<string[]>([]);
  const [saveAvailableDatabases, setSaveAvailableDatabases] = useState<string[]>([]);
  const [saveAvailableSchemas, setSaveAvailableSchemas] = useState<string[]>([]);
  const [isSaveLoadingOptions, setIsSaveLoadingOptions] = useState(false);

  const [saveJobTaskId, setSaveJobTaskId] = useState<string | null>(null);
  const [saveJobStatus, setSaveJobStatus] = useState<'idle' | 'submitting' | 'running' | 'success' | 'error'>('idle');
  const [saveJobError, setSaveJobError] = useState<string | null>(null);
  const [saveJobMetrics, setSaveJobMetrics] = useState<{ row_count?: number; duration_ms?: number } | null>(null);

  const handleOpenSaveModal = (taskId: string) => {
    setSaveSourceTaskId(taskId);
    setSaveTargetCatalog(selectedNamespace || 'excalake');
    setSaveTargetDatabase(selectedDatabase || 'default');
    setSaveTargetSchema(selectedSchema || 'public');
    setSaveTargetTableName('');
    setSaveTargetMode('overwrite');
    setSaveJobTaskId(null);
    setSaveJobStatus('idle');
    setSaveJobError(null);
    setSaveJobMetrics(null);
    setIsSaveModalOpen(true);
  };

  // Discover available catalogs when save modal opens
  useEffect(() => {
    if (!isSaveModalOpen) return;
    let active = true;
    const loadCatalogs = async () => {
      try {
        const catList = await fetchStorageNamespaces();
        if (active && Array.isArray(catList) && catList.length > 0) {
          setSaveAvailableCatalogs(catList);
          if (!saveTargetCatalog || !catList.includes(saveTargetCatalog)) {
            setSaveTargetCatalog(catList[0]);
          }
        }
      } catch (err) {
        console.error('Failed to load catalogs for save modal:', err);
      }
    };
    loadCatalogs();
    return () => { active = false; };
  }, [isSaveModalOpen]);

  // Discover storages and databases when saveTargetCatalog changes
  useEffect(() => {
    if (!isSaveModalOpen || !saveTargetCatalog) return;
    let active = true;
    const loadStorageAndDbs = async () => {
      setIsSaveLoadingOptions(true);
      try {
        const [storages, dbs] = await Promise.all([
          fetchAppStorages(saveTargetCatalog).catch(() => []),
          fetchDatabases(saveTargetCatalog).catch(() => ['default']),
        ]);
        if (!active) return;
        setSaveAvailableStorages(storages);
        if (storages.length > 0) {
          setSaveTargetStorage(storages[0]);
        }
        setSaveAvailableDatabases(dbs);
        if (dbs.length > 0) {
          const matchedDb = dbs.includes(saveTargetDatabase) ? saveTargetDatabase : dbs[0];
          setSaveTargetDatabase(matchedDb);
        }
      } finally {
        if (active) setIsSaveLoadingOptions(false);
      }
    };
    loadStorageAndDbs();
    return () => { active = false; };
  }, [isSaveModalOpen, saveTargetCatalog]);

  // Discover schemas when saveTargetDatabase changes
  useEffect(() => {
    if (!isSaveModalOpen || !saveTargetCatalog || !saveTargetDatabase) return;
    let active = true;
    const loadSchemasList = async () => {
      try {
        const schemaList = await fetchSchemas(saveTargetCatalog, saveTargetDatabase);
        if (!active) return;
        setSaveAvailableSchemas(schemaList);
        if (schemaList.length > 0) {
          const matchedSch = schemaList.includes(saveTargetSchema) ? saveTargetSchema : schemaList[0];
          setSaveTargetSchema(matchedSch);
        }
      } catch {
        if (active) setSaveAvailableSchemas(['public']);
      }
    };
    loadSchemasList();
    return () => { active = false; };
  }, [isSaveModalOpen, saveTargetCatalog, saveTargetDatabase]);

  // Submit save job
  const handleSubmitSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!saveTargetTableName.trim()) {
      setSaveJobError('Please enter a table name.');
      return;
    }

    setSaveJobStatus('submitting');
    setSaveJobError(null);

    try {
      const payload = {
        name: `save_result_${saveTargetTableName.trim()}`,
        schedule: 'manual',
        source: {
          type: 'parquet',
          properties: {
            task_id: saveSourceTaskId,
          },
        },
        target: {
          type: 'iceberg',
          catalog: saveTargetCatalog,
          namespace: saveTargetStorage || 's3://sw-warehouse',
          database: saveTargetDatabase,
          schema: saveTargetSchema,
          table_name: saveTargetTableName.trim(),
          mode: saveTargetMode,
          schema_policy: 'expand',
        },
      };

      const res = await submitJob(payload);
      setSaveJobTaskId(res.task_id);
      setSaveJobStatus('running');
    } catch (err: any) {
      setSaveJobStatus('error');
      setSaveJobError(err.message || 'Failed to submit save job.');
    }
  };

  // Poll save job task status
  useEffect(() => {
    if (!saveJobTaskId || saveJobStatus !== 'running') return;
    let isMounted = true;
    const interval = setInterval(async () => {
      try {
        const st = await getTaskStatus(saveJobTaskId);
        if (!isMounted) return;
        if (st.status === 'SUCCEEDED') {
          setSaveJobStatus('success');
          setSaveJobMetrics(st.metrics || { row_count: st.row_count, duration_ms: st.duration_ms });
          clearInterval(interval);
          triggerCatalogRefresh();

          // Refresh left Table Explorer list if current view matches save target
          if (
            selectedNamespace.toLowerCase().trim() === saveTargetCatalog.toLowerCase().trim() &&
            selectedDatabase.toLowerCase().trim() === saveTargetDatabase.toLowerCase().trim() &&
            selectedSchema.toLowerCase().trim() === saveTargetSchema.toLowerCase().trim()
          ) {
            fetchTablesWithCache(saveTargetCatalog, saveTargetDatabase, saveTargetSchema, true)
              .then(setTableList)
              .catch(() => {});
          }
        } else if (st.status === 'FAILED' || st.status === 'CANCELLED') {
          setSaveJobStatus('error');
          setSaveJobError(st.error || 'Failed to save query result to Iceberg table.');
          clearInterval(interval);
        }
      } catch (err: any) {
        if (!isMounted) return;
        setSaveJobStatus('error');
        setSaveJobError(err.message || 'Error checking save task status.');
        clearInterval(interval);
      }
    }, 400);

    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, [
    saveJobTaskId,
    saveJobStatus,
    saveTargetCatalog,
    saveTargetDatabase,
    saveTargetSchema,
    selectedNamespace,
    selectedDatabase,
    selectedSchema,
    triggerCatalogRefresh,
  ]);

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

  // Contextual Data Explorer Sidebar State
  const [panelWidth, setPanelWidth] = useState<number>(() => {
    if (typeof window !== 'undefined') {
      const saved = localStorage.getItem('excalake_query_sidebar_width');
      return saved ? parseInt(saved, 10) : 260;
    }
    return 260;
  });
  const [isPanelCollapsed, setIsPanelCollapsed] = useState<boolean>(false);
  const [isResizing, setIsResizing] = useState<boolean>(false);
  const [tableList, setTableList] = useState<{ name: string; type: string }[]>([]);
  const [tablesLoading, setTablesLoading] = useState<boolean>(false);
  const [tableFilter, setTableFilter] = useState<string>('');
  const [expandedTables, setExpandedTables] = useState<Record<string, boolean>>({});
  const [tableColumns, setTableColumns] = useState<Record<string, Array<{ name: string; type: string; nullable?: boolean }>>>({});
  const [loadingColumns, setLoadingColumns] = useState<Record<string, boolean>>({});
  const [selectedTreeTable, setSelectedTreeTable] = useState<string | null>(null);

  // Drag-to-resize sidebar handler
  const startResizing = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = panelWidth;

    const onMouseMove = (moveEvent: MouseEvent) => {
      const delta = moveEvent.clientX - startX;
      const newWidth = Math.min(Math.max(startWidth + delta, 200), 500);
      setPanelWidth(newWidth);
    };

    const onMouseUp = () => {
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
      setIsResizing(false);
      localStorage.setItem('excalake_query_sidebar_width', panelWidth.toString());
    };

    setIsResizing(true);
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
  };

  // Load Tables for selected schema
  useEffect(() => {
    let active = true;
    if (!selectedNamespace || !selectedDatabase || !selectedSchema) {
      setTableList([]);
      return;
    }

    const loadTables = async () => {
      setTablesLoading(true);
      try {
        const list = await fetchTablesWithCache(selectedNamespace, selectedDatabase, selectedSchema);
        if (active) {
          setTableList(list || []);
        }
      } catch (err) {
        if (active) {
          setTableList([]);
        }
      } finally {
        if (active) {
          setTablesLoading(false);
        }
      }
    };

    loadTables();
    return () => {
      active = false;
    };
  }, [selectedNamespace, selectedDatabase, selectedSchema]);

  // Expand / collapse table in tree and load columns
  const toggleTableExpand = async (tableName: string) => {
    const isCurrentlyExpanded = !!expandedTables[tableName];
    setExpandedTables((prev) => ({ ...prev, [tableName]: !isCurrentlyExpanded }));
    setSelectedTreeTable(tableName);

    if (!isCurrentlyExpanded && !tableColumns[tableName]) {
      setLoadingColumns((prev) => ({ ...prev, [tableName]: true }));
      try {
        const details = await fetchSchemaWithCache(selectedNamespace, selectedDatabase, selectedSchema, tableName);
        setTableColumns((prev) => ({ ...prev, [tableName]: details.schema || [] }));
      } catch (err) {
        setTableColumns((prev) => ({ ...prev, [tableName]: [] }));
      } finally {
        setLoadingColumns((prev) => ({ ...prev, [tableName]: false }));
      }
    }
  };

  // Helper to insert identifier into query editor
  const handleInsertIntoSql = (text: string) => {
    setInputSql((prev) => {
      if (!prev) return text;
      if (prev.endsWith(' ') || prev.endsWith('\n')) return `${prev}${text}`;
      return `${prev} ${text}`;
    });
    textareaRef.current?.focus();
  };

  const filteredTables = tableList.filter((tbl) =>
    tbl.name.toLowerCase().includes(tableFilter.toLowerCase().trim())
  );

  // Accordion Section State: 'tables' (default) | 'history'
  const [expandedSection, setExpandedSection] = useState<'tables' | 'history'>('tables');

  // Query History State (in-memory, reverse chronological order)
  const [queryHistory, setQueryHistory] = useState<Array<{
    id: string;
    sql: string;
    timestamp: string;
    catalog?: string;
    database?: string;
    schema?: string;
  }>>([]);
  const [historyFilter, setHistoryFilter] = useState<string>('');
  const [copiedHistoryId, setCopiedHistoryId] = useState<string | null>(null);
  const historySearchInputRef = useRef<HTMLInputElement>(null);

  // Listen to excalake_query_run to automatically append executed queries into queryHistory
  useEffect(() => {
    const handleQueryRun = (e: Event) => {
      const customEvent = e as CustomEvent<{ sql: string; catalog?: string; database?: string; schema?: string }>;
      const sqlText = customEvent.detail?.sql;
      if (!sqlText) return;
      const entry = {
        id: 'hist_' + Date.now(),
        sql: sqlText,
        timestamp: new Intl.DateTimeFormat(undefined, { timeStyle: 'short' }).format(new Date()),
        catalog: customEvent.detail?.catalog || selectedNamespace,
        database: customEvent.detail?.database || selectedDatabase,
        schema: customEvent.detail?.schema || selectedSchema,
      };
      setQueryHistory((prev) => {
        if (prev.length > 0 && prev[0].sql === sqlText) return prev;
        return [entry, ...prev.filter((h) => h.sql !== sqlText)];
      });
    };

    window.addEventListener('excalake_query_run', handleQueryRun);
    return () => {
      window.removeEventListener('excalake_query_run', handleQueryRun);
    };
  }, [selectedNamespace, selectedDatabase, selectedSchema]);

  // Click history item: load into composer without running, preserving context
  const handleHistoryItemClick = (item: { sql: string; catalog?: string; database?: string; schema?: string }) => {
    setInputSql(item.sql);
    if (item.catalog && namespaces.includes(item.catalog)) {
      setSelectedNamespace(item.catalog);
    }
    if (item.database) {
      setSelectedDatabase(item.database);
    }
    if (item.schema) {
      setSelectedSchema(item.schema);
    }
    textareaRef.current?.focus();
  };

  // Copy query to clipboard
  const handleCopyHistorySql = (e: React.MouseEvent, id: string, sql: string) => {
    e.stopPropagation();
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(sql).then(() => {
        setCopiedHistoryId(id);
        setTimeout(() => setCopiedHistoryId(null), 1500);
      }).catch(() => {
        fallbackCopyTextToClipboard(sql);
        setCopiedHistoryId(id);
        setTimeout(() => setCopiedHistoryId(null), 1500);
      });
    } else {
      fallbackCopyTextToClipboard(sql);
      setCopiedHistoryId(id);
      setTimeout(() => setCopiedHistoryId(null), 1500);
    }
  };

  // Open history from bottom composer button
  const handleOpenHistoryFromComposer = () => {
    setIsPanelCollapsed(false);
    setExpandedSection('history');
    setTimeout(() => {
      historySearchInputRef.current?.focus();
    }, 80);
  };

  const filteredHistory = queryHistory.filter((item) =>
    item.sql.toLowerCase().includes(historyFilter.toLowerCase().trim())
  );

  const [messages, setMessages] = useState<Message[]>([]);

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

  const handleCloseResultCard = async (msgId: string, _taskId: string) => {
    // Filter out the closed message card from the active UI message stream
    setMessages((prev) => prev.filter((m) => m.id !== msgId));
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const query = inputSql.trim();
    if (!query) return;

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

  const renderSaveModal = () => {
    if (!isSaveModalOpen) return null;

    return (
      <div style={saveModalStyles.backdrop}>
        <div style={saveModalStyles.modalCard}>
          {/* Header */}
          <div style={saveModalStyles.header}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
              <div style={saveModalStyles.iconBox}>
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>
                  <polyline points="17 21 17 13 7 13 7 21"/>
                  <polyline points="7 3 7 8 15 8"/>
                </svg>
              </div>
              <div>
                <h3 style={saveModalStyles.title}>Save as</h3>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setIsSaveModalOpen(false)}
              style={saveModalStyles.closeBtn}
              title="Close modal"
            >
              ✕
            </button>
          </div>

          {/* Body */}
          {saveJobStatus === 'success' ? (
            <div style={saveModalStyles.body}>
              <div style={saveModalStyles.successBanner}>
                <div style={{ fontSize: '28px', marginBottom: '8px' }}>🎉</div>
                <h4 style={{ margin: '0 0 6px 0', fontSize: '16px', fontWeight: 600, color: '#166534' }}>
                  Table Saved Successfully!
                </h4>
                <p style={{ margin: '0 0 14px 0', fontSize: '13px', color: '#15803D' }}>
                  Saved to <strong>{saveTargetCatalog}.{saveTargetDatabase}.{saveTargetSchema}.{saveTargetTableName}</strong>
                  {saveJobMetrics?.row_count !== undefined && ` (${saveJobMetrics.row_count.toLocaleString()} rows)`}
                  {saveJobMetrics?.duration_ms !== undefined && ` in ${saveJobMetrics.duration_ms} ms`}
                </p>
                <button
                  type="button"
                  onClick={() => setIsSaveModalOpen(false)}
                  style={saveModalStyles.primaryBtn}
                >
                  Done
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmitSave} style={saveModalStyles.form}>
              <div style={saveModalStyles.body}>
                {saveJobError && (
                  <div style={saveModalStyles.errorBanner}>
                    ⚠️ {saveJobError}
                  </div>
                )}

                {/* Target Catalog */}
                <div style={saveModalStyles.fieldRow}>
                  <label style={saveModalStyles.label}>Target Catalog</label>
                  <select
                    value={saveTargetCatalog}
                    onChange={(e) => setSaveTargetCatalog(e.target.value)}
                    style={saveModalStyles.select}
                    disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                  >
                    {saveAvailableCatalogs.length > 0 ? (
                      saveAvailableCatalogs.map((cat) => (
                        <option key={cat} value={cat}>{cat}</option>
                      ))
                    ) : (
                      <option value={saveTargetCatalog}>{saveTargetCatalog}</option>
                    )}
                  </select>
                </div>

                {/* Target Storage Location / Namespace */}
                <div style={saveModalStyles.fieldRow}>
                  <label style={saveModalStyles.label}>Storage Namespace</label>
                  <select
                    value={saveTargetStorage}
                    onChange={(e) => setSaveTargetStorage(e.target.value)}
                    style={saveModalStyles.select}
                    disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running' || isSaveLoadingOptions}
                  >
                    {saveAvailableStorages.length > 0 ? (
                      saveAvailableStorages.map((st) => (
                        <option key={st} value={st}>{st}</option>
                      ))
                    ) : (
                      <option value={saveTargetStorage || 's3://sw-warehouse'}>{saveTargetStorage || 's3://sw-warehouse'}</option>
                    )}
                  </select>
                </div>

                {/* Target Database & Schema */}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
                  <div style={saveModalStyles.fieldRow}>
                    <label style={saveModalStyles.label}>Database</label>
                    <input
                      type="text"
                      list="save-available-dbs"
                      value={saveTargetDatabase}
                      onChange={(e) => setSaveTargetDatabase(e.target.value)}
                      placeholder="default"
                      style={saveModalStyles.input}
                      required
                      disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                    />
                    <datalist id="save-available-dbs">
                      {saveAvailableDatabases.map((db) => (
                        <option key={db} value={db} />
                      ))}
                    </datalist>
                  </div>
                  <div style={saveModalStyles.fieldRow}>
                    <label style={saveModalStyles.label}>Schema</label>
                    <input
                      type="text"
                      list="save-available-schemas"
                      value={saveTargetSchema}
                      onChange={(e) => setSaveTargetSchema(e.target.value)}
                      placeholder="public"
                      style={saveModalStyles.input}
                      required
                      disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                    />
                    <datalist id="save-available-schemas">
                      {saveAvailableSchemas.map((sch) => (
                        <option key={sch} value={sch} />
                      ))}
                    </datalist>
                  </div>
                </div>

                {/* Table Name */}
                <div style={saveModalStyles.fieldRow}>
                  <label style={saveModalStyles.label}>Table Name</label>
                  <input
                    type="text"
                    value={saveTargetTableName}
                    onChange={(e) => setSaveTargetTableName(e.target.value)}
                    placeholder="e.g. quarterly_sales_summary"
                    style={saveModalStyles.input}
                    required
                    autoFocus
                    disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                  />
                </div>

                {/* Write Mode */}
                <div style={saveModalStyles.fieldRow}>
                  <label style={saveModalStyles.label}>Save Mode</label>
                  <div style={{ display: 'flex', gap: '10px' }}>
                    <label style={{
                      ...saveModalStyles.modeRadioLabel,
                      borderColor: saveTargetMode === 'overwrite' ? '#2563EB' : '#E2E8F0',
                      backgroundColor: saveTargetMode === 'overwrite' ? '#EFF6FF' : '#F8FAFC',
                    }}>
                      <input
                        type="radio"
                        name="saveMode"
                        value="overwrite"
                        checked={saveTargetMode === 'overwrite'}
                        onChange={() => setSaveTargetMode('overwrite')}
                        style={{ marginRight: '6px' }}
                        disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                      />
                      <span style={{ fontWeight: 500 }}>Overwrite / Create</span>
                    </label>
                    <label style={{
                      ...saveModalStyles.modeRadioLabel,
                      borderColor: saveTargetMode === 'append' ? '#2563EB' : '#E2E8F0',
                      backgroundColor: saveTargetMode === 'append' ? '#EFF6FF' : '#F8FAFC',
                    }}>
                      <input
                        type="radio"
                        name="saveMode"
                        value="append"
                        checked={saveTargetMode === 'append'}
                        onChange={() => setSaveTargetMode('append')}
                        style={{ marginRight: '6px' }}
                        disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                      />
                      <span style={{ fontWeight: 500 }}>Append Rows</span>
                    </label>
                  </div>
                </div>
              </div>

              {/* Footer */}
              <div style={saveModalStyles.footer}>
                <button
                  type="button"
                  onClick={() => setIsSaveModalOpen(false)}
                  style={saveModalStyles.cancelBtn}
                  disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running'}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saveJobStatus === 'submitting' || saveJobStatus === 'running' || !saveTargetTableName.trim()}
                  style={saveModalStyles.primaryBtn}
                >
                  {saveJobStatus === 'submitting' || saveJobStatus === 'running' ? (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                      <span className="spinning-icon">↻</span> Saving...
                    </span>
                  ) : (
                    'Save Table'
                  )}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    );
  };

  return (
    <div style={styles.container}>
      {/* 1. Contextual Accordion Sidebar: Table Explorer & Query History */}
      {!isMobile && !isPanelCollapsed && (
        <aside
          style={{
            ...styles.explorerSidebar,
            width: `${panelWidth}px`,
          }}
        >
          {/* Top Panel Title & Collapse Bar */}
          <div style={styles.explorerTopBar}>
            <div style={styles.explorerTitleGroup}>
              <span style={styles.explorerMainTitle}>Worksheet</span>
            </div>
            <button
              onClick={() => setIsPanelCollapsed(true)}
              title="Collapse sidebar"
              style={styles.collapseBtn}
            >
              ‹
            </button>
          </div>

          {/* Accordion Item 1: Table Explorer */}
          <div
            onClick={() => setExpandedSection((prev) => (prev === 'tables' ? 'history' : 'tables'))}
            style={{
              ...styles.accordionHeader,
              backgroundColor: expandedSection === 'tables' ? '#F8FAFC' : '#FFFFFF',
              borderBottom: expandedSection === 'tables' ? '1px solid #E2E8F0' : '1px solid #F1F5F9',
            }}
          >
            <div style={styles.accordionHeaderLeft}>
              <span style={styles.accordionChevron}>
                {expandedSection === 'tables' ? '▼' : '▶'}
              </span>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke={expandedSection === 'tables' ? '#2563EB' : '#64748B'} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
                <path d="M12 3v18"/><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/>
              </svg>
              <span style={{
                ...styles.accordionTitle,
                color: expandedSection === 'tables' ? '#0F172A' : '#64748B',
                fontWeight: expandedSection === 'tables' ? 600 : 500,
              }}>
                Table Explorer
              </span>
            </div>
            <span style={{
              ...styles.accordionBadge,
              backgroundColor: expandedSection === 'tables' ? '#EEF4FF' : '#F1F5F9',
              color: expandedSection === 'tables' ? '#2563EB' : '#64748B',
            }}>
              {filteredTables.length}
            </span>
          </div>

          {expandedSection === 'tables' && (
            <div style={styles.accordionBody}>
              {/* Context Breadcrumb & Selectors */}
              <div style={styles.explorerContextBox}>
                <div style={styles.hierarchyBreadcrumb} title={`${selectedNamespace} → ${selectedDatabase}${!is3TierCatalog ? ` → ${selectedSchema}` : ''}`}>
                  <span style={styles.breadcrumbItem}>{selectedNamespace}</span>
                  <span style={styles.breadcrumbSep}>›</span>
                  <span style={styles.breadcrumbItem}>{selectedDatabase}</span>
                  {!is3TierCatalog && (
                    <>
                      <span style={styles.breadcrumbSep}>›</span>
                      <span style={styles.breadcrumbItem}>{selectedSchema}</span>
                    </>
                  )}
                </div>

                <div style={styles.selectorsColumn}>
                  <div style={styles.selectorItem}>
                    <span style={styles.selectorLabel}>{t('catalog.catalog')}:</span>
                    <select
                      value={selectedNamespace}
                      onChange={(e) => setSelectedNamespace(e.target.value)}
                      style={styles.panelSelect}
                      disabled={!!activeTaskId}
                    >
                      {namespaces.map((ns) => (
                        <option key={ns} value={ns}>{ns}</option>
                      ))}
                    </select>
                  </div>

                  <div style={styles.selectorItem}>
                    <span style={styles.selectorLabel}>{isOracle ? 'Service:' : 'Database:'}</span>
                    <select
                      value={selectedDatabase}
                      onChange={(e) => setSelectedDatabase(e.target.value)}
                      style={styles.panelSelect}
                      disabled={!!activeTaskId || databases.length === 0}
                    >
                      {databases.map((db) => (
                        <option key={db} value={db}>{db}</option>
                      ))}
                    </select>
                  </div>

                  {!is3TierCatalog && (
                    <div style={styles.selectorItem}>
                      <span style={styles.selectorLabel}>{isOracle ? 'Owner:' : 'Schema:'}</span>
                      <select
                        value={selectedSchema}
                        onChange={(e) => setSelectedSchema(e.target.value)}
                        style={styles.panelSelect}
                        disabled={!!activeTaskId || schemas.length === 0}
                      >
                        {schemas.map((s) => (
                          <option key={s} value={s}>{s}</option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                <div style={styles.filterWrapper}>
                  <input
                    type="text"
                    placeholder="Filter tables..."
                    value={tableFilter}
                    onChange={(e) => setTableFilter(e.target.value)}
                    style={styles.filterInput}
                  />
                  {tableFilter && (
                    <button onClick={() => setTableFilter('')} style={styles.clearFilterBtn}>✕</button>
                  )}
                </div>
              </div>

              {/* Browsable Table Tree */}
              <div style={styles.treeScrollArea}>
                <div style={styles.treeHeaderRow}>
                  <span style={styles.treeHeaderLabel}>TABLES ({filteredTables.length})</span>
                </div>

                {tablesLoading ? (
                  <div style={styles.treeEmptyState}>Loading tables...</div>
                ) : filteredTables.length === 0 ? (
                  <div style={styles.treeEmptyState}>No tables in schema</div>
                ) : (
                  filteredTables.map((tbl) => {
                    const isExpanded = !!expandedTables[tbl.name];
                    const cols = tableColumns[tbl.name] || [];
                    const isColsLoading = !!loadingColumns[tbl.name];
                    const isSelected = selectedTreeTable === tbl.name;

                    return (
                      <div key={tbl.name} style={styles.tableNodeWrapper}>
                        <div
                          onClick={() => toggleTableExpand(tbl.name)}
                          style={{
                            ...styles.tableRow,
                            backgroundColor: isSelected ? '#EFF6FF' : 'transparent',
                          }}
                          title={tbl.name}
                        >
                          <span style={styles.chevron}>
                            {isExpanded ? '▼' : '▶'}
                          </span>
                          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke={isSelected ? '#2563EB' : '#64748B'} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
                            <rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/>
                          </svg>
                          <span style={{
                            ...styles.tableNameText,
                            color: isSelected ? '#1E40AF' : '#1E293B',
                            fontWeight: isSelected ? 600 : 500,
                          }}>
                            {tbl.name}
                          </span>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleInsertIntoSql(tbl.name);
                            }}
                            style={styles.insertBtn}
                            title="Insert table into editor"
                          >
                            +
                          </button>
                        </div>

                        {/* Columns Tree */}
                        {isExpanded && (
                          <div style={styles.columnsList}>
                            {isColsLoading ? (
                              <div style={styles.colLoadingText}>Loading columns...</div>
                            ) : cols.length === 0 ? (
                              <div style={styles.colLoadingText}>No columns</div>
                            ) : (
                              cols.map((col) => (
                                <div
                                  key={col.name}
                                  style={styles.columnRow}
                                  onClick={() => handleInsertIntoSql(col.name)}
                                  title={`Insert column ${col.name}`}
                                >
                                  <span style={styles.columnBullet}>•</span>
                                  <span style={styles.columnNameText}>{col.name}</span>
                                  <span style={styles.columnTypeBadge}>{col.type}</span>
                                </div>
                              ))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}

          {/* Accordion Item 2: Query History */}
          <div
            onClick={() => setExpandedSection((prev) => (prev === 'history' ? 'tables' : 'history'))}
            style={{
              ...styles.accordionHeader,
              backgroundColor: expandedSection === 'history' ? '#F8FAFC' : '#FFFFFF',
              borderTop: '1px solid #E2E8F0',
              borderBottom: expandedSection === 'history' ? '1px solid #E2E8F0' : 'none',
            }}
          >
            <div style={styles.accordionHeaderLeft}>
              <span style={styles.accordionChevron}>
                {expandedSection === 'history' ? '▼' : '▶'}
              </span>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke={expandedSection === 'history' ? '#2563EB' : '#64748B'} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
                <circle cx="12" cy="12" r="10" />
                <polyline points="12 6 12 12 16 14" />
              </svg>
              <span style={{
                ...styles.accordionTitle,
                color: expandedSection === 'history' ? '#0F172A' : '#64748B',
                fontWeight: expandedSection === 'history' ? 600 : 500,
              }}>
                Query History
              </span>
            </div>
            <span style={{
              ...styles.accordionBadge,
              backgroundColor: expandedSection === 'history' ? '#EEF4FF' : '#F1F5F9',
              color: expandedSection === 'history' ? '#2563EB' : '#64748B',
            }}>
              {filteredHistory.length}
            </span>
          </div>

          {expandedSection === 'history' && (
            <div style={styles.accordionBody}>
              {/* History Search Box */}
              <div style={styles.historySearchWrapper}>
                <input
                  ref={historySearchInputRef}
                  type="text"
                  placeholder="Filter history by SQL..."
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  style={styles.filterInput}
                />
                {historyFilter && (
                  <button onClick={() => setHistoryFilter('')} style={styles.clearFilterBtn}>✕</button>
                )}
              </div>

              {/* Scrollable History Cards List */}
              <div style={styles.historyScrollArea}>
                {filteredHistory.length === 0 ? (
                  <div style={styles.treeEmptyState}>
                    {historyFilter ? 'No matching queries found' : 'No queries executed yet'}
                  </div>
                ) : (
                  filteredHistory.map((item) => (
                    <div
                      key={item.id}
                      onClick={() => handleHistoryItemClick(item)}
                      style={styles.historyCard}
                      title="Click to load into editor"
                    >
                      {/* History Card Top Row: Context tag + Timestamp + Copy Button */}
                      <div style={styles.historyCardTopRow}>
                        <span style={styles.historyContextTag} title={`${item.catalog || 'excalake'}.${item.database || 'default'}.${item.schema || 'public'}`}>
                          {item.catalog || 'excalake'}.{item.database || 'default'}
                        </span>
                        <div style={styles.historyCardActions}>
                          <span style={styles.historyTimestamp}>{item.timestamp}</span>
                          <button
                            onClick={(e) => handleCopyHistorySql(e, item.id, item.sql)}
                            style={styles.historyCopyBtn}
                            title="Copy query to clipboard"
                          >
                            {copiedHistoryId === item.id ? (
                              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#10B981" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                                <polyline points="20 6 9 17 4 12" />
                              </svg>
                            ) : (
                              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                              </svg>
                            )}
                          </button>
                        </div>
                      </div>

                      {/* SQL Code Text */}
                      <div style={styles.historySqlText}>
                        {item.sql}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </aside>
      )}

      {/* Resize Draggable Border */}
      {!isMobile && !isPanelCollapsed && (
        <div
          onMouseDown={startResizing}
          style={{
            ...styles.resizer,
            backgroundColor: isResizing ? '#3B82F6' : 'transparent',
          }}
          title="Drag to resize panel"
        />
      )}

      {/* Re-expand Toggle Button when Collapsed */}
      {!isMobile && isPanelCollapsed && (
        <button
          onClick={() => setIsPanelCollapsed(false)}
          style={styles.expandTabBtn}
          title="Expand Data Explorer"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="9 18 15 12 9 6"/>
          </svg>
        </button>
      )}

      {/* 2. Main Conversation Workspace */}
      <div style={styles.workspace}>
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
                  <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                    <button
                      onClick={() => handleOpenSaveModal(msg.data?.taskId || '')}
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
                      title="save as"
                    >
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>
                        <polyline points="17 21 17 13 7 13 7 21"/>
                        <polyline points="7 3 7 8 15 8"/>
                      </svg>
                    </button>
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
          <button
            type="button"
            onClick={handleOpenHistoryFromComposer}
            title="Query History"
            style={styles.composerHistoryBtn}
          >
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="12" cy="12" r="10" />
              <polyline points="12 6 12 12 16 14" />
            </svg>
          </button>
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

      {/* Save Query Result as Iceberg Table Modal */}
      {renderSaveModal()}
      </div>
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
    flexDirection: 'row',
    position: 'relative',
    overflow: 'hidden',
  },
  explorerSidebar: {
    backgroundColor: '#FFFFFF',
    borderRight: '1px solid #E2E8F0',
    display: 'flex',
    flexDirection: 'column',
    height: '100%',
    boxSizing: 'border-box',
    flexShrink: 0,
    zIndex: 5,
    overflow: 'hidden',
  },
  explorerTopBar: {
    padding: '10px 14px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#FFFFFF',
    flexShrink: 0,
    boxSizing: 'border-box',
  },
  explorerTitleGroup: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
  },
  explorerMainTitle: {
    fontSize: '12px',
    fontWeight: 700,
    color: '#1E293B',
    textTransform: 'uppercase',
    letterSpacing: '0.05em',
  },
  collapseBtn: {
    background: 'none',
    border: 'none',
    cursor: 'pointer',
    color: '#64748B',
    fontSize: '18px',
    lineHeight: '1',
    padding: '2px 6px',
    borderRadius: '4px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    transition: 'background-color 150ms ease',
  },
  accordionHeader: {
    height: '38px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '0 12px',
    cursor: 'pointer',
    userSelect: 'none',
    transition: 'background-color 150ms ease',
    flexShrink: 0,
    boxSizing: 'border-box',
  },
  accordionHeaderLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
  },
  accordionChevron: {
    fontSize: '8px',
    color: '#94A3B8',
    width: '10px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  accordionTitle: {
    fontSize: '12px',
    letterSpacing: '-0.1px',
  },
  accordionBadge: {
    fontSize: '10px',
    fontWeight: 600,
    padding: '1px 6px',
    borderRadius: '10px',
  },
  accordionBody: {
    flex: 1,
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
    minHeight: 0,
    backgroundColor: '#FFFFFF',
  },
  explorerContextBox: {
    padding: '10px 12px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    backgroundColor: '#FFFFFF',
    flexShrink: 0,
    boxSizing: 'border-box',
  },
  historySearchWrapper: {
    padding: '10px 12px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    alignItems: 'center',
    position: 'relative',
    backgroundColor: '#FFFFFF',
    flexShrink: 0,
    boxSizing: 'border-box',
  },
  historyScrollArea: {
    flex: 1,
    overflowY: 'auto',
    padding: '8px 10px',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
    boxSizing: 'border-box',
  },
  historyCard: {
    padding: '8px 10px',
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    cursor: 'pointer',
    display: 'flex',
    flexDirection: 'column',
    gap: '5px',
    transition: 'all 120ms ease',
    boxSizing: 'border-box',
  },
  historyCardTopRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '6px',
  },
  historyContextTag: {
    fontSize: '10px',
    fontWeight: 600,
    color: '#2563EB',
    backgroundColor: '#EFF6FF',
    padding: '1px 5px',
    borderRadius: '4px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    maxWidth: '120px',
  },
  historyCardActions: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
  },
  historyTimestamp: {
    fontSize: '10px',
    color: '#94A3B8',
  },
  historyCopyBtn: {
    background: 'none',
    border: 'none',
    cursor: 'pointer',
    color: '#94A3B8',
    padding: '2px',
    borderRadius: '3px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    transition: 'color 120ms ease',
  },
  historySqlText: {
    fontSize: '11.5px',
    fontFamily: 'monospace',
    color: '#334155',
    lineHeight: '1.4',
    overflow: 'hidden',
    display: '-webkit-box',
    WebkitLineClamp: 3,
    WebkitBoxOrient: 'vertical',
    wordBreak: 'break-all',
  },
  composerHistoryBtn: {
    background: 'none',
    border: 'none',
    cursor: 'pointer',
    color: '#64748B',
    padding: '4px 6px',
    borderRadius: '6px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'center',
    transition: 'color 150ms ease, background-color 150ms ease',
    flexShrink: 0,
    marginRight: '2px',
  },
  hierarchyBreadcrumb: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    padding: '5px 8px',
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    fontSize: '11px',
    color: '#64748B',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    boxSizing: 'border-box',
  },
  breadcrumbItem: {
    fontWeight: 600,
    color: '#334155',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  breadcrumbSep: {
    color: '#94A3B8',
    fontSize: '11px',
    fontWeight: 700,
    flexShrink: 0,
  },
  selectorsColumn: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  selectorItem: {
    display: 'flex',
    flexDirection: 'column',
    gap: '3px',
  },
  selectorLabel: {
    fontSize: '10.5px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
    letterSpacing: '0.04em',
  },
  panelSelect: {
    width: '100%',
    height: '28px',
    padding: '0 8px',
    fontSize: '12px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#0F172A',
    outline: 'none',
    fontFamily: 'inherit',
    fontWeight: 500,
    transition: 'border-color 150ms ease',
    boxSizing: 'border-box',
  },
  filterWrapper: {
    position: 'relative',
    display: 'flex',
    alignItems: 'center',
  },
  filterInput: {
    width: '100%',
    height: '28px',
    padding: '0 8px',
    fontSize: '11.5px',
    borderRadius: '6px',
    border: '1px solid #E2E8F0',
    backgroundColor: '#F8FAFC',
    color: '#0F172A',
    outline: 'none',
    fontFamily: 'inherit',
    boxSizing: 'border-box',
  },
  clearFilterBtn: {
    position: 'absolute',
    right: '6px',
    background: 'none',
    border: 'none',
    color: '#94A3B8',
    cursor: 'pointer',
    fontSize: '10px',
    padding: '2px',
  },
  treeScrollArea: {
    flex: 1,
    overflowY: 'auto',
    padding: '8px',
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    boxSizing: 'border-box',
  },
  treeHeaderRow: {
    padding: '4px 6px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: '2px',
  },
  treeHeaderLabel: {
    fontSize: '10.5px',
    fontWeight: 600,
    color: '#94A3B8',
    letterSpacing: '0.05em',
  },
  treeEmptyState: {
    padding: '16px 8px',
    textAlign: 'center',
    fontSize: '11.5px',
    color: '#94A3B8',
    fontStyle: 'italic',
  },
  tableNodeWrapper: {
    display: 'flex',
    flexDirection: 'column',
  },
  tableRow: {
    display: 'flex',
    alignItems: 'center',
    padding: '5px 8px',
    borderRadius: '6px',
    cursor: 'pointer',
    gap: '6px',
    fontSize: '12px',
    userSelect: 'none',
    transition: 'background-color 120ms ease',
    boxSizing: 'border-box',
  },
  chevron: {
    fontSize: '8px',
    color: '#94A3B8',
    width: '10px',
    flexShrink: 0,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  tableNameText: {
    fontSize: '12px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    flex: 1,
  },
  insertBtn: {
    background: 'none',
    border: 'none',
    color: '#94A3B8',
    cursor: 'pointer',
    fontSize: '13px',
    fontWeight: 600,
    padding: '0 4px',
    borderRadius: '3px',
    lineHeight: '1',
    flexShrink: 0,
    opacity: 0.7,
    transition: 'opacity 120ms ease, color 120ms ease',
  },
  columnsList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '1px',
    paddingLeft: '12px',
    marginTop: '2px',
    marginBottom: '4px',
  },
  columnRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '3px 8px 3px 12px',
    borderRadius: '4px',
    cursor: 'pointer',
    fontSize: '11px',
    color: '#475569',
    transition: 'background-color 120ms ease',
    boxSizing: 'border-box',
  },
  columnBullet: {
    color: '#CBD5E1',
    marginRight: '6px',
    fontSize: '12px',
    flexShrink: 0,
  },
  columnNameText: {
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    flex: 1,
    marginRight: '6px',
  },
  columnTypeBadge: {
    fontSize: '9.5px',
    padding: '1px 5px',
    borderRadius: '4px',
    backgroundColor: '#F1F5F9',
    color: '#64748B',
    fontFamily: 'monospace',
    flexShrink: 0,
  },
  colLoadingText: {
    fontSize: '10.5px',
    color: '#94A3B8',
    padding: '4px 8px 4px 18px',
    fontStyle: 'italic',
  },
  resizer: {
    width: '4px',
    cursor: 'col-resize',
    backgroundColor: 'transparent',
    transition: 'background-color 150ms ease',
    flexShrink: 0,
    zIndex: 10,
  },
  expandTabBtn: {
    position: 'absolute',
    left: '8px',
    top: '12px',
    zIndex: 20,
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    width: '28px',
    height: '28px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    color: '#64748B',
    boxShadow: '0 1px 3px rgba(0,0,0,0.06)',
    transition: 'color 150ms ease, border-color 150ms ease',
  },
  workspace: {
    flex: 1,
    display: 'flex',
    flexDirection: 'column',
    height: '100%',
    position: 'relative',
    overflow: 'hidden',
    backgroundColor: '#F8FAFC',
    minWidth: 0,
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

const saveModalStyles: { [key: string]: React.CSSProperties } = {
  backdrop: {
    position: 'fixed',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(15, 23, 42, 0.45)',
    backdropFilter: 'blur(3px)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 1000,
    padding: '16px',
    boxSizing: 'border-box',
    pointerEvents: 'auto',
  },
  modalCard: {
    backgroundColor: '#FFFFFF',
    borderRadius: '12px',
    boxShadow: '0 20px 25px -5px rgba(0, 0, 0, 0.1), 0 10px 10px -5px rgba(0, 0, 0, 0.04)',
    border: '1px solid #E2E8F0',
    width: '100%',
    maxWidth: '480px',
    overflow: 'hidden',
    boxSizing: 'border-box',
  },
  header: {
    padding: '16px 20px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#F8FAFC',
  },
  iconBox: {
    width: '36px',
    height: '36px',
    borderRadius: '8px',
    backgroundColor: '#EFF6FF',
    border: '1px solid #BFDBFE',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  title: {
    margin: 0,
    fontSize: '15px',
    fontWeight: 600,
    color: '#0F172A',
  },
  subtitle: {
    fontSize: '12px',
    color: '#64748B',
    lineHeight: '1.2',
  },
  closeBtn: {
    border: 'none',
    backgroundColor: 'transparent',
    color: '#94A3B8',
    cursor: 'pointer',
    fontSize: '14px',
    padding: '4px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  body: {
    padding: '20px',
    display: 'flex',
    flexDirection: 'column',
    gap: '14px',
    boxSizing: 'border-box',
  },
  form: {
    margin: 0,
  },
  fieldRow: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  label: {
    fontSize: '12px',
    fontWeight: 600,
    color: '#475569',
  },
  input: {
    padding: '8px 12px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    fontSize: '13px',
    color: '#0F172A',
    outline: 'none',
    boxSizing: 'border-box',
    width: '100%',
    backgroundColor: '#FFFFFF',
    fontFamily: 'inherit',
  },
  select: {
    padding: '8px 12px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    fontSize: '13px',
    color: '#0F172A',
    outline: 'none',
    boxSizing: 'border-box',
    width: '100%',
    backgroundColor: '#FFFFFF',
    fontFamily: 'inherit',
  },
  modeRadioLabel: {
    flex: 1,
    display: 'inline-flex',
    alignItems: 'center',
    padding: '8px 12px',
    borderRadius: '6px',
    border: '1px solid #E2E8F0',
    fontSize: '12px',
    color: '#334155',
    cursor: 'pointer',
    transition: 'all 120ms ease',
  },
  footer: {
    padding: '12px 20px',
    backgroundColor: '#F8FAFC',
    borderTop: '1px solid #E2E8F0',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'flex-end',
    gap: '10px',
  },
  cancelBtn: {
    padding: '8px 14px',
    borderRadius: '6px',
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#475569',
    fontSize: '13px',
    fontWeight: 500,
    cursor: 'pointer',
    outline: 'none',
  },
  primaryBtn: {
    padding: '8px 16px',
    borderRadius: '6px',
    border: 'none',
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
    outline: 'none',
    transition: 'background-color 150ms ease',
  },
  errorBanner: {
    backgroundColor: '#FEF2F2',
    border: '1px solid #FECACA',
    borderRadius: '6px',
    padding: '8px 12px',
    color: '#991B1B',
    fontSize: '12px',
    lineHeight: '1.4',
  },
  successBanner: {
    backgroundColor: '#F0FDF4',
    border: '1px solid #BBF7D0',
    borderRadius: '8px',
    padding: '24px',
    textAlign: 'center',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
  },
};

export default QueryTerminal;
