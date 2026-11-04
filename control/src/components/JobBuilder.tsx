import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useDatabaseSession } from '../context/DatabaseSessionContext';
import { SchemaConfigurePanel } from './SchemaConfigurePanel';
import { fetchDatabases, fetchTables, JobBuilderForm, fetchAppStorages, fetchStorageNamespaces, fetchSchema, fetchSnapshots, fetchSchemas } from '../services/api';
import { submitJob, cancelTask, useTaskPolling } from '../services/tasks';

interface TargetColumn {
  name: string;
  data_type: string;
  is_nullable: boolean;
}

export const JobBuilder: React.FC = () => {
  const { t } = useTranslation();
  const { remoteNamespaces, triggerCatalogRefresh } = useDatabaseSession();
  
  // Step Wizard state (1: Select Data, 2: Configure, 3: Import)
  const [currentStep, setCurrentStep] = useState(1);
  const [ingestionMode, setIngestionMode] = useState<'create' | 'append'>('create');
  const [schemaPolicy, setSchemaPolicy] = useState<'expand' | 'ignore'>('expand');

  // Smart switching state references
  const isManualTabClick = useRef(false);
  const prevTargetDest = useRef('');

  // Source States (Step 1)
  const [selectedConnectionName, setSelectedConnectionName] = useState<string>('');
  const [sourceDatabases, setSourceDatabases] = useState<string[]>([]);
  const [sourceDatabasesLoading, setSourceDatabasesLoading] = useState(false);
  const [selectedSourceDatabase, setSelectedSourceDatabase] = useState<string>('');
  const [sourceSchemas, setSourceSchemas] = useState<string[]>([]);
  const [selectedSourceSchema, setSelectedSourceSchema] = useState<string>('');
  const [sourceSchemasLoading, setSourceSchemasLoading] = useState(false);
  const [sourceTables, setSourceTables] = useState<{ name: string; type: string }[]>([]);
  const [sourceTablesLoading, setSourceTablesLoading] = useState(false);
  
  const [form, setForm] = useState<JobBuilderForm>({
    name: 'table_task',
    schedule: 'manual',
    sourceType: 'postgresql',
    tableName: '',
    transformQuery: '',
    targetType: 'parquet',
    targetNamespace: 'excalake',
    targetCatalog: 'excalake',
    targetDatabase: 'default',
    targetTableName: '', 
    writeMode: 'overwrite',
  });

  // Source columns inferred from Step 1
  const [sourceColumns, setSourceColumns] = useState<TargetColumn[]>([]);

  // Mode == "create" Destination States
  const [targetCatalog, setTargetCatalog] = useState('excalake');
  const [targetDatabase, setTargetDatabase] = useState('default');
  const [targetSchema, setTargetSchema] = useState('public');
  const [targetTable, setTargetTable] = useState('');
  const [targetStorage, setTargetStorage] = useState('excalake');
  const [incrementalColumn, setIncrementalColumn] = useState('');
  const [hasAutoDetected, setHasAutoDetected] = useState(false);
  const [targetWatermark, setTargetWatermark] = useState<any | null>(null);
  const [userFilterValue, setUserFilterValue] = useState<string>('');
  const [locations, setLocations] = useState<string[]>([]);

  // Mode == "append" Cascading Destination States
  const [catalogs, setCatalogs] = useState<string[]>([]);
  const [activeCatalog, setActiveCatalog] = useState('');
  const [databases, setDatabases] = useState<string[]>([]);
  const [activeDatabase, setActiveDatabase] = useState('');
  const [schemas, setSchemas] = useState<string[]>([]);
  const [activeSchema, setActiveSchema] = useState('');
  const [tables, setTables] = useState<string[]>([]);
  const [activeTable, setActiveTable] = useState('');
  const [targetColumns, setTargetColumns] = useState<TargetColumn[]>([]);
  const [targetTablesLoading, setTargetTablesLoading] = useState(false);

  // Execution & Polling States
  const [result, setResult] = useState<{ success: boolean; message: string; data?: any } | null>(null);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const { task, elapsed } = useTaskPolling(activeTaskId);

  // On mount: load connections, storages, and default parameters
  useEffect(() => {
    if (remoteNamespaces.length > 0) {
      const firstConn = remoteNamespaces[0];
      setSelectedConnectionName(firstConn.name);
      setForm((prev) => ({
        ...prev,
        sourceType: firstConn.type,
      }));
    }
  }, [remoteNamespaces]);

  // Load storage targets
  useEffect(() => {
    const activeCat = ingestionMode === 'create' ? targetCatalog : activeCatalog;
    const loadStorages = async () => {
      try {
        const list = await fetchAppStorages(activeCat || undefined);
        setLocations(list);
        if (list.length > 0) {
          if (!list.includes(targetStorage)) {
            setTargetStorage(list[0]);
            setForm((prev) => ({
              ...prev,
              targetNamespace: list[0]
            }));
          }
        } else {
          setTargetStorage('');
          setForm((prev) => ({
            ...prev,
            targetNamespace: ''
          }));
        }
      } catch (err: any) {
        console.error("Failed to load storage locations:", err);
      }
    };
    loadStorages();
  }, [ingestionMode, targetCatalog, activeCatalog]);

  // Fetch source databases when active connection changes
  useEffect(() => {
    let active = true;
    const loadSourceDatabases = async () => {
      if (!selectedConnectionName) return;
      setSourceDatabasesLoading(true);
      try {
        const list = await fetchDatabases(selectedConnectionName);
        if (active) {
          setSourceDatabases(list);
          if (list.length > 0) {
            setSelectedSourceDatabase(list[0]);
          } else {
            setSelectedSourceDatabase('');
          }
        }
      } catch (err) {
        console.error("Failed to load source databases:", err);
      } finally {
        if (active) setSourceDatabasesLoading(false);
      }
    };
    loadSourceDatabases();
    return () => {
      active = false;
    };
  }, [selectedConnectionName]);

  // Fetch source schemas when active database changes
  useEffect(() => {
    let active = true;
    const loadSourceSchemas = async () => {
      if (!selectedConnectionName || !selectedSourceDatabase) {
        setSourceSchemas([]);
        setSelectedSourceSchema('');
        return;
      }
      setSourceSchemasLoading(true);
      try {
        const list = await fetchSchemas(selectedConnectionName, selectedSourceDatabase);
        if (active) {
          setSourceSchemas(list);
          if (list.length > 0) {
            const defaultSch = list.includes('public') ? 'public' : list[0];
            setSelectedSourceSchema(defaultSch);
          } else {
            setSelectedSourceSchema('public');
          }
        }
      } catch (err) {
        console.error("Failed to load source schemas:", err);
        if (active) {
          setSourceSchemas(['public']);
          setSelectedSourceSchema('public');
        }
      } finally {
        if (active) setSourceSchemasLoading(false);
      }
    };
    loadSourceSchemas();
    return () => {
      active = false;
    };
  }, [selectedConnectionName, selectedSourceDatabase]);

  // Fetch source tables when active schema changes
  useEffect(() => {
    let active = true;
    const loadSourceTables = async () => {
      if (!selectedConnectionName || !selectedSourceDatabase) {
        setSourceTables([]);
        return;
      }
      
      setSourceTablesLoading(true);
      try {
        const matchedConnection = remoteNamespaces.find(ns => ns.name === selectedConnectionName);
        const sourceSchema = ['postgresql', 'oracle', 'mssql'].includes(matchedConnection?.type || '') 
          ? (selectedSourceSchema || 'public') 
          : (matchedConnection?.type === 'mysql' ? selectedSourceDatabase : 'public');
          
        const list = await fetchTables(selectedConnectionName, selectedSourceDatabase, sourceSchema);
        if (active) {
          setSourceTables(list);
          if (list.length > 0) {
            const defaultTable = list[0].name;
            setForm((prev) => ({
              ...prev,
              tableName: defaultTable,
              targetTableName: defaultTable,
              transformQuery: `SELECT * FROM ${defaultTable}`,
              name: `Transfer ${defaultTable}`,
            }));
            setTargetTable(defaultTable);
          } else {
            setForm((prev) => ({
              ...prev,
              tableName: '',
              targetTableName: '',
              transformQuery: '',
            }));
            setTargetTable('');
          }
        }
      } catch (err) {
        console.warn('Failed to load tables from active source database:', err);
        if (active) {
          setSourceTables([]);
        }
      } finally {
        if (active) setSourceTablesLoading(false);
      }
    };
    loadSourceTables();
    return () => {
      active = false;
    };
  }, [selectedConnectionName, selectedSourceDatabase, selectedSourceSchema]);

  // Load Iceberg/Polaris catalogs on mount
  useEffect(() => {
    const loadCatalogs = async () => {
      try {
        const list = await fetchStorageNamespaces();
        setCatalogs(list);
        if (list.length > 0) {
          // Append mode target defaults
          const currentCatalogClean = activeCatalog.toLowerCase().trim() || targetCatalog.toLowerCase().trim();
          const matchedCatalog = list.find((c) => c.toLowerCase().trim() === currentCatalogClean);
          if (matchedCatalog) {
            setActiveCatalog(matchedCatalog);
          } else {
            setActiveCatalog(list[0]);
          }

          // Create mode target defaults
          const currentTargetClean = targetCatalog.toLowerCase().trim() || activeCatalog.toLowerCase().trim();
          const matchedTarget = list.find((c) => c.toLowerCase().trim() === currentTargetClean);
          if (matchedTarget) {
            setTargetCatalog(matchedTarget);
          } else {
            setTargetCatalog(list[0]);
          }
        }
      } catch (err: any) {
        console.error("Failed to load catalogs:", err);
      }
    };
    loadCatalogs();
  }, [ingestionMode]);

  // Load databases for selected targetCatalog in append mode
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

  // Load schemas for selected targetDatabase in append mode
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

  // Load tables for selected targetSchema in append mode
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog || !activeDatabase || !activeSchema) return;
    setTargetTablesLoading(true);
    const loadTablesList = async () => {
      try {
        const list = await fetchTables(activeCatalog, activeDatabase, activeSchema);
        const names = list.map((t) => t.name);
        setTables(names);

        const candidateTable = targetTable || form.targetTableName || form.tableName || activeTable || '';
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
      } finally {
        setTargetTablesLoading(false);
      }
    };
    loadTablesList();
  }, [activeCatalog, activeDatabase, activeSchema, ingestionMode]);

  // In Create Mode: check if candidate table exists when picking catalog, database, or schema
  useEffect(() => {
    if (currentStep !== 2 || ingestionMode !== 'create' || !targetCatalog || !targetDatabase || !targetSchema) return;
    const candidateTable = targetTable || form.targetTableName || form.tableName || activeTable || '';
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

  // Fetch Target Table Schema (for append mode mapping alignment)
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

  // Fetch Target Table Append Watermark (for incremental ingestion boundary syncing)
  useEffect(() => {
    if (ingestionMode !== 'append' || !activeCatalog || !activeDatabase || !activeSchema || !activeTable) {
      setTargetWatermark(null);
      setUserFilterValue('');
      return;
    }
    const loadWatermark = async () => {
      try {
        const list = await fetchSnapshots(activeCatalog, activeDatabase, activeSchema, activeTable);
        console.log(`[JobBuilder] loadWatermark snapshots list retrieved:`, list);
        if (list && list.length > 0) {
          // Newest first, so the first element has the latest append_metadata!
          const latest = list[0];
          console.log(`[JobBuilder] loadWatermark latest snapshot metadata:`, latest.append_metadata);
          if (latest.append_metadata && latest.append_metadata.mode === 'incremental') {
            setTargetWatermark(latest.append_metadata);
            setIncrementalColumn(latest.append_metadata.column || '');
            
            // Symmetrically default the new filter value to the previous last_value (Last Ingested Value) to prevent data loss!
            setUserFilterValue(String(latest.append_metadata.last_value || ''));
          } else {
            setTargetWatermark(null);
            setUserFilterValue('');
          }
        } else {
          setTargetWatermark(null);
          setUserFilterValue('');
        }
      } catch (err) {
        console.error("Failed to load target table snapshots for watermarking:", err);
        setTargetWatermark(null);
        setUserFilterValue('');
      }
    };
    loadWatermark();
  }, [activeCatalog, activeDatabase, activeSchema, activeTable, ingestionMode]);

  // Poll Task Status handler
  useEffect(() => {
    if (task) {
      if (['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(task.status)) {
        if (task.status === 'SUCCEEDED') {
          triggerCatalogRefresh(); // Sync real-time workspace DDL sidebar
          setResult({
            success: true,
            message: t('transfer.successMessage', 'ETL Job pipeline has been compiled and executed successfully.'),
            data: task.data,
          });
        } else if (task.status === 'CANCELLED') {
          setResult({
            success: false,
            message: t('transfer.cancelledMessage', 'Pipeline execution was cancelled.'),
          });
        } else {
          setResult({
            success: false,
            message: task.error || t('transfer.failedMessage', 'Pipeline execution failed.'),
          });
        }
        setActiveTaskId(null);
      }
    }
  }, [task]);

  // Auto-detect and pre-select default Incremental Column based on schema properties
  useEffect(() => {
    if (ingestionMode !== 'create' || sourceColumns.length === 0 || incrementalColumn || hasAutoDetected) return;

    // 1. Look for 'created_at' (case-insensitive)
    const createdAtMatch = sourceColumns.find(col => col.name.toLowerCase().trim() === 'created_at');
    if (createdAtMatch) {
      setIncrementalColumn(createdAtMatch.name);
      setHasAutoDetected(true);
      return;
    }

    // 2. Look for any unique ID column (name is exactly 'id' or ends with '_id')
    const exactIdMatch = sourceColumns.find(col => col.name.toLowerCase().trim() === 'id');
    if (exactIdMatch) {
      setIncrementalColumn(exactIdMatch.name);
      setHasAutoDetected(true);
      return;
    }

    const idSuffixMatch = sourceColumns.find(col => col.name.toLowerCase().trim().endsWith('_id'));
    if (idSuffixMatch) {
      setIncrementalColumn(idSuffixMatch.name);
      setHasAutoDetected(true);
      return;
    }

    // 3. Look for any timestamp or datetime column
    const timestampMatch = sourceColumns.find(col => {
      const t = (col.data_type || '').toUpperCase().trim();
      return t.includes('TIME') || t.includes('DATE') || t.includes('TIMESTAMP');
    });
    if (timestampMatch) {
      setIncrementalColumn(timestampMatch.name);
      setHasAutoDetected(true);
      return;
    }

    // 4. Look for any auto-increment or index candidate columns
    const indexMatch = sourceColumns.find(col => {
      const name = col.name.toLowerCase().trim();
      return name === 'index' || name === 'order_id' || name === 'row_id' || name === 'id_col';
    });
    if (indexMatch) {
      setIncrementalColumn(indexMatch.name);
      setHasAutoDetected(true);
      return;
    }

    // Mark as auto-detected even if no candidate matches are found to prevent subsequent overrides
    setHasAutoDetected(true);
  }, [sourceColumns, ingestionMode, incrementalColumn, hasAutoDetected]);

  const handleFormChange = (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
    const { name, value } = e.target;
    setForm((prev) => {
      const nextForm = { ...prev, [name]: value };

      // Auto sync source table selection changes to SQL transform query and target view defaults
      if (name === 'tableName') {
        nextForm.targetTableName = value || '';
        nextForm.transformQuery = value ? `SELECT * FROM ${value}` : '';
        nextForm.name = value ? `Transfer ${value}` : '';
        setTargetTable(value || '');
        setIncrementalColumn(''); // Reset incremental column when source table switches!
        setHasAutoDetected(false); // Reset auto-detect state!
      }
      return nextForm;
    });
  };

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

  // Move from Step 1 to Step 2
  const handleNextToConfigure = async () => {
    if (!form.tableName) return;
    
    // Fetch source schema columns to compare
    try {
      const matchedConnection = remoteNamespaces.find(ns => ns.name === selectedConnectionName);
      const sourceSchema = ['postgresql', 'oracle', 'mssql'].includes(matchedConnection?.type || '') 
        ? (selectedSourceSchema || 'public') 
        : (matchedConnection?.type === 'mysql' ? selectedSourceDatabase : 'public');
        
      const srcDetails = await fetchSchema(selectedConnectionName, selectedSourceDatabase, sourceSchema, form.tableName);
      if (srcDetails && srcDetails.schema) {
        setSourceColumns(srcDetails.schema);
      }
    } catch {
      // Fallback: build simple columns from transformQuery if needed
      setSourceColumns([]);
    }

    // Auto check if the suggested table already exists in catalog
    isManualTabClick.current = false;
    const defaultCat = catalogs.length > 0 ? catalogs[0] : 'excalake';
    const tableToCheck = targetTable || form.targetTableName || form.tableName || '';
    const candidateClean = tableToCheck.toLowerCase().trim();
    try {
      const existingTables = await fetchTables(defaultCat, 'default', 'public');
      const exists = existingTables.some(t => t.name.toLowerCase().trim() === candidateClean);
      if (exists) {
        setIngestionMode('append');
        setActiveCatalog(defaultCat);
        setActiveDatabase('default');
        setActiveSchema('public');
        setActiveTable(tableToCheck);
        prevTargetDest.current = `${defaultCat}.default.public.${candidateClean}`;
      } else {
        setIngestionMode('create');
        setTargetCatalog(defaultCat);
        setTargetDatabase('default');
        setTargetSchema('public');
        setTargetTable(tableToCheck);
        prevTargetDest.current = `${defaultCat}.default.public.${candidateClean}`;
      }
    } catch {
      setIngestionMode('create');
      setTargetCatalog(defaultCat);
      setTargetDatabase('default');
      setTargetSchema('public');
      setTargetTable(tableToCheck);
      prevTargetDest.current = `${defaultCat}.default.public.${candidateClean}`;
    }

    setCurrentStep(2);
  };

  // Move from Step 2 to Step 3
  const handleNextToImport = () => {
    setResult(null);
    setActiveTaskId(null);
    setCurrentStep(3);
  };

  // Submit Job execution in Step 3
  const handleExecuteTransfer = async () => {
    setResult(null);
    setActiveTaskId(null);

    const matchedConnection = remoteNamespaces.find((ns) => ns.name === selectedConnectionName);
    if (!matchedConnection) return;

    try {
      const activeCat = ingestionMode === 'create' ? targetCatalog : activeCatalog;
      const activeSch = ingestionMode === 'create' ? targetSchema : activeSchema;
      const activeTbl = ingestionMode === 'create' ? targetTable : activeTable;
      const finalStorage = targetStorage;

      const payload = {
        name: form.name,
        schedule: form.schedule,
        source: {
          type: matchedConnection.type,
          properties: {
            host: matchedConnection.credentials.host,
            port: Number(matchedConnection.credentials.port),
            database: selectedSourceDatabase || matchedConnection.credentials.database,
            schema: ['postgresql', 'oracle', 'mssql'].includes(matchedConnection.type.toLowerCase().trim()) 
              ? (selectedSourceSchema || 'public') 
              : (matchedConnection.type === 'mysql' ? selectedSourceDatabase : 'public'),
            user: matchedConnection.credentials.user,
            password: matchedConnection.credentials.password,
            table_name: form.tableName,
          },
        },
        target: {
          type: form.targetType,
          namespace: finalStorage,
          catalog: activeCat,
          database: ingestionMode === 'create' ? targetDatabase : activeDatabase,
          schema: activeSch,
          table_name: activeTbl,
          mode: ingestionMode === 'create' ? 'overwrite' : 'append',
          schema_policy: ingestionMode === 'append' ? schemaPolicy : 'ignore',
          incremental_column: incrementalColumn || undefined,
          user_filter_value: (ingestionMode === 'append' && incrementalColumn) ? userFilterValue : undefined
        },
      };

      const res = await submitJob(payload);
      setActiveTaskId(res.task_id);
    } catch (err: any) {
      setResult({
        success: false,
        message: err.message || t('transfer.submissionError', 'An error occurred during pipeline submission.'),
      });
    }
  };

  const handleCancel = async () => {
    if (activeTaskId) {
      try {
        await cancelTask(activeTaskId);
      } catch (err) {
        console.error("Cancel failed", err);
      }
    }
  };

  return (
    <div style={styles.container}>
      {/* Wizard Header Timeline */}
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
        <div style={(currentStep >= 3 || (result && result.success)) ? styles.wizardStepActive : styles.wizardStep}>
          <span style={(result && result.success) ? styles.wizardBadgeCompleted : (currentStep === 3 ? styles.wizardBadgeActive : styles.wizardBadge)}>
            {(result && result.success) ? '✓' : '3'}
          </span>
          <span style={styles.wizardText}>{t('csv.stepImport', 'Import')}</span>
        </div>
      </div>

      {currentStep === 1 && (
        <>
          <div style={styles.header}>
            <h2 style={styles.titleStyle}>{t('sidebar.tableTransfer')}</h2>
          </div>

          <form style={styles.form}>
            <div style={styles.singleColumnWorkflowStyle}>
              
              {/* Section 1: Database Extraction Scope */}
              <div style={styles.sectionContainer}>
                <div style={styles.sectionHeader}>
                  <h3 style={styles.sectionTitle}>{t('transfer.sourceTable')}</h3>
                </div>
                
                <div style={styles.inputsRowGrid}>
                  {/* Connection Dropdown */}
                  <div style={styles.field}>
                    <label style={styles.label}>{t('catalog.catalog')}</label>
                    {remoteNamespaces.length === 0 ? (
                      <div style={styles.warningMessage}>
                        {t('catalog.emptyCatalogList')}
                      </div>
                    ) : (
                      <select
                        value={selectedConnectionName}
                        onChange={(e) => {
                          setSelectedConnectionName(e.target.value);
                          const matched = remoteNamespaces.find((n) => n.name === e.target.value);
                          if (matched) {
                            setForm((prev) => ({ ...prev, sourceType: matched.type }));
                          }
                        }}
                        style={styles.select}
                      >
                        {remoteNamespaces.map((ns) => (
                          <option key={ns.name} value={ns.name}>
                            {ns.name} ({ns.type})
                          </option>
                        ))}
                      </select>
                    )}
                  </div>

                  {/* Database/Service Dropdown */}
                  <div style={styles.field}>
                    <label style={styles.label}>
                      {['oracle'].includes(form.sourceType.toLowerCase().trim()) ? 'Service' : 'Database'}
                    </label>
                    {remoteNamespaces.length === 0 ? (
                      <input
                        type="text"
                        placeholder={t('transfer.sourceDatabasePlaceholder')}
                        value={selectedSourceDatabase}
                        onChange={(e) => setSelectedSourceDatabase(e.target.value)}
                        style={styles.input}
                      />
                    ) : sourceDatabasesLoading ? (
                      <div style={styles.inlineLoadingBadge}>{t('common.loading')}</div>
                    ) : (
                      <select
                        value={selectedSourceDatabase}
                        onChange={(e) => setSelectedSourceDatabase(e.target.value)}
                        style={styles.select}
                      >
                        {sourceDatabases.map((db) => (
                          <option key={db} value={db}>{db}</option>
                        ))}
                      </select>
                    )}
                  </div>

                  {/* Schema/Owner Dropdown (Conditionally rendered for 4-tier sources: postgres, oracle, mssql) */}
                  {['postgresql', 'oracle', 'mssql'].includes(form.sourceType.toLowerCase().trim()) && (
                    <div style={styles.field}>
                      <label style={styles.label}>
                        {['oracle'].includes(form.sourceType.toLowerCase().trim()) ? 'Owner' : 'Schema'}
                      </label>
                      {sourceSchemasLoading ? (
                        <div style={styles.inlineLoadingBadge}>{t('common.loading')}</div>
                      ) : (
                        <select
                          value={selectedSourceSchema}
                          onChange={(e) => setSelectedSourceSchema(e.target.value)}
                          style={styles.select}
                        >
                          {sourceSchemas.map((sch) => (
                            <option key={sch} value={sch}>{sch}</option>
                          ))}
                        </select>
                      )}
                    </div>
                  )}

                  {/* Table Dropdown */}
                  <div style={styles.field}>
                    <label style={styles.label}>{t('catalog.table')}</label>
                    {remoteNamespaces.length === 0 ? (
                      <input
                        type="text"
                        name="tableName"
                        value={form.tableName}
                        onChange={handleFormChange}
                        style={styles.input}
                        required
                      />
                    ) : sourceTablesLoading ? (
                      <div style={styles.inlineLoadingBadge}>{t('common.loading')}</div>
                    ) : sourceTables.length === 0 ? (
                      <div style={styles.warningMessage}>{t('catalog.emptyTableList')}</div>
                    ) : (
                      <select
                        name="tableName"
                        value={form.tableName}
                        onChange={handleFormChange}
                        style={styles.select}
                      >
                        {sourceTables.map((tbl) => (
                          <option key={tbl.name} value={tbl.name}>{tbl.name}</option>
                        ))}
                      </select>
                    )}
                  </div>
                </div>
              </div>

              {/* Section 2: Pipeline Metadata & Settings */}
              <div style={styles.sectionContainer}>
                <div style={styles.sectionHeader}>
                  <h3 style={styles.sectionTitle}>{t('common.settings')}</h3>
                </div>
                
                <div style={styles.inputsRowGrid}>
                  <div style={styles.field}>
                    <label style={styles.label}>{t('transfer.taskName')}</label>
                    <input
                      type="text"
                      name="name"
                      value={form.name}
                      onChange={handleFormChange}
                      required
                      style={styles.input}
                    />
                  </div>

                  <div style={styles.field}>
                    <label style={styles.label}>{t('common.schedule')}</label>
                    <select 
                      name="schedule" 
                      value={form.schedule} 
                      onChange={handleFormChange} 
                      style={styles.select}
                    >
                      <option value="manual">{t('transfer.manualExecution')}</option>
                      <option value="hourly">{t('transfer.hourlyTrigger')}</option>
                      <option value="daily">{t('transfer.dailyCron')}</option>
                    </select>
                  </div>
                </div>
              </div>

              {/* Step 1 Actions */}
              <div style={styles.wizardActions}>
                <div />
                <button
                  type="button"
                  onClick={handleNextToConfigure}
                  disabled={!form.tableName}
                  style={(!form.tableName) ? styles.scanBtnDisabled : styles.scanBtn}
                >
                  {t('transfer.next', 'Next ➔')}
                </button>
              </div>

            </div>
          </form>
        </>
      )}

      {currentStep === 2 && (
        <>
          <div style={styles.header}>
            <h2 style={styles.titleStyle}>{t('csv.stepConfigure', 'Configure')}</h2>
            <p style={styles.subtitleStyle}>
              Review target catalog alignments, map source schemas, and manage schema evolution policies.
            </p>
          </div>

          <SchemaConfigurePanel
            ingestionMode={ingestionMode}
            setIngestionMode={setIngestionMode}
            onManualModeChange={handleManualModeChange}
            schemaPolicy={schemaPolicy}
            setSchemaPolicy={setSchemaPolicy}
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
            incrementalColumn={incrementalColumn}
            setIncrementalColumn={setIncrementalColumn}
            targetWatermark={targetWatermark}
            userFilterValue={userFilterValue}
            setUserFilterValue={setUserFilterValue}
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
            columns={sourceColumns.map((col) => {
              const normalizeType = (tStr: string): string => {
                const t = (tStr || '').toUpperCase().trim();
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
              return {
                originalName: col.name,
                targetName: col.name,
                dataType: normalizeType(col.data_type),
                isNullable: col.is_nullable
              };
            })}
            targetColumns={targetColumns}
            targetTablesLoading={targetTablesLoading}
            isEditable={false}
            showPolicySelector={true}
          />

          {/* Step 2 Actions */}
          <div style={styles.wizardActions}>
            <button
              onClick={() => setCurrentStep(1)}
              style={styles.backBtn}
            >
              {t('csv.back', 'Back')}
            </button>
            <button
              onClick={handleNextToImport}
              disabled={ingestionMode === 'append' && (!activeTable || targetColumns.length === 0)}
              style={ingestionMode === 'append' && (!activeTable || targetColumns.length === 0) ? styles.scanBtnDisabled : styles.scanBtn}
            >
              {t('transfer.next', 'Next ➔')}
            </button>
          </div>
        </>
      )}

      {currentStep === 3 && (
        <>
          <div style={styles.header}>
            <h2 style={styles.titleStyle}>{t('csv.stepImport', 'Import')}</h2>
            <p style={styles.subtitleStyle}>
              Review the finalized table transfer execution plan and trigger the ingestion pipeline task.
            </p>
          </div>

          {/* Active Job Progress Loader */}
          {activeTaskId && (
            <div style={styles.panel}>
              <div style={styles.spinnerRow}>
                <svg className="animate-spin" viewBox="0 0 24 24" style={styles.spinnerIcon}>
                  <circle cx="12" cy="12" r="10" stroke="#CBD5E1" strokeWidth="4" fill="none" style={{ opacity: 0.25 }} />
                  <path fill="#2563EB" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" style={{ opacity: 0.75 }} />
                </svg>
                <div style={styles.progressTextColumn}>
                  <h4 style={styles.progressTitle}>
                    {ingestionMode === 'create'
                      ? 'Creating Target Table & Materializing Database Extraction...'
                      : 'Evolving Lakehouse Schema & Appending Database Extraction...'}
                  </h4>
                  <p style={styles.progressSubtitle}>
                    Running background pipeline thread. Polling active task status... ({elapsed}s elapsed). Please do not refresh.
                  </p>
                </div>
              </div>
              <button onClick={handleCancel} style={styles.cancelBtn}>
                {t('transfer.cancelJob', 'Cancel execution')}
              </button>
            </div>
          )}

          {/* Import Summary manifest card */}
          {!activeTaskId && !result && (
            <div style={styles.panel}>
              <h3 style={styles.summaryTitle}>Import Summary</h3>
              <div style={styles.summaryBlock}>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Source Connection</span>
                  <span style={styles.summaryValue}>{selectedConnectionName.toUpperCase()}</span>
                </div>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Source Schema & Table</span>
                  <span style={styles.summaryValue}>{selectedSourceDatabase}.{form.tableName}</span>
                </div>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Target Table Destination</span>
                  <span style={styles.summaryValue}>
                    {ingestionMode === 'create' ? `${targetCatalog}.${targetDatabase}.${targetSchema}.${targetTable}` : `${activeCatalog}.${activeDatabase}.${activeSchema}.${activeTable}`}
                  </span>
                </div>
                {ingestionMode === 'create' && (
                  <div style={styles.summaryRow}>
                    <span style={styles.summaryLabel}>Target Storage</span>
                    <span style={styles.summaryValue}>{targetStorage.toUpperCase()}</span>
                  </div>
                )}
                {ingestionMode === 'append' && (
                  <div style={styles.summaryRow}>
                    <span style={styles.summaryLabel}>Schema Evolution Policy</span>
                    <span style={styles.summaryValue}>{schemaPolicy === 'expand' ? 'EXPAND SCHEMA (ALTER ADD)' : 'IGNORE COLUMNS'}</span>
                  </div>
                )}
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Total Columns Mapped</span>
                  <span style={styles.summaryValue}>
                    {ingestionMode === 'create' ? sourceColumns.length : (
                      schemaPolicy === 'expand' ? sourceColumns.length : sourceColumns.filter(s => targetColumns.some(t => t.name.toLowerCase().trim() === s.name.toLowerCase().trim())).length
                    )}
                  </span>
                </div>
                <div style={styles.summaryRow}>
                  <span style={styles.summaryLabel}>Schedule</span>
                  <span style={styles.summaryValue}>{form.schedule.toUpperCase()}</span>
                </div>
              </div>
            </div>
          )}

          {/* Ingestion success summary statistics card */}
          {result && result.success && (
            <div style={styles.compactSuccessCard}>
              <div style={styles.successHeader}>
                <div style={styles.successCheckIconWrapper}>
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#10B981" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" className="lucide lucide-check"><path d="M20 6 9 17l-5-5"/></svg>
                </div>
                <div style={styles.successTitleColumn}>
                  <h4 style={styles.compactSuccessTitle}>Import completed</h4>
                  <p style={styles.successContextSub}>
                    {selectedConnectionName.toUpperCase()} ➔ {ingestionMode === 'create' ? `${targetCatalog}.${targetSchema}.${targetTable}` : `${activeCatalog}.${activeSchema}.${activeTable}`}
                  </p>
                </div>
              </div>
              
              <div style={styles.compactStatsGrid}>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>
                    {result.data && result.data.rows_written !== undefined ? result.data.rows_written.toLocaleString() : 'SUCCESS'}
                  </strong>
                  <span style={styles.compactStatLabel}>Rows Transferred</span>
                </div>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>
                    {elapsed > 0 ? `${elapsed}s` : '0.125s'}
                  </strong>
                  <span style={styles.compactStatLabel}>Duration</span>
                </div>
                <div style={styles.compactStatItem}>
                  <strong style={styles.compactStatValue}>
                    {ingestionMode === 'create' ? 'Create' : 'Append'}
                  </strong>
                  <span style={styles.compactStatLabel}>Mode</span>
                </div>
              </div>
            </div>
          )}

          {/* Task Failure alert block */}
          {result && !result.success && (
            <div style={styles.errorBox}>
              <h4 style={styles.boxTitle}>⚠️ Pipeline Execution Failed</h4>
              <p style={styles.boxText}>{result.message}</p>
            </div>
          )}

          {/* Step 3 Actions */}
          {!activeTaskId && (
            <div style={styles.wizardActions}>
              {result && result.success ? (
                <div style={{ display: 'flex', width: '100%', justifyContent: 'flex-end', gap: '12px' }}>
                  <button
                    onClick={() => {
                      setCurrentStep(1);
                      setResult(null);
                    }}
                    style={styles.backBtn}
                  >
                    {t('csv.done', 'Done')}
                  </button>
                  <button
                    onClick={() => {
                      triggerCatalogRefresh();
                      window.location.reload();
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
                    onClick={handleExecuteTransfer}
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
    backgroundColor: '#10B981',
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
  titleStyle: {
    margin: '0 0 4px 0',
    fontSize: '18px',
    fontWeight: 800,
    color: '#0F172A',
    letterSpacing: '-0.5px',
  },
  subtitleStyle: {
    margin: '0',
    fontSize: '12.5px',
    color: '#64748B',
    lineHeight: 1.5,
  },
  form: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  singleColumnWorkflowStyle: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  sectionContainer: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '12px',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
  },
  sectionHeader: {
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '6px',
    marginBottom: '10px',
  },
  sectionTitle: {
    margin: '0',
    fontSize: '14.5px',
    fontWeight: 700,
    color: '#1E293B',
  },
  inputsRowGrid: {
    display: 'flex',
    gap: '12px',
    flexWrap: 'wrap',
  },
  field: {
    flex: '1',
    minWidth: '220px',
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  fieldFull: {
    width: '100%',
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
    cursor: 'pointer',
    fontFamily: 'inherit',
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
  textarea: {
    padding: '8px 10px',
    fontSize: '12.5px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    fontFamily: 'monospace',
    boxSizing: 'border-box',
    width: '100%',
  },
  sqlContainer: {
    border: '1px solid #CBD5E1',
    borderRadius: '8px',
    overflow: 'hidden',
  },
  warningMessage: {
    fontSize: '12px',
    color: '#991B1B',
    backgroundColor: '#FEF2F2',
    padding: '6px 10px',
    borderRadius: '6px',
    border: '1px solid #FEE2E2',
  },
  inlineLoadingBadge: {
    fontSize: '12px',
    color: '#2563EB',
    backgroundColor: '#EFF6FF',
    padding: '6px 10px',
    borderRadius: '6px',
    border: '1px solid #DBEAFE',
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
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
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
  radioGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  radioLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    fontSize: '13px',
    color: '#334155',
    cursor: 'pointer',
  },
  radioButton: {
    width: '16px',
    height: '16px',
    cursor: 'pointer',
  },
  panelList: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
    padding: '12px',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  tableWrapper: {
    border: '1px solid #E2E8F0',
    borderRadius: '6px',
    overflow: 'hidden',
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
  matchBadge: {
    backgroundColor: '#EFF6FF',
    color: '#2563EB',
    fontSize: '11px',
    fontWeight: 700,
    padding: '2px 8px',
    borderRadius: '12px',
  },
  badgeBase: {
    fontSize: '11px',
    fontWeight: 700,
    padding: '2px 8px',
    borderRadius: '12px',
  },
  badgeSuccess: {
    backgroundColor: '#D1FAE5',
    color: '#065F46',
  },
  badgePrimary: {
    backgroundColor: '#DBEAFE',
    color: '#1E40AF',
  },
  badgeWarning: {
    backgroundColor: '#FEF3C7',
    color: '#92400E',
  },
  badgeMuted: {
    backgroundColor: '#F1F5F9',
    color: '#475569',
  },
  wizardActions: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: '10px',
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
  scanBtn: {
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    border: 'none',
    height: '38px',
    padding: '0 20px',
    borderRadius: '8px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 150ms ease',
  },
  scanBtnDisabled: {
    backgroundColor: '#E2E8F0',
    color: '#94A3B8',
    border: 'none',
    height: '38px',
    padding: '0 20px',
    borderRadius: '8px',
    fontSize: '13px',
    fontWeight: 600,
    cursor: 'not-allowed',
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
  cancelBtn: {
    backgroundColor: '#FEF2F2',
    color: '#991B1B',
    border: '1px solid #FEE2E2',
    height: '34px',
    padding: '0 16px',
    borderRadius: '6px',
    fontSize: '12.5px',
    fontWeight: 600,
    cursor: 'pointer',
    alignSelf: 'flex-start',
    transition: 'all 150ms ease',
  },
  summaryTitle: {
    margin: '0 0 4px 0',
    fontSize: '15px',
    fontWeight: 700,
    color: '#1E293B',
  },
  summaryBlock: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    padding: '8px 0',
  },
  summaryRow: {
    display: 'flex',
    alignItems: 'baseline',
    justifyContent: 'space-between',
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '8px',
  },
  summaryLabel: {
    fontSize: '12px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
    letterSpacing: '0.05em',
  },
  summaryValue: {
    fontSize: '13.5px',
    fontWeight: 700,
    color: '#0F172A',
    fontFamily: 'monospace',
  },
  compactSuccessCard: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderLeft: '4px solid #10B981',
    borderRadius: '12px',
    padding: '24px',
    boxSizing: 'border-box',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '20px',
  },
  successHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
  },
  successCheckIconWrapper: {
    width: '36px',
    height: '36px',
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
    fontSize: '16px',
    fontWeight: 700,
    color: '#0F172A',
  },
  successContextSub: {
    margin: '0',
    fontSize: '13px',
    color: '#64748B',
    fontWeight: 500,
  },
  compactStatsGrid: {
    display: 'flex',
    gap: '32px',
    flexWrap: 'wrap',
    paddingTop: '12px',
    borderTop: '1px solid #F1F5F9',
  },
  compactStatItem: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    minWidth: '100px',
  },
  compactStatValue: {
    fontSize: '18px',
    fontWeight: 800,
    color: '#1E293B',
  },
  compactStatLabel: {
    fontSize: '11px',
    fontWeight: 600,
    color: '#64748B',
    textTransform: 'uppercase',
  },
  errorBox: {
    backgroundColor: '#FEF2F2',
    border: '1px solid #FEE2E2',
    borderRadius: '8px',
    padding: '16px',
    boxSizing: 'border-box',
  },
  boxTitle: {
    margin: '0 0 6px 0',
    fontSize: '13.5px',
    fontWeight: 700,
    color: '#991B1B',
  },
  boxText: {
    margin: '0',
    fontSize: '13px',
    color: '#7F1D1D',
    lineHeight: 1.5,
  },
};

export default JobBuilder;
