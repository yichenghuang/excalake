import React from 'react';
import { useTranslation } from 'react-i18next';
import { useDatabaseSession } from '../context/DatabaseSessionContext';
import { 
  fetchStorageNamespacesWithCache, 
  fetchDatabasesWithCache, 
  fetchSchemasWithCache, 
  fetchTablesWithCache, 
  fetchSchemaWithCache, 
  fetchSnapshots, 
  expireSnapshots, 
  Snapshot, 
  dropTable 
} from '../services/api';

// Custom hook to detect window size for responsive layouts
function useWindowSize() {
  const [size, setSize] = React.useState({
    width: window.innerWidth,
    height: window.innerHeight,
  });

  React.useEffect(() => {
    const handleResize = () => {
      setSize({ width: window.innerWidth, height: window.innerHeight });
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  return size;
}

export const DatabaseExplorer: React.FC = () => {
  const { t } = useTranslation();
  const {
    selectedNS,
    setSelectedNS,
    selectedDB,
    setSelectedDB,
    selectedSchema,
    setSelectedSchema,
    selectedTable,
    setSelectedTable,
    setSchemaColumns,
    setSchemaLoading,
    setSchemaError,
    remoteNamespaces,
    triggerCatalogRefresh,
    refreshCounter,
  } = useDatabaseSession();

  // Unified Drill-Down Path State: [Catalog, Schema, Table]
  const [explorerPath, setExplorerPath] = React.useState<string[]>(() => {
    if (selectedNS && selectedDB && selectedSchema && selectedTable) {
      const matchedNS = remoteNamespaces.find(ns => ns.name.toLowerCase().trim() === selectedNS.toLowerCase().trim());
      const is3Tier = matchedNS && ['mysql', 'sqlite'].includes(matchedNS.type.toLowerCase().trim());
      if (is3Tier) {
        return [selectedNS, selectedDB, selectedTable];
      }
      return [selectedNS, selectedDB, selectedSchema, selectedTable];
    } else if (selectedNS && selectedDB && selectedSchema) {
      const matchedNS = remoteNamespaces.find(ns => ns.name.toLowerCase().trim() === selectedNS.toLowerCase().trim());
      const is3Tier = matchedNS && ['mysql', 'sqlite'].includes(matchedNS.type.toLowerCase().trim());
      if (is3Tier) {
        return [selectedNS, selectedDB, selectedSchema]; // table name is held in selectedSchema
      }
      return [selectedNS, selectedDB, selectedSchema];
    } else if (selectedNS && selectedDB) {
      return [selectedNS, selectedDB];
    } else if (selectedNS) {
      return [selectedNS];
    }
    return [];
  });

  // Level-driven lists
  const [catalogs, setCatalogs] = React.useState<string[]>([]);
  
  const activeCatalog = (explorerPath[0] || '').toLowerCase().trim();
  const matched = remoteNamespaces.find(
    (ns) => ns.name.toLowerCase().trim() === activeCatalog
  );
  const isOracle = matched && matched.type.toLowerCase().trim() === 'oracle';
  const is3TierCatalog = matched && ['mysql', 'sqlite'].includes(matched.type.toLowerCase().trim());

  // Helper resolving logical parameters for 3-tier vs 4-tier catalogs
  const getTargetParams = () => {
    if (is3TierCatalog) {
      return {
        catalog: explorerPath[0] || '',
        database: explorerPath[1] || '',
        schema: explorerPath[1] || '', // repeated as schema part
        table: explorerPath[2] || '',
        isTableDetailsActive: explorerPath.length === 3
      };
    }
    return {
      catalog: explorerPath[0] || '',
      database: explorerPath[1] || '',
      schema: explorerPath[2] || '',
      table: explorerPath[3] || '',
      isTableDetailsActive: explorerPath.length === 4
    };
  };

  const { catalog, database, schema, table, isTableDetailsActive } = getTargetParams();
  const [databases, setDatabases] = React.useState<string[]>([]);
  const [schemas, setSchemas] = React.useState<string[]>([]);
  const [tables, setTables] = React.useState<{name: string, type: string}[]>([]);
  const [columns, setColumns] = React.useState<any[]>([]);
  const [explorerLoading, setExplorerLoading] = React.useState(false);
  const [explorerError, setExplorerError] = React.useState<string | null>(null);

  // Table Detail tab selection
  const [activeTab, setActiveTab] = React.useState<'schema' | 'sample' | 'history' | 'details'>('schema');

  // Snapshots & Expiration
  const [snapshots, setSnapshots] = React.useState<Snapshot[]>([]);
  const [snapshotsLoading, setSnapshotsLoading] = React.useState<boolean>(false);
  const [snapshotsError, setSnapshotsError] = React.useState<string | null>(null);
  const [selectedSnapshot, setSelectedSnapshot] = React.useState<Snapshot | null>(null);
  const [snapshotPage, setSnapshotPage] = React.useState(1);

  // Copy feedback state
  const [copiedId, setCopiedId] = React.useState<string | null>(null);

  // Purge Modal state
  const [isPurgeModalOpen, setIsPurgeModalOpen] = React.useState<boolean>(false);
  const [purgeOption, setPurgeOption] = React.useState<'1h' | '1d' | '7d' | 'custom'>('1d');
  const [customPurgeDate, setCustomPurgeDate] = React.useState<string>('');
  const [isPurging, setIsPurging] = React.useState<boolean>(false);
  const [purgeStatusMessage, setPurgeStatusMessage] = React.useState<{type: 'success' | 'error', text: string} | null>(null);

  // Search filter
  const [filterText, setFilterText] = React.useState('');

  const [realSampleData, setRealSampleData] = React.useState<any[]>([]);
  const [refreshCount, setRefreshCount] = React.useState(0);
  const [refreshing, setRefreshing] = React.useState(false);
  const [isManualRefresh, setIsManualRefresh] = React.useState(false);

  const handleManualRefresh = () => {
    setRefreshing(true);
    setIsManualRefresh(true); // Signal a forced refresh for the upcoming data fetch
    setRefreshCount(prev => prev + 1);
  };

  // Inject CSS keyframes for smooth rotation animation of the refresh icon-only button
  React.useEffect(() => {
    const styleId = 'spin-keyframes-style';
    if (!document.getElementById(styleId)) {
      const style = document.createElement('style');
      style.id = styleId;
      style.innerHTML = `
        @keyframes spin-animation {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
        .spinning-icon {
          animation: spin-animation 1s linear infinite;
          display: inline-block;
        }
      `;
      document.head.appendChild(style);
    }
  }, []);

  const [isMenuOpen, setIsMenuOpen] = React.useState<boolean>(false);
  const dropdownRef = React.useRef<HTMLDivElement>(null);

  // Close dropdown menu when clicking outside
  React.useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, []);

  const handleDropTable = async () => {
    const catalog = explorerPath[0];
    const database = explorerPath[1];
    const schema = explorerPath[2];
    const table = explorerPath[3];
    if (!catalog || !database || !schema || !table) return;

    if (!window.confirm(`Are you absolutely sure you want to drop the table "${table}"? This action is permanent and destructive!`)) {
      setIsMenuOpen(false);
      return;
    }

    try {
      await dropTable(catalog, database, schema, table);
      setIsMenuOpen(false);
      // Symmetrically drill back to schema tables level and refresh available table list
      setExplorerPath([catalog, database, schema]);
      triggerCatalogRefresh();
    } catch (err) {
      alert(`Failed to drop table: ${err}`);
      setIsMenuOpen(false);
    }
  };

  const { width } = useWindowSize();
  const isMobile = width < 768;

  const responsiveDetailPanel = {
    ...styles.detailPanel,
    padding: isMobile ? '16px' : '24px 30px',
  };

  // Sync back local explorer path to global context selections
  React.useEffect(() => {
    const catalog = explorerPath[0] || '';
    const db = explorerPath[1] || '';
    const schema = explorerPath[2] || '';
    const table = explorerPath[3] || '';
    
    setSelectedNS(catalog);
    setSelectedDB(db);
    setSelectedSchema(schema);
    setSelectedTable(table);
  }, [explorerPath]);

  // Load level-appropriate metadata based on active path depth
  React.useEffect(() => {
    let active = true;
    const loadLevelData = async () => {
      setExplorerLoading(true);
      setExplorerError(null);
      try {
        const level = explorerPath.length;
        if (level === 0) {
          const list = await fetchStorageNamespacesWithCache(isManualRefresh);
          if (active) setCatalogs(list || []);
        } else if (level === 1) {
          const list = await fetchDatabasesWithCache(explorerPath[0], isManualRefresh);
          if (active) setDatabases(list || []);
        } else if (level === 2) {
          if (is3TierCatalog) {
            // Symmetrically bypass schema level and fetch tables directly, repeating database name as schema part
            const list = await fetchTablesWithCache(explorerPath[0], explorerPath[1], explorerPath[1], isManualRefresh);
            if (active) setTables(list || []);
          } else {
            const list = await fetchSchemasWithCache(explorerPath[0], explorerPath[1], isManualRefresh);
            if (active) setSchemas(list || []);
          }
        } else if (level === 3) {
          if (is3TierCatalog) {
            // Symmetrically bypass schema level and render Table Details directly
            setSchemaLoading(true);
            setSchemaError(null);
            try {
              const details = await fetchSchemaWithCache(explorerPath[0], explorerPath[1], explorerPath[1], explorerPath[2], isManualRefresh);
              if (active) {
                setColumns(details.schema || []);
                setSchemaColumns(details.schema || []);
                setRealSampleData(details.sample_data || []);
              }
            } catch (err: any) {
              if (active) setSchemaError(err.message || 'Failed to fetch table schema');
            } finally {
              if (active) {
                setSchemaLoading(false);
                if (isManualRefresh) {
                  setIsManualRefresh(false);
                  setRefreshing(false);
                }
              }
            }
          } else {
            const list = await fetchTablesWithCache(explorerPath[0], explorerPath[1], explorerPath[2], isManualRefresh);
            if (active) setTables(list || []);
          }
        } else if (level === 4) {
          setSchemaLoading(true);
          setSchemaError(null);
          try {
            const details = await fetchSchemaWithCache(explorerPath[0], explorerPath[1], explorerPath[2], explorerPath[3], isManualRefresh);
            if (active) {
              setColumns(details.schema || []);
              setSchemaColumns(details.schema || []);
              setRealSampleData(details.sample_data || []);
            }
          } catch (err: any) {
            if (active) setSchemaError(err.message || 'Failed to fetch table schema');
          } finally {
            if (active) {
              setSchemaLoading(false);
              if (isManualRefresh) {
                setIsManualRefresh(false); // Reset the flag after the fetch is complete
                setRefreshing(false);     // Also turn off the spinning icon
              }
            }
          }
        }
      } catch (err: any) {
        if (active) setExplorerError(err.message || 'Failed to retrieve catalog metadata');
      } finally {
        if (active) {
          setExplorerLoading(false);
          if (isManualRefresh) {
            setIsManualRefresh(false);
            setRefreshing(false);
          }
        }
      }
    };

    loadLevelData();
    return () => {
      active = false;
    };
  }, [explorerPath, refreshCount, refreshCounter, remoteNamespaces]);

  // Load snapshots when the history tab is active
  React.useEffect(() => {
    if (isTableDetailsActive && activeTab === 'history') {
      loadTableSnapshots();
    }
  }, [explorerPath, activeTab]);

  const loadTableSnapshots = async () => {
    if (!isTableDetailsActive) return;
    setSnapshotsLoading(true);
    setSnapshotsError(null);
    try {
      const data = await fetchSnapshots(catalog, database, schema, table);
      setSnapshots(data || []);
    } catch (err: any) {
      setSnapshotsError(err.message || 'Failed to fetch snapshot history');
    } finally {
      setSnapshotsLoading(false);
    }
  };

  const fallbackCopyText = (text: string, id: string) => {
    try {
      const textArea = document.createElement("textarea");
      textArea.value = text;
      textArea.style.top = "0";
      textArea.style.left = "0";
      textArea.style.position = "fixed";
      textArea.style.opacity = "0";
      document.body.appendChild(textArea);
      textArea.focus();
      textArea.select();
      const successful = document.execCommand("copy");
      document.body.removeChild(textArea);
      if (successful) {
        setCopiedId(id);
        setTimeout(() => setCopiedId(null), 2000);
      }
    } catch (err) {
      console.error("Fallback copy failed", err);
    }
  };

  const handleCopySQL = (snapshot: Snapshot) => {
    if (!isTableDetailsActive) return;
    const timestampStr = new Date(snapshot.timestamp_ms).toISOString();
    
    // Format SQL query dynamically for 3-tier vs 4-tier layout
    const query = is3TierCatalog
      ? `SELECT * FROM ${catalog.toLowerCase()}.${database.toLowerCase()}.${table.toLowerCase()} FOR SYSTEM_TIME AS OF '${timestampStr}'`
      : `SELECT * FROM ${catalog.toLowerCase()}.${database.toLowerCase()}.${schema.toLowerCase()}.${table.toLowerCase()} FOR SYSTEM_TIME AS OF '${timestampStr}'`;
    
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(query)
        .then(() => {
          setCopiedId(snapshot.snapshot_id);
          setTimeout(() => setCopiedId(null), 2000);
        })
        .catch((err) => {
          console.error("Clipboard API failed, falling back", err);
          fallbackCopyText(query, snapshot.snapshot_id);
        });
    } else {
      fallbackCopyText(query, snapshot.snapshot_id);
    }
  };

  const handlePurge = async () => {
    if (!isTableDetailsActive) return;
    let olderThanMs = Date.now();
    if (purgeOption === '1h') {
      olderThanMs -= 60 * 60 * 1000;
    } else if (purgeOption === '1d') {
      olderThanMs -= 24 * 60 * 60 * 1000;
    } else if (purgeOption === '7d') {
      olderThanMs -= 7 * 24 * 60 * 60 * 1000;
    } else if (purgeOption === 'custom') {
      if (!customPurgeDate) {
        setPurgeStatusMessage({ type: 'error', text: 'Please select a custom date and time.' });
        return;
      }
      olderThanMs = new Date(customPurgeDate).getTime();
    }

    setIsPurging(true);
    setPurgeStatusMessage(null);
    try {
      const res = await expireSnapshots(catalog, database, schema, table, olderThanMs);
      if (res.status === 'success') {
        setPurgeStatusMessage({ type: 'success', text: 'Historical snapshots purged successfully!' });
        setTimeout(() => {
          setIsPurgeModalOpen(false);
          setPurgeStatusMessage(null);
          loadTableSnapshots();
        }, 1500);
      } else {
        setPurgeStatusMessage({ type: 'error', text: res.message || 'Purge failed.' });
      }
    } catch (err: any) {
      setPurgeStatusMessage({ type: 'error', text: err.message || 'Failed to purge snapshots.' });
    } finally {
      setIsPurging(false);
    }
  };

  const getResourceIcon = (level: number, itemName: string, isLast: boolean) => {
    const lower = itemName.toLowerCase();
    // Extensible for future file browsing
    if (lower.endsWith('.parquet')) {
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#059669" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
          <polyline points="14 2 14 8 20 8"/>
          <line x1="16" y1="13" x2="8" y2="13"/>
          <line x1="16" y1="17" x2="8" y2="17"/>
        </svg>
      );
    }
    if (lower.endsWith('.csv')) {
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#D97706" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
          <polyline points="14 2 14 8 20 8"/>
        </svg>
      );
    }
    if (lower.endsWith('.json')) {
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#7C3AED" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <polyline points="4 7 4 4 20 4 20 7"/>
          <line x1="9" y1="20" x2="15" y2="20"/>
          <line x1="12" y1="4" x2="12" y2="20"/>
        </svg>
      );
    }
    if (lower.endsWith('.pdf')) {
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#DC2626" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
          <polyline points="14 2 14 8 20 8"/>
        </svg>
      );
    }
    if (lower.endsWith('.png') || lower.endsWith('.jpg') || lower.endsWith('.jpeg')) {
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
          <circle cx="8.5" cy="8.5" r="1.5"/>
          <polyline points="21 15 16 10 5 21"/>
        </svg>
      );
    }

    if (level === 0) {
      // Catalog / Root Storage
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <ellipse cx="12" cy="5" rx="9" ry="3"/>
          <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/>
          <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>
        </svg>
      );
    }
    if (level === 1) {
      // Database / Storage Container
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#475569" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-2 2Zm0 0a2 2 0 0 1-2-2v-9c0-1.1.9-2 2-2h2"/>
          <path d="M18 14h-8"/>
          <path d="M15 18h-5"/>
        </svg>
      );
    }
    if (level === 2) {
      if (is3TierCatalog && isLast) {
        return (
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
            <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
            <line x1="3" y1="9" x2="21" y2="9"/>
            <line x1="3" y1="15" x2="21" y2="15"/>
            <line x1="12" y1="9" x2="12" y2="21"/>
          </svg>
        );
      }
      return (
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#64748B" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/>
        </svg>
      );
    }
    // Level 3 / Table Level
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
        <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
        <line x1="3" y1="9" x2="21" y2="9"/>
        <line x1="3" y1="15" x2="21" y2="15"/>
        <line x1="12" y1="9" x2="12" y2="21"/>
      </svg>
    );
  };

  const renderBreadcrumbs = () => {
    return (
      <nav aria-label="Breadcrumb" style={styles.breadcrumbHeader}>
        <button
          onClick={() => { setExplorerPath([]); setFilterText(''); }}
          style={explorerPath.length === 0 ? styles.breadcrumbActiveChip : styles.breadcrumbChip}
          title={t('catalog.explorerTitle', 'Catalogs')}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
            <ellipse cx="12" cy="5" rx="9" ry="3"/>
            <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/>
            <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>
          </svg>
          <span style={styles.breadcrumbChipText}>{t('catalog.explorerTitle', 'Catalogs')}</span>
        </button>

        {explorerPath.map((item, idx) => {
          const isLast = idx === explorerPath.length - 1;
          const targetPath = explorerPath.slice(0, idx + 1);
          return (
            <React.Fragment key={idx}>
              <span style={styles.breadcrumbChevron}>
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="9 18 15 12 9 6"/>
                </svg>
              </span>
              <button
                onClick={() => {
                  if (!isLast) {
                    setExplorerPath(targetPath);
                    setFilterText('');
                  }
                }}
                style={isLast ? styles.breadcrumbActiveChip : styles.breadcrumbChip}
                title={item}
              >
                {getResourceIcon(idx, item, isLast)}
                <span style={styles.breadcrumbChipText}>{item}</span>
              </button>
            </React.Fragment>
          );
        })}
      </nav>
    );
  };

  // Rendering Levels
  const renderCatalogList = () => {
    const filtered = catalogs.filter((name) => name.toLowerCase().includes(filterText.toLowerCase()));
    return (
      <div style={styles.gridContainer}>
        {filtered.map((catName) => (
          <div
            key={catName}
            onClick={() => { setExplorerPath([catName]); setFilterText(''); }}
            style={styles.card}
          >
            <div style={{ ...styles.cardIconBox, backgroundColor: '#EFF6FF' }}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
                <line x1="9" y1="3" x2="9" y2="21"/>
                <line x1="15" y1="3" x2="15" y2="21"/>
                <line x1="3" y1="9" x2="21" y2="9"/>
                <line x1="3" y1="15" x2="21" y2="15"/>
              </svg>
            </div>
            <div style={styles.cardInfo}>
              <h4 style={styles.cardTitle}>{catName}</h4>
            </div>
          </div>
        ))}
      </div>
    );
  };

  const renderDatabaseList = () => {
    const filtered = databases.filter((name) => name.toLowerCase().includes(filterText.toLowerCase()));
    return (
      <div style={styles.gridContainer}>
        {filtered.map((dbName) => (
          <div
            key={dbName}
            onClick={() => { setExplorerPath([explorerPath[0], dbName]); setFilterText(''); }}
            style={styles.card}
          >
            <div style={{ ...styles.cardIconBox, backgroundColor: '#F0FDF4' }}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#16A34A" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>
              </svg>
            </div>
            <div style={styles.cardInfo}>
              <h4 style={styles.cardTitle}>{dbName}</h4>
            </div>
          </div>
        ))}
      </div>
    );
  };

  const renderSchemaList = () => {
    const filtered = schemas.filter((name) => name.toLowerCase().includes(filterText.toLowerCase()));
    return (
      <div style={styles.gridContainer}>
        {filtered.map((schemaName) => (
          <div
            key={schemaName}
            onClick={() => { setExplorerPath([explorerPath[0], explorerPath[1], schemaName]); setFilterText(''); }}
            style={styles.card}
          >
            <div style={{ ...styles.cardIconBox, backgroundColor: '#EFF6FF' }}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>
              </svg>
            </div>
            <div style={styles.cardInfo}>
              <h4 style={styles.cardTitle}>{schemaName}</h4>
            </div>
          </div>
        ))}
      </div>
    );
  };

  const renderTableList = () => {
    const filtered = tables.filter((t) => t.name.toLowerCase().includes(filterText.toLowerCase()));
    return (
      <div style={styles.gridContainer}>
        {filtered.map((tbl) => (
          <div
            key={tbl.name}
            onClick={() => { 
              if (is3TierCatalog) {
                setExplorerPath([explorerPath[0], explorerPath[1], tbl.name]); 
              } else {
                setExplorerPath([explorerPath[0], explorerPath[1], explorerPath[2], tbl.name]); 
              }
              setFilterText(''); 
            }}
            style={styles.card}
          >
            <div style={{ ...styles.cardIconBox, backgroundColor: '#FFF7ED' }}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#EA580C" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
                <line x1="3" y1="9" x2="21" y2="9"/>
                <line x1="3" y1="15" x2="21" y2="15"/>
                <line x1="12" y1="9" x2="12" y2="21"/>
              </svg>
            </div>
            <div style={styles.cardInfo}>
              <h4 style={styles.cardTitle}>{tbl.name}</h4>
            </div>
          </div>
        ))}
      </div>
    );
  };

  const getResourceBadge = () => {
    const activeCatalog = (explorerPath[0] || '').toLowerCase().trim();
    const tableName = (is3TierCatalog ? explorerPath[2] : explorerPath[3]) || '';
    const lowerName = tableName.toLowerCase();

    // Extensible for future file types (CSV, Parquet, JSON, PDF, JPG, PNG)
    if (lowerName.endsWith('.parquet')) {
      return (
        <span style={styles.badgeParquet}>
          <span style={styles.badgeDotGreen}>●</span> PARQUET FILE
        </span>
      );
    }
    if (lowerName.endsWith('.csv')) {
      return (
        <span style={styles.badgeCsv}>
          <span style={styles.badgeDotAmber}>●</span> CSV FILE
        </span>
      );
    }
    if (lowerName.endsWith('.json')) {
      return (
        <span style={styles.badgeJson}>
          <span style={styles.badgeDotPurple}>●</span> JSON FILE
        </span>
      );
    }
    if (lowerName.endsWith('.pdf')) {
      return (
        <span style={styles.badgePdf}>
          <span style={styles.badgeDotRed}>●</span> PDF DOCUMENT
        </span>
      );
    }
    if (lowerName.endsWith('.png') || lowerName.endsWith('.jpg') || lowerName.endsWith('.jpeg')) {
      return (
        <span style={styles.badgeImage}>
          <span style={styles.badgeDotBlue}>●</span> IMAGE FILE
        </span>
      );
    }

    if (activeCatalog === 'excalake' || activeCatalog === 'excaflake' || activeCatalog === 'polaris' || activeCatalog === 'local-polaris') {
      return (
        <span style={styles.badgeIceberg}>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
            <polygon points="12 2 2 7 12 12 22 7 12 2"/>
            <polyline points="2 17 12 22 22 17"/>
            <polyline points="2 12 12 17 22 12"/>
          </svg>
          Iceberg Table
        </span>
      );
    }

    const matched = remoteNamespaces.find(
      (ns) => ns.name.toLowerCase().trim() === activeCatalog
    );
    if (matched) {
      const type = matched.type.toLowerCase().trim();
      return (
        <span style={styles.badgeRelational}>
          <span style={styles.badgeDotSlate}>●</span> {`${type.toUpperCase()} Table`}
        </span>
      );
    }

    return (
      <span style={styles.badgeIceberg}>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#2563EB" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
          <polygon points="12 2 2 7 12 12 22 7 12 2"/>
          <polyline points="2 17 12 22 22 17"/>
          <polyline points="2 12 12 17 22 12"/>
        </svg>
        Iceberg Table
      </span>
    );
  };

  const renderTableDetails = () => {
    return (
      <div style={styles.detailContainer}>
        {/* Table Title and Status Header */}
        <div style={styles.tableDetailHeader}>
          <div style={styles.tableDetailTitleArea}>
            <div style={styles.tableTitleRow}>
              <h1 style={styles.tableDetailName}>
                {is3TierCatalog ? explorerPath[2] : explorerPath[3]}
              </h1>
              {getResourceBadge()}
            </div>
            <div style={styles.tableContextSubtitle}>
              <span>{explorerPath.slice(0, -1).join('  ›  ')}</span>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <button
              onClick={handleManualRefresh}
              disabled={refreshing}
              style={{
                ...styles.refreshBtn,
                opacity: refreshing ? 0.6 : 1,
                cursor: refreshing ? 'not-allowed' : 'pointer',
              }}
              title="Reload table details and sample rows"
            >
              <span className={refreshing ? 'spinning-icon' : ''}>↻</span>
            </button>
            <div ref={dropdownRef} style={{ position: 'relative' }}>
              <button
                onClick={() => setIsMenuOpen(!isMenuOpen)}
                style={styles.moreOptionsBtn}
                title="More options"
              >
                ⋮
              </button>
              {isMenuOpen && (
                <div style={styles.dropdownMenu}>
                  <button
                    onClick={handleDropTable}
                    style={styles.dropdownItemDestructive}
                  >
                    🗑️ {t('catalog.dropTable')}
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Full-Page Workspace Tabs */}
        <div style={styles.tabsHeader}>
          <button
            onClick={() => setActiveTab('schema')}
            style={activeTab === 'schema' ? styles.tabActive : styles.tab}
          >
            📋 {t('catalog.schemaColumns')}
          </button>
          <button
            onClick={() => setActiveTab('sample')}
            style={activeTab === 'sample' ? styles.tabActive : styles.tab}
          >
            📊 {t('catalog.sampleData')}
          </button>
          <button
            onClick={() => setActiveTab('history')}
            style={activeTab === 'history' ? styles.tabActive : styles.tab}
          >
            ⏱️ {t('catalog.timeTravel')}
          </button>
          <button
            onClick={() => setActiveTab('details')}
            style={activeTab === 'details' ? styles.tabActive : styles.tab}
          >
            ⚙️ {t('catalog.details')}
          </button>
        </div>

        {/* Tab Content Display */}
        <div style={styles.tabContentArea}>
          {activeTab === 'schema' && (
            <div style={styles.tableWrapper}>
              <table style={styles.table}>
                <thead>
                  <tr>
                    <th style={styles.th}>{t('catalog.columnName')}</th>
                    <th style={styles.th}>{t('catalog.dataType')}</th>
                    <th style={styles.th}>{t('catalog.isNullable')}</th>
                    <th style={styles.th}>{t('catalog.primaryKey', 'Primary Key')}</th>
                  </tr>
                </thead>
                <tbody>
                  {columns.map((col, idx) => (
                    <tr key={idx} style={idx % 2 === 0 ? styles.trOdd : styles.trEven}>
                      <td style={styles.td}><strong>{col.name}</strong></td>
                      <td style={{ ...styles.td, fontFamily: 'monospace', color: '#10B981' }}>{col.data_type}</td>
                      <td style={styles.td}>{col.is_nullable ? t('catalog.nullableYes') : t('catalog.nullableNo')}</td>
                      <td style={styles.td}>{col.name.toLowerCase() === 'id' || col.name.toLowerCase() === 'product_id' ? '🔑 ' + t('catalog.nullableYes') : '--'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {activeTab === 'sample' && (
            realSampleData.length === 0 ? (
              <div style={{ padding: '40px 0', textAlign: 'center', color: '#94A3B8' }}>{t('catalog.noSampleData')}</div>
            ) : (
              <div style={styles.tableWrapper}>
                <table style={styles.table}>
                  <thead>
                    <tr>
                      {columns.map((col) => (
                        <th key={col.name} style={styles.th}>{col.name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {realSampleData.map((row, idx) => (
                      <tr key={idx} style={idx % 2 === 0 ? styles.trOdd : styles.trEven}>
                        {columns.map((col) => (
                          <td key={col.name} style={styles.td}>{row[col.name]}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}

          {activeTab === 'history' && (
            <div style={styles.historyFlexContainer}>
              {snapshotsLoading ? (
                <div style={{ padding: '40px 0', textAlign: 'center', color: '#94A3B8', flex: 1 }}>{t('catalog.loadingSnapshots')}</div>
              ) : snapshotsError ? (
                <div style={{ ...styles.statusError, flex: 1 }}>{snapshotsError}</div>
              ) : snapshots.length === 0 ? (
                <div style={{ padding: '40px 0', textAlign: 'center', color: '#94A3B8', flex: 1 }}>{t('catalog.noSnapshots')}</div>
              ) : (
                <>
                  {/* Left Side: Compact History Table */}
                  <div style={styles.historyTableArea}>
                    <div style={styles.tableWrapper}>
                      <table style={styles.table}>
                        <thead>
                          <tr>
                            <th style={styles.th}>{t('catalog.committedAt')}</th>
                            <th style={styles.th}>{t('catalog.operation')}</th>
                            <th style={styles.th}>Changes</th>
                            <th style={styles.th}>{t('catalog.snapshotId')}</th>
                            <th style={{ ...styles.th, textAlign: 'right' }}>SQL</th>
                          </tr>
                        </thead>
                        <tbody>
                          {snapshots.slice((snapshotPage - 1) * 10, snapshotPage * 10).map((snap, idx) => {
                            const isRowSelected = selectedSnapshot?.snapshot_id === snap.snapshot_id;
                            const rowStyle = idx % 2 === 0 ? styles.trOdd : styles.trEven;
                            const combinedStyle = isRowSelected ? { ...rowStyle, ...styles.activeRow } : rowStyle;
                            
                            // Format concise changes summary
                            const getConciseChanges = (summary: Record<string, string>) => {
                              const addedRecs = summary['added-records'];
                              const deletedRecs = summary['deleted-records'] || summary['removed-records'];
                              const addedFiles = summary['added-data-files'];
                              const addedSize = summary['added-files-size'];
                              
                              const parts: string[] = [];
                              if (addedRecs && addedRecs !== '0') {
                                parts.push(`+${Number(addedRecs).toLocaleString()} records`);
                              }
                              if (deletedRecs && deletedRecs !== '0') {
                                parts.push(`-${Number(deletedRecs).toLocaleString()} records`);
                              }
                              if (addedFiles && addedFiles !== '0') {
                                const kb = (Number(addedSize) / 1024).toFixed(1);
                                parts.push(`+${addedFiles} file${Number(addedFiles) > 1 ? 's' : ''} · ${kb} KB`);
                              }
                              if (parts.length === 0) {
                                if (summary['total-records'] && summary['total-records'] !== '0') {
                                  return `Total: ${Number(summary['total-records']).toLocaleString()} records`;
                                }
                                return 'No changes';
                              }
                              return parts.join(' · ');
                            };

                            return (
                              <tr 
                                key={snap.snapshot_id} 
                                style={{ ...combinedStyle, cursor: 'pointer' }}
                                onClick={() => setSelectedSnapshot(snap)}
                              >
                                <td style={styles.td}>
                                  {new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(snap.timestamp_ms))}
                                </td>
                                <td style={styles.td}>
                                  <span style={getOperationBadgeStyle(snap.operation)}>
                                    {snap.operation}
                                  </span>
                                </td>
                                <td style={{ ...styles.td, fontSize: '12.5px', color: '#475569' }}>
                                  {getConciseChanges(snap.summary || {})}
                                </td>
                                <td style={{ ...styles.td, fontFamily: 'monospace', color: '#64748B', maxWidth: '180px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={snap.snapshot_id}>
                                  {snap.snapshot_id}
                                </td>
                                <td style={{ ...styles.td, textAlign: 'right' }} onClick={(e) => e.stopPropagation()}>
                                  <button
                                    onClick={() => handleCopySQL(snap)}
                                    style={styles.copyQueryBtn}
                                  >
                                    {copiedId === snap.snapshot_id ? '✓ ' + t('catalog.copySuccess') : '📋 ' + t('catalog.copySql')}
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>

                    {/* Pagination Bar */}
                    {snapshots.length > 10 && (
                      <div style={styles.paginationBar}>
                        <button
                          disabled={snapshotPage === 1}
                          onClick={() => setSnapshotPage(p => Math.max(p - 1, 1))}
                          style={snapshotPage === 1 ? styles.pagerBtnDisabled : styles.pagerBtn}
                        >
                          ◀ Prev
                        </button>
                        <span style={styles.pagerLabel}>
                          Page {snapshotPage} of {Math.ceil(snapshots.length / 10)}
                        </span>
                        <button
                          disabled={snapshotPage >= Math.ceil(snapshots.length / 10)}
                          onClick={() => setSnapshotPage(p => Math.min(p + 1, Math.ceil(snapshots.length / 10)))}
                          style={snapshotPage >= Math.ceil(snapshots.length / 10) ? styles.pagerBtnDisabled : styles.pagerBtn}
                        >
                          Next ▶
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Right Side: Snapshot Details Drawer */}
                  {selectedSnapshot && (
                    <div style={styles.detailDrawer}>
                      <div style={styles.drawerHeader}>
                        <h4 style={styles.drawerTitle}>Snapshot</h4>
                        <button 
                          onClick={() => setSelectedSnapshot(null)} 
                          style={styles.drawerCloseBtn}
                        >
                          ✕
                        </button>
                      </div>
                      
                      <div style={styles.drawerSection}>
                        <span style={styles.cardLabel}>{t('catalog.snapshotId')}</span>
                        <strong style={{ ...styles.cardValue, fontSize: '11px', wordBreak: 'break-all' }}>
                          {selectedSnapshot.snapshot_id}
                        </strong>
                      </div>

                      <div style={styles.drawerSection}>
                        <span style={styles.cardLabel}>{t('catalog.committedAt')}</span>
                        <strong style={{ ...styles.cardValue, fontSize: '13px' }}>
                          {new Date(selectedSnapshot.timestamp_ms).toLocaleString()}
                        </strong>
                      </div>

                      <div style={styles.drawerSection}>
                        <span style={styles.cardLabel}>{t('catalog.operation')}</span>
                        <div style={{ marginTop: '4px' }}>
                          <span style={getOperationBadgeStyle(selectedSnapshot.operation)}>
                            {selectedSnapshot.operation}
                          </span>
                        </div>
                      </div>

                      {selectedSnapshot.append_metadata && (
                        <div style={{ ...styles.drawerSection, borderTop: '1px solid #E2E8F0', paddingTop: '12px' }}>
                          <span style={styles.drawerSubTitle}>Append Metadata</span>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                            <div style={styles.drawerMetricRow}>
                              <span style={styles.drawerMetricKey}>Append Type</span>
                              <strong style={{ ...styles.drawerMetricValue, textTransform: 'capitalize' }}>
                                {selectedSnapshot.append_metadata.type}
                              </strong>
                            </div>
                            {selectedSnapshot.append_metadata.type === 'table' && (
                              <>
                                <div style={styles.drawerMetricRow}>
                                  <span style={styles.drawerMetricKey}>Incremental Column</span>
                                  <strong style={styles.drawerMetricValue}>
                                    {selectedSnapshot.append_metadata.column}
                                  </strong>
                                </div>
                                <div style={styles.drawerMetricRow}>
                                  <span style={styles.drawerMetricKey}>Last Value</span>
                                  <strong style={styles.drawerMetricValue}>
                                    {selectedSnapshot.append_metadata.last_value}
                                  </strong>
                                </div>
                                <div style={styles.drawerMetricRow}>
                                  <span style={styles.drawerMetricKey}>Filter</span>
                                  <strong style={styles.drawerMetricValue}>
                                    {selectedSnapshot.append_metadata.filter}
                                  </strong>
                                </div>
                              </>
                            )}
                            {selectedSnapshot.append_metadata.type === 'csv' && (
                              <div style={styles.drawerMetricRow}>
                                <span style={styles.drawerMetricKey}>Last File</span>
                                <strong style={styles.drawerMetricValue} title={selectedSnapshot.append_metadata.last_file}>
                                  {selectedSnapshot.append_metadata.last_file}
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      )}

                      <div style={{ ...styles.drawerSection, borderTop: '1px solid #E2E8F0', paddingTop: '12px' }}>
                        <span style={styles.drawerSubTitle}>Summary Metrics</span>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                          {Object.entries(selectedSnapshot.summary || {})
                            .filter(([k]) => k !== 'excalake.append.metadata')
                            .map(([k, v]) => (
                              <div key={k} style={styles.drawerMetricRow}>
                                <span style={styles.drawerMetricKey}>{k.replace(/-/g, ' ')}</span>
                                <strong style={styles.drawerMetricValue}>{v}</strong>
                              </div>
                            ))}
                        </div>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {activeTab === 'details' && (
            <div style={styles.detailsGrid}>
              <div style={styles.detailCard}>
                <span style={styles.cardLabel}>Catalog Namespace Identifier</span>
                <strong style={styles.cardValue}>
                  {is3TierCatalog ? `${catalog}.${database}.${table}` : `${catalog}.${database}.${schema}.${table}`}
                </strong>
              </div>
              <div style={styles.detailCard}>
                <span style={styles.cardLabel}>Schema Columns Count</span>
                <strong style={styles.cardValue}>{t('transfer.rowsCount', { count: columns.length })}</strong>
              </div>
            </div>
          )}
        </div>
      </div>
    );
  };

  const getOperationBadgeStyle = (op: string) => {
    const normalizedOp = op.toUpperCase();
    if (normalizedOp === 'APPEND') {
      return { backgroundColor: '#DCFCE7', color: '#15803D', padding: '2px 8px', borderRadius: '12px', fontSize: '11px', fontWeight: 600 };
    }
    if (normalizedOp === 'OVERWRITE') {
      return { backgroundColor: '#EFF6FF', color: '#1E40AF', padding: '2px 8px', borderRadius: '12px', fontSize: '11px', fontWeight: 600 };
    }
    return { backgroundColor: '#F1F5F9', color: '#475569', padding: '2px 8px', borderRadius: '12px', fontSize: '11px', fontWeight: 600 };
  };

  return (
    <div style={responsiveDetailPanel}>
      {/* Redesigned Breadcrumbs Navigator */}
      {renderBreadcrumbs()}

      {/* Catalog view controls */}
      {((!is3TierCatalog && explorerPath.length < 4) || (is3TierCatalog && explorerPath.length < 3)) && (
        <div style={styles.viewHeader}>
          <div>
            <h2 style={styles.mainTitle}>
              {explorerPath.length === 0 && t('catalog.explorerTitle')}
              {explorerPath.length === 1 && (isOracle ? `Services in ${explorerPath[0]}` : `Databases in ${explorerPath[0]}`)}
              {explorerPath.length === 2 && (is3TierCatalog ? `Tables in ${explorerPath[0]} / ${explorerPath[1]}` : (isOracle ? `Owners in ${explorerPath[0]} / ${explorerPath[1]}` : `Schemas in ${explorerPath[0]} / ${explorerPath[1]}`))}
              {explorerPath.length === 3 && (isOracle ? `Tables under ${explorerPath[0]} / ${explorerPath[1]} / ${explorerPath[2]}` : t('catalog.tablesUnder', { catalog: explorerPath[0], schema: explorerPath[2] }))}
            </h2>
          </div>
          
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <button
              onClick={handleManualRefresh}
              disabled={refreshing}
              style={{
                ...styles.refreshBtn,
                opacity: refreshing ? 0.6 : 1,
                cursor: refreshing ? 'not-allowed' : 'pointer',
              }}
              title={t('common.refresh')}
            >
              <span className={refreshing ? 'spinning-icon' : ''}>↻</span>
            </button>
            <div style={styles.searchContainer}>
              <input
                type="text"
                placeholder={t('catalog.searchPlaceholder')}
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                style={styles.searchInput}
              />
            </div>
          </div>
        </div>
      )}

      {/* Error display */}
      {explorerError && (
        <div style={styles.statusError}>
          <strong>{t('catalog.retrievalFailure')}:</strong> {explorerError}
        </div>
      )}

      {/* Loader indicator */}
      {explorerLoading ? (
        <div style={{ padding: '60px 0', textAlign: 'center', color: '#94A3B8' }}>
          {t('catalog.loadingMetadata')}
        </div>
      ) : (
        <div>
          {explorerPath.length === 0 && renderCatalogList()}
          {explorerPath.length === 1 && renderDatabaseList()}
          {explorerPath.length === 2 && (is3TierCatalog ? renderTableList() : renderSchemaList())}
          {explorerPath.length === 3 && (is3TierCatalog ? renderTableDetails() : renderTableList())}
          {explorerPath.length === 4 && !is3TierCatalog && renderTableDetails()}
        </div>
      )}

      {/* Expire Snapshots Maintenance Modal */}
      {isPurgeModalOpen && (
        <div style={styles.modalOverlay}>
          <div style={styles.modalCard}>
            <div style={styles.modalHeader}>
              <h3 style={styles.modalTitle}>{t('catalog.expireSnapshotsTitle')}</h3>
              <button onClick={() => setIsPurgeModalOpen(false)} style={styles.modalCloseBtn}>×</button>
            </div>
            <div style={styles.modalBody}>
              <p style={styles.modalDesc}>
                {t('catalog.expireSnapshotsDesc')}
              </p>
              
              <div style={styles.fieldGroup}>
                <span style={styles.fieldLabel}>{t('catalog.purgeThreshold')}</span>
                <select
                  value={purgeOption}
                  onChange={(e: any) => setPurgeOption(e.target.value)}
                  style={styles.modalSelect}
                >
                  <option value="1h">{t('catalog.oneHour')}</option>
                  <option value="1d">{t('catalog.oneDay')}</option>
                  <option value="7d">{t('catalog.sevenDays')}</option>
                  <option value="custom">{t('catalog.customOption')}</option>
                </select>
              </div>

              {purgeOption === 'custom' && (
                <div style={styles.fieldGroup}>
                  <span style={styles.fieldLabel}>{t('catalog.customExpirationDate', 'Custom Expiration Date')}</span>
                  <input
                    type="datetime-local"
                    value={customPurgeDate}
                    onChange={(e) => setCustomPurgeDate(e.target.value)}
                    style={styles.modalInput}
                  />
                </div>
              )}

              {purgeStatusMessage && (
                <div style={purgeStatusMessage.type === 'success' ? styles.statusSuccess : styles.statusError}>
                  {purgeStatusMessage.text}
                </div>
              )}
            </div>
            <div style={styles.modalFooter}>
              <button
                onClick={() => setIsPurgeModalOpen(false)}
                style={styles.cancelBtn}
                disabled={isPurging}
              >
                {t('common.cancel')}
              </button>
              <button
                onClick={handlePurge}
                style={styles.confirmPurgeBtn}
                disabled={isPurging}
              >
                {isPurging ? t('catalog.purgingBtn') : t('catalog.purgeConfirmBtn')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

// Clean styling tokens
const styles: { [key: string]: React.CSSProperties } = {
  detailPanel: {
    backgroundColor: 'transparent',
    flex: 1,
    display: 'flex',
    flexDirection: 'column',
    overflowY: 'auto',
    height: '100%',
    boxSizing: 'border-box',
    width: '100%',
  },
  breadcrumbHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    flexWrap: 'wrap',
    marginBottom: '20px',
    borderBottom: '1px solid #E2E8F0',
    paddingBottom: '14px',
    boxSizing: 'border-box',
  },
  breadcrumbChip: {
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    padding: '4px 8px',
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
    fontSize: '12px',
    fontWeight: 500,
    color: '#475569',
    cursor: 'pointer',
    outline: 'none',
    transition: 'all 120ms ease',
    textDecoration: 'none',
    fontFamily: 'inherit',
    boxSizing: 'border-box',
  },
  breadcrumbActiveChip: {
    backgroundColor: '#EFF6FF',
    border: '1px solid #BFDBFE',
    borderRadius: '6px',
    padding: '4px 8px',
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
    fontSize: '12px',
    fontWeight: 600,
    color: '#1D4ED8',
    cursor: 'default',
    outline: 'none',
    textDecoration: 'none',
    fontFamily: 'inherit',
    boxSizing: 'border-box',
  },
  breadcrumbChipText: {
    maxWidth: '220px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    lineHeight: '1.2',
  },
  breadcrumbChevron: {
    color: '#94A3B8',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    userSelect: 'none',
  },
  viewHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '16px',
    marginBottom: '24px',
  },
  mainTitle: {
    margin: '0 0 4px 0',
    fontSize: '20px',
    fontWeight: 700,
    color: '#0F172A',
  },
  mainSubtitle: {
    margin: 0,
    fontSize: '13px',
    color: '#475569', // Symmetrically update to darker gray for better high-contrast hierarchy
  },
  searchContainer: {
    minWidth: '240px',
  },
  searchInput: {
    width: '100%',
    padding: '8px 12px',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    fontSize: '13.5px',
    color: '#0F172A',
    outline: 'none',
    backgroundColor: '#F8FAFC',
    boxSizing: 'border-box',
  },
  refreshBtn: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    color: '#475569',
    width: '32px',
    height: '32px',
    borderRadius: '50%',
    fontSize: '14px',
    fontWeight: 600,
    cursor: 'pointer',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    transition: 'all 150ms ease',
    boxShadow: '0 1px 2px rgba(0, 0, 0, 0.05)',
    padding: 0,
    outline: 'none',
  },
  gridContainer: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))',
    gap: '16px',
    paddingBottom: '24px',
  },
  card: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '12px',
    padding: '16px',
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    cursor: 'pointer',
    transition: 'transform 150ms ease, box-shadow 150ms ease',
    boxSizing: 'border-box',
  },
  cardIconBox: {
    width: '48px',
    height: '48px',
    borderRadius: '10px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  cardInfo: {
    flex: 1,
    minWidth: 0,
  },
  cardTitle: {
    margin: '0 0 4px 0',
    fontSize: '14.5px',
    fontWeight: 600,
    color: '#0F172A',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  },
  cardDesc: {
    margin: 0,
    fontSize: '12px',
    color: '#475569', // Symmetrically update to darker gray for better high-contrast hierarchy
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  },
  detailContainer: {
    display: 'flex',
    flexDirection: 'column',
    gap: '20px',
  },
  tableDetailHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    flexWrap: 'wrap',
    gap: '16px',
    paddingBottom: '16px',
    borderBottom: '1px solid #E2E8F0',
    marginBottom: '8px',
  },
  tableDetailTitleArea: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  tableTitleRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    flexWrap: 'wrap',
  },
  tableDetailName: {
    margin: 0,
    fontSize: '24px',
    fontWeight: 700,
    color: '#0F172A',
    letterSpacing: '-0.3px',
    lineHeight: '1.2',
  },
  tableContextSubtitle: {
    fontSize: '12px',
    color: '#64748B',
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    fontWeight: 500,
  },
  tableDetailTag: {
    fontSize: '10px',
    fontWeight: 700,
    color: '#EA580C',
    backgroundColor: '#FFF7ED',
    padding: '2px 8px',
    borderRadius: '12px',
    letterSpacing: '0.5px',
  },
  badgeIceberg: {
    backgroundColor: '#EFF6FF',
    color: '#1E40AF',
    border: '1px solid #BFDBFE',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
    letterSpacing: '0.1px',
  },
  badgeParquet: {
    backgroundColor: '#F0FDF4',
    color: '#166534',
    border: '1px solid #BBF7D0',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgeCsv: {
    backgroundColor: '#FEF3C7',
    color: '#92400E',
    border: '1px solid #FDE68A',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgeJson: {
    backgroundColor: '#F3E8FF',
    color: '#6B21A8',
    border: '1px solid #E9D5FF',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgePdf: {
    backgroundColor: '#FEE2E2',
    color: '#991B1B',
    border: '1px solid #FECACA',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgeImage: {
    backgroundColor: '#F1F5F9',
    color: '#334155',
    border: '1px solid #CBD5E1',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgeRelational: {
    backgroundColor: '#F8FAFC',
    color: '#334155',
    border: '1px solid #E2E8F0',
    padding: '3px 9px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '5px',
  },
  badgeDotGreen: { color: '#16A34A', fontSize: '9px' },
  badgeDotAmber: { color: '#D97706', fontSize: '9px' },
  badgeDotPurple: { color: '#9333EA', fontSize: '9px' },
  badgeDotRed: { color: '#DC2626', fontSize: '9px' },
  badgeDotBlue: { color: '#2563EB', fontSize: '9px' },
  badgeDotSlate: { color: '#64748B', fontSize: '9px' },
  maintenanceBtn: {
    backgroundColor: '#F1F5F9',
    border: '1px solid #E2E8F0',
    color: '#475569',
    padding: '8px 16px',
    borderRadius: '8px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 150ms ease',
  },
  moreOptionsBtn: {
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    color: '#475569',
    width: '36px',
    height: '36px',
    borderRadius: '50%',
    fontSize: '20px',
    fontWeight: 'bold',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    transition: 'background-color 150ms ease, border-color 150ms ease',
    outline: 'none',
    boxShadow: '0 1px 2px rgba(0, 0, 0, 0.05)',
  },
  dropdownMenu: {
    position: 'absolute' as 'absolute',
    top: '42px',
    right: '0',
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    boxShadow: '0 4px 12px rgba(0, 0, 0, 0.08)',
    padding: '4px',
    minWidth: '140px',
    zIndex: 1000,
    display: 'flex',
    flexDirection: 'column' as 'column',
  },
  dropdownItemDestructive: {
    backgroundColor: 'transparent',
    border: 'none',
    color: '#DC2626',
    padding: '8px 12px',
    borderRadius: '6px',
    fontSize: '13px',
    fontWeight: 600,
    textAlign: 'left' as 'left',
    cursor: 'pointer',
    width: '100%',
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    transition: 'background-color 150ms ease',
  },
  tabsHeader: {
    display: 'flex',
    gap: '8px',
    borderBottom: '1px solid #E2E8F0',
    paddingBottom: '2px',
    boxSizing: 'border-box',
    overflowX: 'auto',
  },
  tab: {
    backgroundColor: 'transparent',
    border: 'none',
    borderBottom: '2px solid transparent',
    color: '#64748B',
    padding: '8px 16px',
    fontSize: '13.5px',
    fontWeight: 500,
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  tabActive: {
    backgroundColor: 'transparent',
    border: 'none',
    borderBottom: '2px solid #2563EB',
    color: '#2563EB',
    padding: '8px 16px',
    fontSize: '13.5px',
    fontWeight: 600,
    whiteSpace: 'nowrap',
  },
  tabContentArea: {
    paddingTop: '8px',
  },
  tableWrapper: {
    border: '1px solid #E2E8F0',
    borderRadius: '12px',
    overflow: 'hidden',
    backgroundColor: '#FFFFFF',
    maxWidth: '100%',
    boxSizing: 'border-box',
    overflowX: 'auto',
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
    padding: '12px 16px',
    fontWeight: 600,
    borderBottom: '1px solid #E2E8F0',
    whiteSpace: 'nowrap',
  },
  td: {
    padding: '12px 16px',
    borderBottom: '1px solid #E2E8F0',
    color: '#334155',
  },
  trOdd: {
    backgroundColor: '#FFFFFF',
  },
  trEven: {
    backgroundColor: '#F8FAFC',
  },
  copyQueryBtn: {
    backgroundColor: '#EFF6FF',
    border: '1px solid #BFDBFE',
    color: '#2563EB',
    padding: '4px 10px',
    borderRadius: '6px',
    fontSize: '11px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 150ms ease',
  },
  summaryChip: {
    backgroundColor: '#F1F5F9',
    color: '#475569',
    fontSize: '11px',
    padding: '2px 6px',
    borderRadius: '4px',
    border: '1px solid #E2E8F0',
  },
  detailsGrid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))',
    gap: '16px',
    marginTop: '8px',
  },
  detailCard: {
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '16px',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  cardLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
  },
  cardValue: {
    fontSize: '14px',
    color: '#0F172A',
    fontWeight: 700,
    fontFamily: 'monospace',
  },
  modalOverlay: {
    position: 'fixed',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(15, 23, 42, 0.4)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 9999,
  },
  modalCard: {
    backgroundColor: '#FFFFFF',
    borderRadius: '12px',
    boxShadow: '0 20px 25px -5px rgba(0, 0, 0, 0.1), 0 10px 10px -5px rgba(0, 0, 0, 0.04)',
    border: '1px solid #E2E8F0',
    width: '100%',
    maxWidth: '480px',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  },
  modalHeader: {
    padding: '16px 20px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  modalTitle: {
    margin: 0,
    fontSize: '16px',
    fontWeight: 700,
    color: '#0F172A',
  },
  modalCloseBtn: {
    backgroundColor: 'transparent',
    border: 'none',
    fontSize: '24px',
    color: '#94A3B8',
    cursor: 'pointer',
    padding: 0,
    lineHeight: '1',
  },
  modalBody: {
    padding: '20px',
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
  },
  modalDesc: {
    margin: 0,
    fontSize: '13px',
    color: '#475569',
    lineHeight: '1.5',
  },
  fieldGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  fieldLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#475569',
    textTransform: 'uppercase',
  },
  modalSelect: {
    padding: '8px 12px',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    fontSize: '14px',
    color: '#0F172A',
    outline: 'none',
  },
  modalInput: {
    padding: '8px 12px',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    fontSize: '14px',
    color: '#0F172A',
    outline: 'none',
  },
  modalFooter: {
    padding: '16px 20px',
    borderTop: '1px solid #E2E8F0',
    backgroundColor: '#F8FAFC',
    display: 'flex',
    justifyContent: 'flex-end',
    gap: '12px',
  },
  cancelBtn: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    color: '#475569',
    padding: '8px 16px',
    borderRadius: '8px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
  },
  confirmPurgeBtn: {
    backgroundColor: '#EF4444',
    border: 'none',
    color: '#FFFFFF',
    padding: '8px 16px',
    borderRadius: '8px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
  },
  statusSuccess: {
    backgroundColor: '#DCFCE7',
    border: '1px solid #BBF7D0',
    color: '#15803D',
    padding: '10px 12px',
    borderRadius: '6px',
    fontSize: '13px',
    fontWeight: 500,
  },
  statusError: {
    backgroundColor: '#FEE2E2',
    border: '1px solid #FDE2E2',
    color: '#B91C1C',
    padding: '10px 12px',
    borderRadius: '6px',
    fontSize: '13px',
    fontWeight: 500,
  },
  historyFlexContainer: {
    display: 'flex',
    gap: '24px',
    alignItems: 'flex-start',
    width: '100%',
    boxSizing: 'border-box',
  },
  historyTableArea: {
    flex: 1,
    minWidth: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  detailDrawer: {
    width: '260px',
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    borderRadius: '12px',
    padding: '12px',
    boxSizing: 'border-box',
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    animation: 'slideIn 150ms ease-out',
  },
  drawerHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    borderBottom: '1px solid #E2E8F0',
    paddingBottom: '8px',
  },
  drawerTitle: {
    margin: 0,
    fontSize: '11px',
    fontWeight: 700,
    color: '#0F172A',
    textTransform: 'uppercase',
    letterSpacing: '0.5px',
  },
  drawerCloseBtn: {
    backgroundColor: 'transparent',
    border: 'none',
    fontSize: '18px',
    color: '#94A3B8',
    cursor: 'pointer',
    padding: 0,
    lineHeight: '1',
  },
  drawerSection: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  drawerSubTitle: {
    margin: '0 0 4px 0',
    fontSize: '11px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
  },
  drawerMetricRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    fontSize: '13px',
    borderBottom: '1px dotted #E2E8F0',
    paddingBottom: '6px',
  },
  drawerMetricKey: {
    color: '#64748B',
    fontSize: '12px',
    textTransform: 'capitalize',
  },
  drawerMetricValue: {
    color: '#0F172A',
    fontWeight: 600,
    fontFamily: 'monospace',
    textAlign: 'right',
  },
  paginationBar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '16px',
    marginTop: '12px',
    paddingTop: '8px',
  },
  pagerBtn: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    color: '#475569',
    padding: '6px 12px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'all 150ms ease',
    boxShadow: '0 1px 2px rgba(0, 0, 0, 0.05)',
  },
  pagerBtnDisabled: {
    backgroundColor: '#F8FAFC',
    border: '1px solid #F1F5F9',
    color: '#94A3B8',
    padding: '6px 12px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'not-allowed',
  },
  pagerLabel: {
    fontSize: '13px',
    color: '#475569',
    fontWeight: 500,
  },
  activeRow: {
    backgroundColor: '#EFF6FF',
    borderLeft: '3px solid #2563EB',
  },
};

export default DatabaseExplorer;
