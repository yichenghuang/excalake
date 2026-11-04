import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { SchemaConfigurePanel } from './SchemaConfigurePanel';
import { 
  fetchAppStorages, 
  exploreStageDirectory, 
  inspectStageDirectory, 
  fetchStorageNamespaces,
  fetchDatabases,
  fetchSchemas,
  fetchTables,
  fetchSchema,
  executeIngestion,
  StageFile
} from '../services/api';

interface ColumnAdjustment {
  originalName: string;
  targetName: string;
  dataType: string;
  isNullable: boolean;
  isPrimaryKey: boolean;
}

interface TargetColumn {
  name: string;
  data_type: string;
  is_nullable: boolean;
}

interface IngestStats {
  rowCount: number;
  execTime: number;
  mode: string;
}

interface CSVImportProps {
  onViewTable?: (catalog: string, schema: string, table: string) => void;
}

export const CSVImport: React.FC<CSVImportProps> = ({ onViewTable }) => {
  const { t } = useTranslation();

  // Step Wizard state (1: Explore & Select, 2: Inspect & Adjust, 3: Execute)
  const [currentStep, setCurrentStep] = useState(1);

  // Staging explore configuration states (Step 1)
  const [locations, setLocations] = useState<string[]>([]);
  const [selectedLocation, setSelectedLocation] = useState('');
  const [subPath, setSubPath] = useState('stage/');
  const [limit, setLimit] = useState(2000);
  
  // Staging explorer data/scanning states
  const [loading, setLoading] = useState(false);
  const [scannedFiles, setScannedFiles] = useState<StageFile[]>([]);
  const [scanError, setScanError] = useState<string | null>(null);
  const [hasScanned, setHasScanned] = useState(false);
  
  // Selection states (Step 1)
  const [selectedFileNames, setSelectedFilesNames] = useState<string[]>([]);
  const [filterPattern, setFilterPattern] = useState('');
  const [filteredFiles, setFilteredFiles] = useState<StageFile[]>([]);

  // Step 2 Ingestion Mode & Target States
  const [ingestionMode, setIngestionMode] = useState<'create' | 'append'>('create');
  const isManualTabClick = useRef(false);
  const prevTargetDest = useRef('');

  const handleTargetCatalogChange = (val: string) => {
    isManualTabClick.current = false;
    setTargetCatalog(val);
  };
  const handleTargetDatabaseChange = (val: string) => {
    isManualTabClick.current = false;
    setTargetDatabase(val);
  };
  const handleTargetSchemaChange = (val: string) => {
    isManualTabClick.current = false;
    setTargetSchema(val);
  };
  const handleActiveCatalogChange = (val: string) => {
    isManualTabClick.current = false;
    setActiveCatalog(val);
  };
  const handleActiveDatabaseChange = (val: string) => {
    isManualTabClick.current = false;
    setActiveDatabase(val);
  };
  const handleActiveSchemaChange = (val: string) => {
    isManualTabClick.current = false;
    setActiveSchema(val);
  };
  const handleManualModeChange = (mode: 'create' | 'append') => {
    isManualTabClick.current = true;
    setIngestionMode(mode);
  };
  
  // Mode == "create" Target States
  const [targetCatalog, setTargetCatalog] = useState('excalake');
  const [targetDatabase, setTargetDatabase] = useState('default');
  const [targetSchema, setTargetSchema] = useState('public');
  const [targetTable, setTargetTable] = useState('');
  const [targetStorage, setTargetStorage] = useState('');
  const [forceVarchar, setForceVarchar] = useState(false);
  
  // Mode == "append" Cascading Dropdown States
  const [catalogs, setCatalogs] = useState<string[]>([]);
  const [activeCatalog, setActiveCatalog] = useState('');
  const [databases, setDatabases] = useState<string[]>([]);
  const [activeDatabase, setActiveDatabase] = useState('');
  const [schemas, setSchemas] = useState<string[]>([]);
  const [activeSchema, setActiveSchema] = useState('');
  const [tables, setTables] = useState<string[]>([]);
  const [activeTable, setActiveTable] = useState('');
  
  // Schema Inspection States
  const [inferredColumns, setInferredColumns] = useState<ColumnAdjustment[]>([]);
  const [columns, setColumns] = useState<ColumnAdjustment[]>([]);
  const [previewRows, setPreviewRows] = useState<Record<string, any>[]>([]);
  const [inspectError, setInspectError] = useState<string | null>(null);
  const [inspecting, setInspecting] = useState(false);
  
  // Target Table Schema (for append mode)
  const [targetColumns, setTargetColumns] = useState<TargetColumn[]>([]);

  // Execution Ingestion States
  const [executing, setExecuting] = useState(false);
  const [execError, setExecError] = useState<string | null>(null);
  const [execSuccess, setExecSuccess] = useState<string | null>(null);
  const [ingestStats, setIngestStats] = useState<IngestStats | null>(null);

  // Load locations on mount and when target catalog changes
  useEffect(() => {
    const activeCat = ingestionMode === 'create' ? targetCatalog : activeCatalog;
    const loadLocations = async () => {
      try {
        const list = await fetchAppStorages(activeCat || undefined);
        setLocations(list);
        if (list.length > 0) {
          if (!list.includes(selectedLocation)) {
            setSelectedLocation(list[0]);
            setTargetStorage(list[0]);
          }
        } else {
          setSelectedLocation('');
          setTargetStorage('');
        }
      } catch (err: any) {
        console.error("Failed to load storage locations:", err);
      }
    };
    loadLocations();
  }, [ingestionMode, targetCatalog, activeCatalog]);

  // Cascading Dropdowns: Load catalogs when append mode is active
  useEffect(() => {
    if (ingestionMode !== 'append') return;
    const loadCatalogs = async () => {
      try {
        const list = await fetchStorageNamespaces();
        setCatalogs(list);
        if (list.length > 0) {
          const currentCatalogClean = activeCatalog.toLowerCase().trim() || targetCatalog.toLowerCase().trim();
          const matchedCatalog = list.find((c) => c.toLowerCase().trim() === currentCatalogClean);
          if (matchedCatalog) {
            setActiveCatalog(matchedCatalog);
          } else {
            setActiveCatalog(list[0]);
          }
        }
      } catch (err: any) {
        console.error("Failed to load catalogs:", err);
      }
    };
    loadCatalogs();
  }, [ingestionMode]);

  // Cascading Dropdowns: Load databases when activeCatalog changes
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog) return;
    const loadDbs = async () => {
      try {
        const list = await fetchDatabases(activeCatalog);
        setDatabases(list);
        if (list.length > 0) {
          const currentDbClean = activeDatabase.toLowerCase().trim() || targetDatabase.toLowerCase().trim();
          const matchedDb = list.find((db) => db.toLowerCase().trim() === currentDbClean);
          if (matchedDb) {
            setActiveDatabase(matchedDb);
          } else {
            setActiveDatabase(list[0]);
          }
        } else {
          setActiveDatabase('');
          setSchemas([]);
          setActiveSchema('');
          setTables([]);
          setActiveTable('');
        }
      } catch (err: any) {
        console.error(`Failed to load databases for catalog ${activeCatalog}:`, err);
        setDatabases([]);
        setSchemas([]);
        setActiveSchema('');
        setTables([]);
        setActiveTable('');
      }
    };
    loadDbs();
  }, [activeCatalog, ingestionMode]);

  // Cascading Dropdowns: Load schemas when activeDatabase changes
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog || !activeDatabase) return;
    const loadSchemasList = async () => {
      try {
        const list = await fetchSchemas(activeCatalog, activeDatabase);
        setSchemas(list);
        if (list.length > 0) {
          const currentSchemaClean = activeSchema.toLowerCase().trim() || targetSchema.toLowerCase().trim();
          const matchedSchema = list.find((s: string) => s.toLowerCase().trim() === currentSchemaClean);
          if (matchedSchema) {
            setActiveSchema(matchedSchema);
          } else {
            setActiveSchema(list[0]);
          }
        } else {
          setActiveSchema('');
          setTables([]);
          setActiveTable('');
        }
      } catch (err: any) {
        console.error(`Failed to load schemas for database ${activeDatabase}:`, err);
        setSchemas([]);
        setTables([]);
        setActiveTable('');
      }
    };
    loadSchemasList();
  }, [activeCatalog, activeDatabase, ingestionMode]);

  // Cascading Dropdowns: Load tables when activeSchema changes
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog || !activeDatabase || !activeSchema) return;
    const loadTables = async () => {
      try {
        const list = await fetchTables(activeCatalog, activeDatabase, activeSchema);
        const names = list.map((t) => t.name);
        setTables(names);

        const candidateTable = targetTable || activeTable || '';
        const candidateClean = candidateTable.toLowerCase().trim();
        const matchedName = names.find((n) => n.toLowerCase().trim() === candidateClean);

        if (matchedName) {
          setActiveTable(matchedName);
        } else if (names.length === 0 || !isManualTabClick.current) {
          // Candidate table does not exist in this catalog/database/schema!
          // Dynamically suggest and switch to 'create' mode to prevent append failure
          setActiveTable('');
          if (candidateTable) {
            setTargetCatalog(activeCatalog);
            setTargetDatabase(activeDatabase);
            setTargetSchema(activeSchema);
            setTargetTable(candidateTable);
            prevTargetDest.current = `${activeCatalog}.${activeDatabase}.${activeSchema}.${candidateClean}`;
            setIngestionMode('create');
          }
        } else if (names.length > 0) {
          setActiveTable(names[0]);
        } else {
          setActiveTable('');
        }
      } catch (err: any) {
        console.error(`Failed to load tables for schema ${activeSchema}:`, err);
        setTables([]);
        setActiveTable('');
      }
    };
    loadTables();
  }, [activeCatalog, activeDatabase, activeSchema, ingestionMode]);

  // In Create Mode: check if candidate table exists when picking catalog, database, or schema
  useEffect(() => {
    if (currentStep !== 2 || ingestionMode !== 'create' || !targetCatalog || !targetDatabase || !targetSchema) return;
    const candidateTable = targetTable || activeTable || '';
    const candidateClean = candidateTable.toLowerCase().trim();
    if (!candidateClean) return;

    const currentDest = `${targetCatalog}.${targetDatabase}.${targetSchema}.${candidateClean}`;
    if (prevTargetDest.current === currentDest || isManualTabClick.current) {
      prevTargetDest.current = currentDest;
      return;
    }
    prevTargetDest.current = currentDest;

    let isMounted = true;
    const checkTargetExistence = async () => {
      try {
        const list = await fetchTables(targetCatalog, targetDatabase, targetSchema);
        if (!isMounted) return;
        const matched = list.find((t) => t.name.toLowerCase().trim() === candidateClean);
        if (matched) {
          // Table already exists in the selected destination! Dynamically switch to 'append' mode
          setActiveCatalog(targetCatalog);
          setActiveDatabase(targetDatabase);
          setActiveSchema(targetSchema);
          setActiveTable(matched.name);
          setIngestionMode('append');
        }
      } catch {
        // Destination does not exist or network error -> keep create mode
      }
    };

    checkTargetExistence();
    return () => {
      isMounted = false;
    };
  }, [currentStep, targetCatalog, targetDatabase, targetSchema, targetTable, ingestionMode]);

  // Fetch Target Table Schema (for append mode mapping)
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog || !activeDatabase || !activeSchema || !activeTable) {
      setTargetColumns([]);
      return;
    }
    const loadTableSchema = async () => {
      try {
        const details = await fetchSchema(activeCatalog, activeDatabase, activeSchema, activeTable);
        if (details && details.schema) {
          setTargetColumns(details.schema);
        }
      } catch (err: any) {
        console.error(`Failed to fetch schema for target table ${activeTable}:`, err);
        setTargetColumns([]);
      }
    };
    loadTableSchema();
  }, [activeCatalog, activeDatabase, activeSchema, activeTable, ingestionMode]);

  // Symmetrically restore pristine DuckDB inferred types when switching to create mode
  useEffect(() => {
    if (ingestionMode === 'create' && inferredColumns.length > 0) {
      setColumns(inferredColumns);
    }
  }, [ingestionMode, inferredColumns]);

  // Symmetrically auto-map matching columns in append mode from the pristine inferred columns list
  useEffect(() => {
    if (ingestionMode !== 'append' || inferredColumns.length === 0 || targetColumns.length === 0) return;
    setColumns(
      inferredColumns.map((col) => {
        const matched = targetColumns.find(
          (tCol) => tCol.name.toLowerCase().trim() === col.originalName.toLowerCase().trim()
        );
        if (matched) {
          return {
            ...col,
            targetName: matched.name,
            dataType: matched.data_type
          };
        }
        return {
          ...col,
          targetName: '', // Skip column if no matching destination column is mapped
          dataType: 'STRING'
        };
      })
    );
  }, [targetColumns, inferredColumns, ingestionMode]);

  // Update filtered list when filterPattern or scannedFiles changes
  useEffect(() => {
    if (!filterPattern.trim()) {
      setFilteredFiles(scannedFiles);
      return;
    }
    const cleanPattern = filterPattern.trim().toLowerCase();
    
    // Support simple wildcard/glob simulation (*.csv, *transactions*)
    const isWildcard = cleanPattern.includes('*');
    if (isWildcard) {
      const regexStr = '^' + cleanPattern.split('*').map(s => s.replace(/[-\/\\^$*+?.()|[\]{}]/g, '\\$&')).join('.*') + '$';
      try {
        const regex = new RegExp(regexStr);
        setFilteredFiles(scannedFiles.filter(file => regex.test(file.name.toLowerCase())));
      } catch {
        setFilteredFiles(scannedFiles.filter(file => file.name.toLowerCase().includes(cleanPattern.replace(/\*/g, ''))));
      }
    } else {
      setFilteredFiles(scannedFiles.filter(file => file.name.toLowerCase().includes(cleanPattern)));
    }
  }, [filterPattern, scannedFiles]);

  const handleScan = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedLocation) return;
    
    setLoading(true);
    setScanError(null);
    setScannedFiles([]);
    setSelectedFilesNames([]);
    setHasScanned(false);
    
    try {
      const result = await exploreStageDirectory(selectedLocation, subPath, limit);
      if (result.status === 'success') {
        setScannedFiles(result.files);
        setHasScanned(true);
      } else {
        setScanError(result.message || 'Failed to list staging directory');
      }
    } catch (err: any) {
      setScanError(err.message || 'An unexpected error occurred while scanning staging directory.');
    } finally {
      setLoading(false);
    }
  };

  const handleToggleFileSelection = (fileName: string) => {
    setSelectedFilesNames((prev) => {
      if (prev.includes(fileName)) {
        return prev.filter((f) => f !== fileName);
      } else {
        return [...prev, fileName];
      }
    });
  };

  const handleSelectAllFiltered = () => {
    const allFilteredNames = filteredFiles.map((file) => file.name);
    const allSelected = allFilteredNames.every((name) => selectedFileNames.includes(name));
    if (allSelected) {
      setSelectedFilesNames((prev) => prev.filter((name) => !allFilteredNames.includes(name)));
    } else {
      setSelectedFilesNames((prev) => {
        const uniqueNew = allFilteredNames.filter((name) => !prev.includes(name));
        return [...prev, ...uniqueNew];
      });
    }
  };

  // Inspect Schema (Step 1 -> Step 2 transition)
  const handleInspectSchema = async () => {
    if (selectedFileNames.length === 0 && !filterPattern) {
      setScanError("Please select at least one file or enter a matching pattern first.");
      return;
    }
    
    setInspecting(true);
    setInspectError(null);
    setExecSuccess(null);
    setExecError(null);
    setIngestStats(null);
    
    const normalizeType = (duckdbType: string): string => {
      const t = (duckdbType || '').toUpperCase().trim();
      if (t.includes('INT') || t.includes('LONG')) {
        if (t.includes('BIG') || t.includes('64') || t.includes('HUGE')) return 'LONG';
        return 'INT';
      }
      if (t.includes('DOUBLE') || t.includes('FLOAT') || t.includes('DECIMAL') || t.includes('NUMERIC') || t.includes('REAL')) {
        return 'DOUBLE';
      }
      if (t.includes('BOOL')) return 'BOOLEAN';
      if (t.includes('TIME') || t.includes('DATE') || t.includes('TIMESTAMP')) return 'TIMESTAMP';
      return 'STRING';
    };
    
    try {
      const payload = {
        location: selectedLocation,
        stage_path: subPath,
        pattern: filterPattern || undefined,
        selected_files: selectedFileNames.length > 0 ? selectedFileNames : undefined
      };
      
      const response = await inspectStageDirectory(payload);
      if (response.status === 'success') {
        // Build targets configuration columns
        const adjustedCols = response.columns.map((col) => ({
          originalName: col.name,
          targetName: col.name,
          dataType: normalizeType(col.inferred_type),
          isNullable: true,
          isPrimaryKey: false
        }));
        setInferredColumns(adjustedCols);
        setColumns(adjustedCols);
        setPreviewRows(response.preview_rows);
        
        // Symmetrically pre-fill target table name from the first selected file or pattern
        let defaultTableName = 'new_table';
        if (selectedFileNames.length > 0) {
          const firstFile = selectedFileNames[0];
          defaultTableName = firstFile.toLowerCase().replace(/\.csv$/, '').replace(/[^a-z0-9_]/g, '_');
        } else if (filterPattern) {
          defaultTableName = filterPattern.toLowerCase().replace(/[^a-z0-9_*]/g, '').replace(/\*/g, '').replace(/[^a-z0-9_]/g, '_');
        }
        
        // Smartly detect if this table already exists in the default Iceberg catalog (excalake.default.public)
        try {
          const existingTables = await fetchTables('excalake', 'default', 'public');
          const exists = existingTables.some(
            (t) => t.name.toLowerCase().trim() === defaultTableName.toLowerCase().trim()
          );
          if (exists) {
            setIngestionMode('append');
            setActiveCatalog('excalake');
            setActiveDatabase('default');
            setActiveSchema('public');
            setActiveTable(defaultTableName);
          } else {
            setIngestionMode('create');
            setTargetCatalog('excalake');
            setTargetDatabase('default');
            setTargetSchema('public');
            setTargetTable(defaultTableName);
          }
        } catch {
          // Default fallback on network errors
          setIngestionMode('create');
          setTargetCatalog('excalake');
          setTargetDatabase('default');
          setTargetSchema('public');
          setTargetTable(defaultTableName);
        }
        
        setCurrentStep(2); // Move to Step 2!
      } else {
        setInspectError(response.message || 'Failed to inspect database schema.');
      }
    } catch (err: any) {
      setInspectError(err.message || 'Failed to connect to DuckDB schema inference server.');
    } finally {
      setInspecting(false);
    }
  };

  // Force all columns to VARCHAR quick action
  const handleToggleForceVarchar = () => {
    const nextVal = !forceVarchar;
    setForceVarchar(nextVal);
    setColumns((prev) =>
      prev.map((col) => ({
        ...col,
        dataType: nextVal ? 'VARCHAR' : col.dataType
      }))
    );
  };

  const handleUpdateColumnName = (idx: number, newName: string) => {
    setColumns((prev) => {
      const updated = [...prev];
      updated[idx].targetName = newName;
      return updated;
    });
  };

  const handleUpdateColumnType = (idx: number, type: string) => {
    setColumns((prev) => {
      const updated = [...prev];
      updated[idx].dataType = type;
      return updated;
    });
  };

  const handleUpdateColumnNullable = (idx: number, nullable: boolean) => {
    setColumns((prev) => {
      const updated = [...prev];
      updated[idx].isNullable = nullable;
      return updated;
    });
  };

  const handleUpdateColumnPrimaryKey = (idx: number, pk: boolean) => {
    setColumns((prev) => {
      const updated = [...prev];
      updated[idx].isPrimaryKey = pk;
      return updated;
    });
  };

  // Execution: Trigger create table + ingest, or append directly!
  const handleExecuteIngestion = async () => {
    setExecuting(true);
    setExecError(null);
    setExecSuccess(null);
    setIngestStats(null);

    const activeCat = ingestionMode === 'create' ? targetCatalog : activeCatalog;
    const activeSch = ingestionMode === 'create' ? targetSchema : activeSchema;
    const activeTbl = ingestionMode === 'create' ? targetTable : activeTable;

    try {
      if (ingestionMode === 'create') {
        // Step 1: Programmatically CREATE target table via Catalog DDL API (First Step of Orchestration)
        const schemaFields = columns.map((col) => ({
          name: col.targetName,
          data_type: col.dataType,
          is_nullable: col.isNullable
        }));
        
        const createPayload = {
          table_name: activeTbl,
          storage_id: targetStorage,
          schema: schemaFields
        };

        const createRes = await fetch(`/api/v1/catalog/${activeCat}/databases/${targetDatabase}/schemas/${activeSch}/tables`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.__sessionToken || '' },
          body: JSON.stringify(createPayload)
        });

        if (!createRes.ok) {
          const createErrText = await createRes.text();
          throw new Error(`Table creation failed: ${createErrText}`);
        }
      }

      // Step 2: Call Ingest execution API (Directly in append mode, or following success in create mode)
      const columnMappingObj: Record<string, string> = {};
      columns.forEach((col) => {
        if (col.targetName) {
          columnMappingObj[col.originalName] = col.targetName;
        }
      });

      const ingestPayload = {
        mode: ingestionMode,
        catalog: activeCat,
        database: ingestionMode === 'create' ? targetDatabase : activeDatabase,
        schema: activeSch,
        table: activeTbl,
        location: selectedLocation,
        stage_path: subPath,
        pattern: filterPattern || undefined,
        selected_files: selectedFileNames.length > 0 ? selectedFileNames : undefined,
        column_mapping: columnMappingObj
      };

      const result = await executeIngestion(ingestPayload);
      if (result.status === 'success') {
        setIngestStats({
          rowCount: result.inserted_row_count || 0,
          execTime: result.execution_time_seconds || 0,
          mode: result.mode_used || ingestionMode
        });
        setExecSuccess(result.message || "CSV files ingested successfully.");
      } else {
        setExecError(result.message || "Failed to execute CSV Ingestion.");
      }

    } catch (err: any) {
      setExecError(err.message || "An unexpected error occurred during pipeline execution.");
    } finally {
      setExecuting(false);
    }
  };

  const formatSize = (bytes: number) => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  const formatTimestamp = (mtimeSec: number) => {
    return new Date(mtimeSec * 1000).toLocaleString();
  };

  return (
    <div style={styles.container}>
      {/* Wizard Header (Symmetric 3-step timeline) */}
      <div style={styles.wizardHeader}>
        <div style={currentStep >= 1 ? styles.wizardStepActive : styles.wizardStep}>
          <span style={currentStep === 1 ? styles.wizardBadgeActive : (currentStep > 1 ? styles.wizardBadgeCompleted : styles.wizardBadge)}>
            {currentStep > 1 ? '✓' : '1'}
          </span>
          <span style={styles.wizardText}>{t('csv.stepSelectData', 'Select Data')}</span>
        </div>
        <div style={styles.wizardLine} />
        <div style={currentStep >= 2 ? styles.wizardStepActive : styles.wizardStep}>
          <span style={currentStep === 2 ? styles.wizardBadgeActive : (currentStep > 2 ? styles.wizardBadgeCompleted : styles.wizardBadge)}>
            {currentStep > 2 ? '✓' : '2'}
          </span>
          <span style={styles.wizardText}>{t('csv.stepConfigure', 'Configure')}</span>
        </div>
        <div style={styles.wizardLine} />
        <div style={(currentStep >= 3 || execSuccess) ? styles.wizardStepActive : styles.wizardStep}>
          <span style={execSuccess ? styles.wizardBadgeCompleted : (currentStep === 3 ? styles.wizardBadgeActive : styles.wizardBadge)}>
            {execSuccess ? '✓' : '3'}
          </span>
          <span style={styles.wizardText}>{t('csv.stepImport', 'Import')}</span>
        </div>
      </div>

      {currentStep === 1 && (
        <>
          <div style={styles.header}>
            <h2 style={styles.title}>{t('csv.title', 'Select CSV Files')}</h2>
	    {/* <p style={styles.subtitle}>
              {t('csv.subtitle', 'Scan and locate staging CSV files across logical storage targets, apply pattern filters, and import them seamlessly.')}
            </p> */}
          </div>

          {/* Step 1: Scan & File Explorer Configuration Panel */}
          <form onSubmit={handleScan} style={styles.panel}>
            <h3 style={styles.panelTitle}>📂 {t('csv.scanTitle', 'Stage Directory')}</h3>
            <div style={styles.formRow}>
              <div style={styles.formGroup}>
                <label style={styles.label}>{t('csv.location', 'Source Location')}</label>
                <select
                  value={selectedLocation}
                  onChange={(e) => setSelectedLocation(e.target.value)}
                  style={styles.select}
                >
                  {locations.map((loc) => (
                    <option key={loc} value={loc}>{loc.toUpperCase()}</option>
                  ))}
                </select>
              </div>

              <div style={styles.formGroup}>
                <label style={styles.label}>Stage Sub-path</label>
                <input
                  type="text"
                  value={subPath}
                  onChange={(e) => setSubPath(e.target.value)}
                  placeholder="stage/"
                  style={styles.input}
                  required
                />
              </div>

              <div style={styles.formGroupShort}>
                <label style={styles.label}>File limit</label>
                <input
                  type="number"
                  value={limit}
                  onChange={(e) => setLimit(parseInt(e.target.value) || 2000)}
                  style={styles.input}
                  min="1"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading || !selectedLocation}
              style={loading || !selectedLocation ? styles.scanBtnDisabled : styles.scanBtn}
            >
              {loading ? 'Scanning...' : '🔍 Scan'}
            </button>
          </form>

          {/* File Listing & Interactive Filter Panel */}
          {hasScanned && (
            <div style={styles.panelList}>
              <div style={styles.filterBar}>
                <div style={styles.filterHeader}>
                  <h3 style={styles.panelTitle}>👀 {t('csv.filesFoundTitle', 'Staging Files')}</h3>
                  <span style={styles.badge}>{filteredFiles.length} files</span>
                </div>
                
                {/* Pattern filter text input */}
                <div style={styles.filterInputGroup}>
                  <label style={styles.labelPattern}>{t('csv.filepattern', 'File Pattern')}</label>
                  <input
                    type="text"
                    value={filterPattern}
                    onChange={(e) => setFilterPattern(e.target.value)}
                    placeholder="e.g. *.csv, *transactions*, trading_db"
                    style={styles.inputPattern}
                  />
                </div>
              </div>

              {filteredFiles.length === 0 ? (
                <div style={styles.emptyState}>
                  <p style={styles.emptyText}>
                    {scannedFiles.length === 0 
                      ? 'No staging files found in this directory path.' 
                      : 'No files matched your current glob pattern filter.'}
                  </p>
                </div>
              ) : (
                <>
                  <div style={styles.tableWrapper}>
                    <table style={styles.table}>
                      <thead>
                        <tr style={styles.theadRow}>
                          <th style={{ ...styles.th, width: '40px', textAlign: 'center' }}>
                            <input 
                              type="checkbox"
                              checked={filteredFiles.length > 0 && filteredFiles.every(f => selectedFileNames.includes(f.name))}
                              onChange={handleSelectAllFiltered}
                              style={{ cursor: 'pointer' }}
                            />
                          </th>
                          <th style={styles.th}>File Name</th>
                          <th style={styles.th}>Staging Relative Path</th>
                          <th style={styles.th}>Size</th>
                          <th style={styles.th}>Last Modified</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredFiles.map((file, idx) => (
                          <tr key={idx} style={idx % 2 === 0 ? styles.trEven : styles.trOdd}>
                            <td style={{ ...styles.td, textAlign: 'center' }}>
                              <input 
                                type="checkbox"
                                checked={selectedFileNames.includes(file.name)}
                                onChange={() => handleToggleFileSelection(file.name)}
                                style={{ cursor: 'pointer' }}
                              />
                            </td>
                            <td style={{ ...styles.td, fontWeight: 600, color: '#1E293B' }}>{file.name}</td>
                            <td style={{ ...styles.td, fontFamily: 'monospace', fontSize: '12px' }}>stage/{file.path}</td>
                            <td style={styles.td}>{formatSize(file.size)}</td>
                            <td style={styles.td}>{formatTimestamp(file.last_modified)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div style={styles.bottomActionBar}>
                    <span style={styles.selectionCount}>
                      Selected: <strong>{selectedFileNames.length}</strong> / {scannedFiles.length} files
                    </span>
                    <button
                      onClick={handleInspectSchema}
                      disabled={inspecting || (selectedFileNames.length === 0 && !filterPattern)}
                      style={inspecting || (selectedFileNames.length === 0 && !filterPattern) ? styles.scanBtnDisabled : styles.scanBtn}
                    >
                      {inspecting ? 'Inspecting CSV schemas...' : 'Next ➔'}
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          {scanError && (
            <div style={styles.errorBox}>
              <h4 style={styles.boxTitle}>⚠️ Scan Failed</h4>
              <p style={styles.boxText}>{scanError}</p>
            </div>
          )}
        </>
      )}

      {currentStep === 2 && (
        <>
          <div style={styles.header}>
            <h2 style={styles.title}>{t('csv.schemaReview', 'Schema Review')}</h2>
	    {/*<p style={styles.subtitle}>
              Verify and customize the inferred database schemas, edit column names/types, and review the live data preview.
            </p> */}
          </div>

          <SchemaConfigurePanel
            ingestionMode={ingestionMode}
            setIngestionMode={setIngestionMode}
            onManualModeChange={handleManualModeChange}
            schemaPolicy="ignore"
            setSchemaPolicy={() => {}}
            targetCatalog={targetCatalog}
            setTargetCatalog={handleTargetCatalogChange}
            targetDatabase={targetDatabase}
            setTargetDatabase={handleTargetDatabaseChange}
            targetSchema={targetSchema}
            setTargetSchema={handleTargetSchemaChange}
            targetTable={targetTable}
            setTargetTable={setTargetTable}
            targetStorage={targetStorage}
            setTargetStorage={setTargetStorage}
            locations={locations}
            catalogs={catalogs}
            activeCatalog={activeCatalog}
            setActiveCatalog={handleActiveCatalogChange}
            databases={databases}
            activeDatabase={activeDatabase}
            setActiveDatabase={handleActiveDatabaseChange}
            schemas={schemas}
            activeSchema={activeSchema}
            setActiveSchema={handleActiveSchemaChange}
            tables={tables}
            activeTable={activeTable}
            setActiveTable={setActiveTable}
            columns={columns}
            targetColumns={targetColumns}
            isEditable={true}
            showPolicySelector={false}
            onUpdateColumnName={handleUpdateColumnName}
            onUpdateColumnType={handleUpdateColumnType}
            onUpdateColumnNullable={handleUpdateColumnNullable}
            onUpdateColumnPrimaryKey={handleUpdateColumnPrimaryKey}
            onToggleForceVarchar={handleToggleForceVarchar}
            forceVarchar={forceVarchar}
          />

          {/* Compact 3-Row Data Preview Panel */}
          <div style={styles.panelList}>
            <h3 style={styles.panelTitle}>🔬 {t('csv.dataPreview', 'Data Preview')}</h3>
            <div style={styles.tableWrapperScrollable}>
              <table style={styles.table}>
                <thead>
                  <tr style={styles.theadRow}>
                    {columns.filter(col => col.targetName).map((col) => (
                      <th key={col.originalName} style={styles.th}>{col.targetName}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {previewRows.slice(0, 3).map((row, idx) => (
                    <tr key={idx} style={idx % 2 === 0 ? styles.trEven : styles.trOdd}>
                      {columns.filter(col => col.targetName).map((col) => (
                        <td key={col.originalName} style={styles.td}>{row[col.originalName]}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Bottom Action buttons */}
          <div style={styles.wizardActions}>
            <button
              onClick={() => setCurrentStep(1)}
              style={styles.backBtn}
            >
              {t('csv.back', 'Back')}
            </button>
            <button
              onClick={() => setCurrentStep(3)}
              disabled={ingestionMode === 'append' && (!activeTable || targetColumns.length === 0)}
              style={ingestionMode === 'append' && (!activeTable || targetColumns.length === 0) ? styles.scanBtnDisabled : styles.scanBtn}
            >
              Next ➔
            </button>
          </div>
        </>
      )}

      {currentStep === 3 && (
        <>
          <div style={styles.header}>
            <h1 style={styles.title}>{t('csv.import', 'Import')}</h1>
	    {/*<p style={styles.subtitle}>
              Review your schema mapping and execute the CSV data ingestion pipeline task on your Apache Iceberg target table.
            </p> */}
          </div>

          {/* Step 3 Active Progress Card (Symmetric Task State Badge) */}
          {executing && (
            <div style={styles.panel}>
              <div style={styles.spinnerRow}>
                <svg className="animate-spin" viewBox="0 0 24 24" style={styles.spinnerIcon}>
                  <circle cx="12" cy="12" r="10" stroke="#CBD5E1" strokeWidth="4" fill="none" style={{ opacity: 0.25 }} />
                  <path fill="#2563EB" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" style={{ opacity: 0.75 }} />
                </svg>
                <div style={styles.progressTextColumn}>
                  <h4 style={styles.progressTitle}>
                    {ingestionMode === 'create' 
                      ? 'Creating Target Table & Streaming Ingestion Pipeline...' 
                      : `Appending Data to existing table '${activeSchema}.${activeTable}'...`}
                  </h4>
                  <p style={styles.progressSubtitle}>
                    Please do not refresh or close this browser window. Excalake's dynamic column-mapping and ingestion pipeline is loading parquet parquets.
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Step 3 Manifest Block (Import Summary) */}
          {!executing && !execSuccess && (
            <div style={styles.panel}>
              <h3 style={styles.summaryTitle}>Import Summary</h3>
              <div style={styles.summaryBlock}>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Source</span>
                  <span style={styles.summaryValue}>{selectedLocation.toUpperCase()}</span>
                </div>
                {ingestionMode === 'create' && (
                  <div style={styles.summaryRow}>
                    <span style={styles.summaryLabel}>Destination Storage</span>
                    <span style={styles.summaryValue}>{targetStorage.toUpperCase()}</span>
                  </div>
                )}
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Files</span>
                  <span style={styles.summaryValue}>
                    {selectedFileNames.length > 0 ? selectedFileNames.join(', ') : filterPattern}
                  </span>
                </div>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Target Table</span>
                  <span style={styles.summaryValue}>
                    {ingestionMode === 'create' ? `${targetCatalog}.${targetDatabase}.${targetSchema}.${targetTable}` : `${activeCatalog}.${activeDatabase}.${activeSchema}.${activeTable}`}
                  </span>
                </div>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Columns Mapped</span>
                  <span style={styles.summaryValue}>{columns.filter(c => c.targetName).length}</span>
                </div>
              </div>
            </div>
          )}

          {/* Ingestion success summary statistics panel */}
          {execSuccess && ingestStats && (
            <div style={styles.compactSuccessCard}>
              <div style={styles.successHeader}>
                <div style={styles.successCheckIconWrapper}>
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#10B981" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" className="lucide lucide-check"><path d="M20 6 9 17l-5-5"/></svg>
                </div>
                <div style={styles.successTitleColumn}>
                  <h4 style={styles.compactSuccessTitle}>Import completed</h4>
                  <p style={styles.successContextSub}>
                    {selectedFileNames.length > 0 
                      ? (selectedFileNames.length === 1 ? selectedFileNames[0] : `${selectedFileNames.length} files`)
                      : filterPattern}
                    {' ➔ '}
                    {ingestionMode === 'create' ? targetTable : activeTable}
                  </p>
                </div>
              </div>
              
              <div style={styles.compactStatsGrid}>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>{ingestStats.rowCount.toLocaleString()}</strong>
                  <span style={styles.compactStatLabel}>Rows imported</span>
                </div>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>{ingestStats.execTime}s</strong>
                  <span style={styles.compactStatLabel}>Duration</span>
                </div>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>
                    {ingestStats.mode === 'create' ? 'Create' : 'Append'}
                  </strong>
                  <span style={styles.compactStatLabel}>Mode</span>
                </div>
              </div>
            </div>
          )}

          {!executing && (
            <div style={styles.wizardActions}>
              {execSuccess ? (
                <div style={{ display: 'flex', width: '100%', justifyContent: 'flex-end', gap: '12px' }}>
                  <button
                    onClick={() => {
                      setCurrentStep(1);
                      setScannedFiles([]);
                      setSelectedFilesNames([]);
                      setHasScanned(false);
                      setFilterPattern('');
                      setExecSuccess(null);
                      setIngestStats(null);
                    }}
                    style={styles.backBtn}
                  >
                    {t('csv.done', 'Done')}
                  </button>
                  <button
                    onClick={() => {
                      if (onViewTable) {
                        const activeCat = ingestionMode === 'create' ? targetCatalog : activeCatalog;
                        const activeSch = ingestionMode === 'create' ? targetSchema : activeSchema;
                        const activeTbl = ingestionMode === 'create' ? targetTable : activeTable;
                        onViewTable(activeCat, activeSch, activeTbl);
                      }
                    }}
                    style={styles.scanBtn}
                  >
                    {t('csv.viewTable', 'View Table')}
                  </button>
                </div>
              ) : (
                <>
                  <button
                    onClick={() => setCurrentStep(2)}
                    style={styles.backBtn}
                  >
                    {t('csv.back', 'Back')}
                  </button>
                  <button
                    onClick={handleExecuteIngestion}
                    style={styles.scanBtn}
                  >
                    {t('csv.stepImport', 'Import')}
                  </button>
                </>
              )}
            </div>
          )}
        </>
      )}

      {inspectError && (
        <div style={styles.errorBox}>
          <h4 style={styles.boxTitle}>⚠️ Schema Inspection Failed</h4>
          <p style={styles.boxText}>{inspectError}</p>
        </div>
      )}

      {execError && (
        <div style={styles.errorBox}>
          <h4 style={styles.boxTitle}>⚠️ Ingestion Pipeline Failed</h4>
          <p style={styles.boxText}>{execError}</p>
        </div>
      )}
    </div>
  );
};

const styles: { [key: string]: React.CSSProperties } = {
  container: {
    padding: '12px',
    boxSizing: 'border-box',
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    maxWidth: '1200px',
    margin: '0 auto',
    width: '100%',
  },
  wizardHeader: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    padding: '8px 16px',
    borderRadius: '8px',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
  },
  wizardStep: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    opacity: 0.5,
  },
  wizardStepActive: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  wizardBadge: {
    backgroundColor: '#94A3B8',
    color: '#FFFFFF',
    width: '24px',
    height: '24px',
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '11px',
    fontWeight: 700,
  },
  wizardBadgeActive: {
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    width: '24px',
    height: '24px',
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '11px',
    fontWeight: 700,
  },
  wizardBadgeCompleted: {
    backgroundColor: '#10B981', // Tailwind Emerald Green
    color: '#FFFFFF',
    width: '24px',
    height: '24px',
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '11px',
    fontWeight: 700,
  },
  wizardText: {
    fontSize: '13px',
    fontWeight: 600,
    color: '#1E293B',
  },
  wizardLine: {
    flex: '1',
    height: '1px',
    backgroundColor: '#E2E8F0',
    margin: '0 16px',
  },
  header: {
    marginBottom: '4px',
  },
  title: {
    margin: '0 0 4px 0',
    fontSize: '18px',
    fontWeight: 800,
    color: '#0F172A',
    letterSpacing: '-0.5px',
  },
  subtitle: {
    margin: '0',
    fontSize: '12.5px',
    color: '#64748B',
    lineHeight: 1.5,
  },
  modeTogglePanel: {
    display: 'flex',
    gap: '12px',
  },
  modeToggleBtn: {
    flex: '1',
    height: '36px',
    fontSize: '12.5px',
    fontWeight: 600,
    borderRadius: '6px',
    border: '1px solid',
    cursor: 'pointer',
    transition: 'all 150ms ease',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '8px',
  },
  panel: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '12px',
    boxSizing: 'border-box',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  spinnerRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '20px',
    padding: '8px 0',
  },
  spinnerIcon: {
    width: '38px',
    height: '38px',
    animation: 'spin 1s linear infinite',
  },
  progressTextColumn: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  progressTitle: {
    margin: '0',
    fontSize: '15px',
    fontWeight: 700,
    color: '#1E293B',
  },
  progressSubtitle: {
    margin: '0',
    fontSize: '13px',
    color: '#64748B',
    lineHeight: 1.5,
  },
  panelList: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '12px',
    boxSizing: 'border-box',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  panelListHeaderRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '10px',
  },
  panelTitle: {
    margin: '0',
    fontSize: '14.5px',
    fontWeight: 700,
    color: '#1E293B',
  },
  formRow: {
    display: 'flex',
    gap: '12px',
    flexWrap: 'wrap',
  },
  formGroup: {
    flex: '1',
    minWidth: '220px',
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  formGroupShort: {
    width: '120px',
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  label: {
    fontSize: '11.5px',
    fontWeight: 600,
    color: '#475569',
  },
  select: {
    height: '34px',
    padding: '0 10px',
    fontSize: '12.5px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    cursor: 'pointer',
  },
  input: {
    height: '34px',
    padding: '0 10px',
    fontSize: '12.5px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
  },
  inputCell: {
    height: '26px',
    padding: '0 6px',
    fontSize: '12px',
    borderRadius: '4px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    width: '100%',
  },
  selectCell: {
    height: '26px',
    padding: '0 6px',
    fontSize: '12px',
    borderRadius: '4px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    cursor: 'pointer',
    width: '100%',
  },
  readOnlyType: {
    fontSize: '12px',
    fontWeight: 600,
    color: '#64748B',
    fontFamily: 'monospace',
  },
  toggleWrapper: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  toggleLabel: {
    fontSize: '12px',
    fontWeight: 600,
    color: '#475569',
  },
  toggleSwitch: {
    width: '36px',
    height: '18px',
    cursor: 'pointer',
  },
  scanBtn: {
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    border: 'none',
    height: '34px',
    padding: '0 16px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 150ms ease',
    alignSelf: 'flex-start',
  },
  scanBtnDisabled: {
    backgroundColor: '#E2E8F0',
    color: '#94A3B8',
    border: 'none',
    height: '34px',
    padding: '0 16px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'not-allowed',
    alignSelf: 'flex-start',
  },
  backBtn: {
    backgroundColor: '#FFFFFF',
    color: '#475569',
    border: '1px solid #CBD5E1',
    height: '34px',
    padding: '0 16px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'all 150ms ease',
  },
  filterBar: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '10px',
  },
  filterHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
  },
  badge: {
    backgroundColor: '#EFF6FF',
    color: '#2563EB',
    fontSize: '11px',
    fontWeight: 700,
    padding: '3px 8px',
    borderRadius: '12px',
  },
  filterInputGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  labelPattern: {
    fontSize: '11.5px',
    fontWeight: 600,
    color: '#64748B',
  },
  inputPattern: {
    height: '34px',
    padding: '0 10px',
    fontSize: '12.5px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#F8FAFC',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    maxWidth: '500px',
  },
  emptyState: {
    padding: '24px 0',
    textAlign: 'center',
    backgroundColor: '#F8FAFC',
    borderRadius: '6px',
    border: '1px dashed #E2E8F0',
  },
  emptyText: {
    margin: '0',
    fontSize: '12.5px',
    color: '#64748B',
  },
  tableWrapper: {
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    overflow: 'hidden',
  },
  tableWrapperScrollable: {
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    overflow: 'auto',
    maxHeight: '260px',
  },
  table: {
    width: '100%',
    borderCollapse: 'collapse',
    textAlign: 'left',
  },
  theadRow: {
    backgroundColor: '#F8FAFC',
    borderBottom: '1px solid #E2E8F0',
  },
  th: {
    padding: '6px 10px',
    fontSize: '11px',
    fontWeight: 600,
    color: '#475569',
    textTransform: 'uppercase',
  },
  trEven: {
    backgroundColor: '#FFFFFF',
    borderBottom: '1px solid #F1F5F9',
  },
  trOdd: {
    backgroundColor: '#F8FAFC',
    borderBottom: '1px solid #F1F5F9',
  },
  td: {
    padding: '6px 10px',
    fontSize: '12.5px',
    color: '#334155',
  },
  bottomActionBar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    borderTop: '1px solid #F1F5F9',
    paddingTop: '10px',
  },
  selectionCount: {
    fontSize: '12.5px',
    color: '#475569',
  },
  wizardActions: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: '10px',
  },
  manifestBlock: {
    backgroundColor: '#F8FAFC',
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    padding: '10px',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  manifestText: {
    margin: '0',
    fontSize: '12.5px',
    color: '#475569',
  },
  summaryBlock: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    padding: '6px 0',
  },
  summaryRow: {
    display: 'flex',
    alignItems: 'baseline',
    justifyContent: 'space-between',
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '6px',
  },
  summaryLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
    letterSpacing: '0.05em',
  },
  summaryValue: {
    fontSize: '13px',
    fontWeight: 700,
    color: '#0F172A',
    fontFamily: 'monospace',
  },
  summaryTitle: {
    margin: '0 0 4px 0',
    fontSize: '14.5px',
    fontWeight: 700,
    color: '#1E293B',
  },
  compactSuccessCard: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderLeft: '4px solid #10B981',
    borderRadius: '8px',
    padding: '12px',
    boxSizing: 'border-box',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  successHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
  },
  successCheckIconWrapper: {
    width: '32px',
    height: '32px',
    borderRadius: '50%',
    backgroundColor: '#D1FAE5',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },
  successTitleColumn: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
  },
  compactSuccessTitle: {
    margin: '0',
    fontSize: '15px',
    fontWeight: 700,
    color: '#0F172A',
  },
  successContextSub: {
    margin: '0',
    fontSize: '12.5px',
    color: '#64748B',
    fontWeight: 500,
  },
  compactStatsGrid: {
    display: 'flex',
    gap: '24px',
    flexWrap: 'wrap',
    paddingTop: '10px',
    borderTop: '1px solid #F1F5F9',
  },
  compactStatItem: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    minWidth: '100px',
  },
  compactStatValue: {
    fontSize: '16px',
    fontWeight: 800,
    color: '#1E293B',
  },
  compactStatLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
  },
  successBox: {
    backgroundColor: '#DCFCE7',
    border: '1px solid #BBF7D0',
    borderRadius: '6px',
    padding: '12px',
    boxSizing: 'border-box',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  boxTitleSuccess: {
    margin: '0',
    fontSize: '14.5px',
    fontWeight: 700,
    color: '#15803D',
  },
  boxTextSuccess: {
    margin: '0',
    fontSize: '13px',
    color: '#166534',
    lineHeight: 1.4,
  },
  statsGrid: {
    display: 'flex',
    gap: '16px',
    flexWrap: 'wrap',
    borderBottom: '1px solid #BBF7D0',
    paddingBottom: '10px',
  },
  statItem: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    minWidth: '100px',
  },
  statLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#15803D',
    textTransform: 'uppercase',
  },
  statValue: {
    fontSize: '18px',
    fontWeight: 800,
    color: '#166534',
  },
  errorBox: {
    backgroundColor: '#FEF2F2',
    border: '1px solid #FEE2E2',
    borderRadius: '6px',
    padding: '12px',
    boxSizing: 'border-box',
  },
  boxTitle: {
    margin: '0 0 4px 0',
    fontSize: '13px',
    fontWeight: 700,
    color: '#991B1B',
  },
  boxText: {
    margin: '0',
    fontSize: '12.5px',
    color: '#7F1D1D',
    lineHeight: 1.4,
  },
};

export default CSVImport;
