import React from 'react';
import { useTranslation } from 'react-i18next';

export interface IngestColumn {
  originalName: string;
  targetName: string;
  dataType: string;
  isNullable: boolean;
  isPrimaryKey?: boolean;
}

export interface TargetTableColumn {
  name: string;
  data_type: string;
  is_nullable: boolean;
}

export interface ColumnMappingStatus {
  sourceName: string;
  targetName: string;
  dataType: string;
  status: 'Exact Match' | 'Will Add Column' | 'Will Fill NULL' | 'Ignored';
}

interface SchemaConfigurePanelProps {
  // Mode configuration & policies
  ingestionMode: 'create' | 'append';
  setIngestionMode: (mode: 'create' | 'append') => void;
  schemaPolicy: 'expand' | 'ignore';
  setSchemaPolicy: (policy: 'expand' | 'ignore') => void;
  
  // "Create Table" state variables
  targetCatalog: string;
  setTargetCatalog: (val: string) => void;
  targetDatabase: string;
  setTargetDatabase: (val: string) => void;
  targetSchema: string;
  setTargetSchema: (val: string) => void;
  targetTable: string;
  setTargetTable: (val: string) => void;
  targetStorage: string;
  setTargetStorage: (val: string) => void;
  locations: string[]; // Available physical storage mappings
  
  // "Append" cascading state variables
  catalogs: string[];
  activeCatalog: string;
  setActiveCatalog: (val: string) => void;
  databases: string[];
  activeDatabase: string;
  setActiveDatabase: (val: string) => void;
  schemas: string[];
  activeSchema: string;
  setActiveSchema: (val: string) => void;
  tables: string[];
  activeTable: string;
  setActiveTable: (val: string) => void;
  
  // Schema alignments
  columns: IngestColumn[]; // Active columns list (source / mapped)
  targetColumns: TargetTableColumn[]; // Existing target columns list
  targetTablesLoading?: boolean;

  // Watermark incremental column for Create Table
  incrementalColumn?: string;
  setIncrementalColumn?: (val: string) => void;

  // Incremental append watermark props
  targetWatermark?: any;
  userFilterValue?: string;
  setUserFilterValue?: (val: string) => void;

  // Behaviour control flags (Symmetrical Custom Overrides)
  isEditable: boolean; // True for CSV Import (allows editing types/names); False for Table Transfer (read-only list)
  showPolicySelector: boolean; // True for Table Transfer; False for CSV Import
  
  onUpdateColumnName?: (idx: number, name: string) => void;
  onUpdateColumnType?: (idx: number, type: string) => void;
  onUpdateColumnNullable?: (idx: number, val: boolean) => void;
  onUpdateColumnPrimaryKey?: (idx: number, val: boolean) => void;
  onToggleForceVarchar?: () => void;
  forceVarchar?: boolean;
  onManualModeChange?: (mode: 'create' | 'append') => void;
}

export const SchemaConfigurePanel: React.FC<SchemaConfigurePanelProps> = ({
  ingestionMode,
  setIngestionMode,
  schemaPolicy,
  setSchemaPolicy,
  targetCatalog,
  setTargetCatalog,
  targetDatabase,
  setTargetDatabase,
  targetSchema,
  setTargetSchema,
  targetTable,
  setTargetTable,
  targetStorage,
  setTargetStorage,
  locations,
  catalogs,
  activeCatalog,
  setActiveCatalog,
  databases,
  activeDatabase,
  setActiveDatabase,
  schemas,
  activeSchema,
  setActiveSchema,
  tables,
  activeTable,
  setActiveTable,
  columns,
  targetColumns,
  targetTablesLoading = false,
  incrementalColumn,
  setIncrementalColumn,
  targetWatermark,
  userFilterValue,
  setUserFilterValue,
  isEditable,
  showPolicySelector,
  onUpdateColumnName,
  onUpdateColumnType,
  onUpdateColumnNullable,
  onUpdateColumnPrimaryKey,
  onToggleForceVarchar,
  forceVarchar = false,
  onManualModeChange,
}) => {
  const { t } = useTranslation();

  const availableParquetTypes = [
    'STRING', 'LONG', 'INT', 'DOUBLE', 'FLOAT', 'BOOLEAN', 'TIMESTAMP'
  ];

  // Symmetrically compute columns mapping status inside the shared panel
  const computeColumnMappings = (): ColumnMappingStatus[] => {
    if (columns.length === 0) return [];
    
    const mappings: ColumnMappingStatus[] = [];
    const targetMap = new Map<string, TargetTableColumn>();
    targetColumns.forEach((c) => targetMap.set(c.name.toLowerCase().trim(), c));

    // Map source columns
    columns.forEach((sCol) => {
      const cleanName = sCol.originalName.toLowerCase().trim();
      const matched = targetMap.get(cleanName);

      if (matched) {
        mappings.push({
          sourceName: sCol.originalName,
          targetName: matched.name,
          dataType: matched.data_type,
          status: 'Exact Match'
        });
      } else {
        if (schemaPolicy === 'expand') {
          mappings.push({
            sourceName: sCol.originalName,
            targetName: sCol.originalName,
            dataType: sCol.dataType,
            status: 'Will Add Column'
          });
        } else {
          mappings.push({
            sourceName: sCol.originalName,
            targetName: '(Ignored)',
            dataType: sCol.dataType,
            status: 'Ignored'
          });
        }
      }
    });

    // Symmetrically map extra columns in target that will receive nulls
    const srcNames = new Set(columns.map((c) => c.originalName.toLowerCase().trim()));
    targetColumns.forEach((tCol) => {
      if (!srcNames.has(tCol.name.toLowerCase().trim())) {
        mappings.push({
          sourceName: '(NULL)',
          targetName: tCol.name,
          dataType: tCol.data_type,
          status: 'Will Fill NULL'
        });
      }
    });

    return mappings;
  };

  const columnMappings = computeColumnMappings();

  return (
    <>
      {/* Mode Switcher Toggle */}
      <div style={styles.modeTogglePanel}>
        <button
          type="button"
          onClick={() => {
            if (onManualModeChange) {
              onManualModeChange('create');
            } else {
              setIngestionMode('create');
            }
          }}
          style={{
            ...styles.modeToggleBtn,
            backgroundColor: ingestionMode === 'create' ? '#2563EB' : '#FFFFFF',
            color: ingestionMode === 'create' ? '#FFFFFF' : '#475569',
            borderColor: ingestionMode === 'create' ? '#2563EB' : '#CBD5E1',
          }}
        >
          🆕 {t('csv.createTable', 'Create Table')}
        </button>
        <button
          type="button"
          onClick={() => {
            if (onManualModeChange) {
              onManualModeChange('append');
            } else {
              setIngestionMode('append');
            }
          }}
          style={{
            ...styles.modeToggleBtn,
            backgroundColor: ingestionMode === 'append' ? '#2563EB' : '#FFFFFF',
            color: ingestionMode === 'append' ? '#FFFFFF' : '#475569',
            borderColor: ingestionMode === 'append' ? '#2563EB' : '#CBD5E1',
          }}
        >
          📥 {t('csv.append', 'Append')}
        </button>
      </div>

      {/* Target Config Card */}
      {ingestionMode === 'create' ? (
        <div style={styles.panel}>
          <h3 style={styles.panelTitle}>🎯 {t('transfer.destinationTable', 'Destination Table')}</h3>
          <div style={styles.formRow}>
            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.catalog')}</label>
              <select
                value={targetCatalog}
                onChange={(e) => setTargetCatalog(e.target.value)}
                style={styles.select}
              >
                {catalogs.map((c) => (
                  <option key={c} value={c}>
                    {c.toUpperCase()}
                  </option>
                ))}
              </select>
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>Database</label>
              <input
                type="text"
                value={targetDatabase}
                onChange={(e) => setTargetDatabase(e.target.value)}
                style={styles.input}
                required
              />
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.schema')}</label>
              <input
                type="text"
                value={targetSchema}
                onChange={(e) => setTargetSchema(e.target.value)}
                style={styles.input}
                required
              />
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.table')}</label>
              <input
                type="text"
                value={targetTable}
                onChange={(e) => setTargetTable(e.target.value)}
                style={styles.input}
                required
              />
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.storageLocation')}</label>
              <select
                value={targetStorage}
                onChange={(e) => setTargetStorage(e.target.value)}
                style={styles.select}
              >
                {locations.map((loc) => (
                  <option key={loc} value={loc}>{loc.toUpperCase()}</option>
                ))}
              </select>
            </div>

            {setIncrementalColumn && (
              <div style={styles.formGroup}>
                <label style={styles.label}>Incremental Column (Optional)</label>
                <select
                  value={incrementalColumn || ''}
                  onChange={(e) => setIncrementalColumn(e.target.value)}
                  style={styles.select}
                >
                  <option value="">-- None (Full Load) --</option>
                  {columns.map((col) => (
                    <option key={col.originalName} value={col.targetName || col.originalName}>
                      {col.targetName || col.originalName} ({col.dataType})
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
        </div>
      ) : (
        <div style={styles.panel}>  {/* Append Mode */}
          <h3 style={styles.panelTitle}>🎯 {t('transfer.destinationTable', 'Destination Table')}</h3>
          <div style={styles.formRow}>
            <div style={styles.formGroup}>
              <label style={styles.label}>Storage Location</label>
              <select
                value={targetStorage}
                onChange={(e) => setTargetStorage(e.target.value)}
                style={styles.select}
              >
                {locations.map((loc) => (
                  <option key={loc} value={loc}>{loc.toUpperCase()}</option>
                ))}
              </select>
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.catalog')}</label>
              <select
                value={activeCatalog}
                onChange={(e) => setActiveCatalog(e.target.value)}
                style={styles.select}
              >
                {catalogs.map((c) => (
                  <option key={c} value={c}>{c.toUpperCase()}</option>
                ))}
              </select>
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>Database</label>
              <select
                value={activeDatabase}
                onChange={(e) => setActiveDatabase(e.target.value)}
                style={styles.select}
                disabled={databases.length === 0}
              >
                {databases.map((db) => (
                  <option key={db} value={db}>{db}</option>
                ))}
              </select>
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.schema')}</label>
              <select
                value={activeSchema}
                onChange={(e) => setActiveSchema(e.target.value)}
                style={styles.select}
                disabled={schemas.length === 0}
              >
                {schemas.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>

            <div style={styles.formGroup}>
              <label style={styles.label}>{t('catalog.table')}</label>
              {targetTablesLoading ? (
                <div style={styles.inlineLoadingBadge}>{t('common.loading')}</div>
              ) : (
                <select
                  value={activeTable}
                  onChange={(e) => setActiveTable(e.target.value)}
                  style={styles.select}
                  disabled={tables.length === 0}
                >
                  {tables.map((tName) => (
                    <option key={tName} value={tName}>{tName}</option>
                  ))}
                </select>
              )}
            </div>
          </div>
        </div>
      )}

      {ingestionMode === 'append' && setUserFilterValue && (
        <div style={styles.panel}>
          <h3 style={styles.panelTitle}>⚡ Incremental Sync</h3>
          <div style={styles.formRow}>
            <div style={styles.formGroup}>
              <label style={styles.label}>Incremental Column</label>
              <select
                value={incrementalColumn || ''}
                onChange={(e) => {
                  const val = e.target.value;
                  if (setIncrementalColumn) setIncrementalColumn(val);
                  
                  // Symmetrically default the new filter value to the previous last_value (Last Ingested Value) to prevent data loss!
                  setUserFilterValue(targetWatermark?.last_value ? String(targetWatermark.last_value) : '');
                }}
                style={styles.select}
              >
                <option value="">-- None (Full Load Append) --</option>
                {targetColumns.map((col) => (
                  <option key={col.name} value={col.name}>
                    {col.name} ({col.data_type})
                  </option>
                ))}
              </select>
            </div>

            {incrementalColumn && (
              <>
                <div style={styles.formGroup}>
                  <label style={styles.label}>Last Ingested Value</label>
                  <input 
                    type="text" 
                    value={targetWatermark?.last_value ? String(targetWatermark.last_value) : '-- None (Initial Incremental Sync) --'} 
                    disabled 
                    style={{ ...styles.input, backgroundColor: '#F1F5F9', color: '#64748B', cursor: 'not-allowed' }} 
                  />
                </div>
                <div style={styles.formGroup}>
                  <label style={styles.label}>New Filter Value</label>
                  <input 
                    type="text" 
                    value={userFilterValue} 
                    onChange={(e) => setUserFilterValue(e.target.value)} 
                    style={styles.input} 
                    placeholder="Enter new filter boundary value..."
                  />
                </div>
              </>
            )}
          </div>
          {incrementalColumn && (
            <div style={{ marginTop: '8px', fontSize: '12.5px', color: '#059669', fontFamily: 'monospace', fontWeight: 600 }}>
              Constructed Ingestion Filter: {incrementalColumn} &gt; '{userFilterValue}'
            </div>
          )}
        </div>
      )}

      {/* Mode B Schema Evolution Radio Selector Policy Block */}
      {ingestionMode === 'append' && showPolicySelector && (
        <div style={styles.panel}>
          <h3 style={styles.panelTitle}>🧬 Schema Evolution</h3>
          <div style={styles.radioGroup}>
            <label style={styles.radioLabel}>
              <input
                type="radio"
                name="schemaPolicy"
                value="expand"
                checked={schemaPolicy === 'expand'}
                onChange={() => setSchemaPolicy('expand')}
                style={styles.radioButton}
              />
              <span>Expand Schema</span>
            </label>
            <label style={styles.radioLabel}>
              <input
                type="radio"
                name="schemaPolicy"
                value="ignore"
                checked={schemaPolicy === 'ignore'}
                onChange={() => setSchemaPolicy('ignore')}
                style={styles.radioButton}
              />
              <span>Ignore extra columns</span>
            </label>
          </div>
        </div>
      )}

      {/* Columns Alignment Mapping review table */}
      <div style={styles.panelList}>
        <div style={styles.panelListHeaderRow}>
          <h3 style={styles.panelTitle}>
            {ingestionMode === 'create' ? (<>📝 {t('catalog.schema')}</>) : (<>🔗 {t('catalog.schema')}</>)}
          </h3>
          {ingestionMode === 'create' && isEditable && onToggleForceVarchar && (
            <div style={styles.toggleWrapper}>
              <span style={styles.toggleLabel}>Force All Columns to VARCHAR</span>
              <input 
                type="checkbox"
                checked={forceVarchar}
                onChange={onToggleForceVarchar}
                style={styles.toggleSwitch}
              />
            </div>
          )}
        </div>

        <div style={styles.tableWrapper}>
          <table style={styles.table}>
            <thead>
              <tr style={styles.theadRow}>
                <th style={styles.th}>Source Column</th>
                <th style={styles.th}>Target Column</th>
                <th style={styles.th}>Type</th>
                {ingestionMode === 'create' && isEditable && (
                  <>
                    <th style={{ ...styles.th, textAlign: 'center' }}>Nullable</th>
                    <th style={{ ...styles.th, textAlign: 'center' }}>Primary Key</th>
                  </>
                )}
                {ingestionMode === 'append' && <th style={styles.th}>Status</th>}
              </tr>
            </thead>
            <tbody>
              {ingestionMode === 'create' ? (
                columns.map((col, idx) => (
                  <tr key={idx} style={idx % 2 === 0 ? styles.trEven : styles.trOdd}>
                    <td style={{ ...styles.td, fontWeight: 600, color: '#475569' }}>{col.originalName}</td>
                    <td style={styles.td}>
                      {isEditable && onUpdateColumnName ? (
                        <input
                          type="text"
                          value={col.targetName}
                          onChange={(e) => onUpdateColumnName(idx, e.target.value)}
                          style={styles.inputCell}
                        />
                      ) : (
                        col.targetName
                      )}
                    </td>
                    <td style={styles.td}>
                      {isEditable && onUpdateColumnType ? (
                        <select
                          value={col.dataType}
                          onChange={(e) => onUpdateColumnType(idx, e.target.value)}
                          style={styles.selectCell}
                          disabled={forceVarchar}
                        >
                          {availableParquetTypes.map((tStr) => (
                            <option key={tStr} value={tStr}>{tStr}</option>
                          ))}
                        </select>
                      ) : (
                        <span style={styles.readOnlyType}>
                          {col.dataType ? col.dataType.toUpperCase() : 'STRING'}
                        </span>
                      )}
                    </td>
                    {isEditable && (
                      <>
                        <td style={{ ...styles.td, textAlign: 'center' }}>
                          <input
                            type="checkbox"
                            checked={col.isNullable}
                            onChange={(e) => onUpdateColumnNullable && onUpdateColumnNullable(idx, e.target.checked)}
                            style={{ cursor: 'pointer' }}
                          />
                        </td>
                        <td style={{ ...styles.td, textAlign: 'center' }}>
                          <input
                            type="checkbox"
                            checked={col.isPrimaryKey || false}
                            onChange={(e) => onUpdateColumnPrimaryKey && onUpdateColumnPrimaryKey(idx, e.target.checked)}
                            style={{ cursor: 'pointer' }}
                          />
                        </td>
                      </>
                    )}
                  </tr>
                ))
              ) : (
                // Append mode column mapping row layouts
                columnMappings.map((mapping, idx) => (
                  <tr key={idx} style={idx % 2 === 0 ? styles.trEven : styles.trOdd}>
                    <td style={{ ...styles.td, fontWeight: 600, color: '#475569' }}>{mapping.sourceName}</td>
                    <td style={styles.td}>
                      {isEditable && onUpdateColumnName ? (
                        <select
                          value={mapping.targetName}
                          onChange={(e) => onUpdateColumnName(idx, e.target.value)}
                          style={styles.selectCell}
                        >
                          <option value="">[ Skip Ingesting Column ]</option>
                          {targetColumns.map((tc) => (
                            <option key={tc.name} value={tc.name}>{tc.name}</option>
                          ))}
                        </select>
                      ) : (
                        mapping.targetName
                      )}
                    </td>
                    <td style={styles.td}>
                      <span style={styles.readOnlyType}>
                        {mapping.dataType ? mapping.dataType.toUpperCase() : 'STRING'}
                      </span>
                    </td>
                    <td style={styles.td}>
                      <span style={{
                        ...styles.badgeBase,
                        ...(mapping.status === 'Exact Match' ? styles.badgeSuccess : 
                           mapping.status === 'Will Add Column' ? styles.badgePrimary : 
                           mapping.status === 'Will Fill NULL' ? styles.badgeWarning : styles.badgeMuted)
                      }}>
                        {mapping.status}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
};

const styles: { [key: string]: React.CSSProperties } = {
  panel: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '12px',
    padding: '24px',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
  },
  panelTitle: {
    margin: '0',
    fontSize: '16px',
    fontWeight: 700,
    color: '#1E293B',
  },
  formRow: {
    display: 'flex',
    gap: '16px',
    flexWrap: 'wrap',
  },
  formGroup: {
    flex: '1',
    minWidth: '220px',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  label: {
    fontSize: '12px',
    fontWeight: 600,
    color: '#475569',
  },
  select: {
    height: '38px',
    padding: '0 12px',
    fontSize: '13px',
    borderRadius: '8px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    cursor: 'pointer',
    fontFamily: 'inherit',
  },
  input: {
    height: '38px',
    padding: '0 12px',
    fontSize: '13px',
    borderRadius: '8px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
  },
  inputCell: {
    height: '30px',
    padding: '0 8px',
    fontSize: '12.5px',
    borderRadius: '6px',
    border: '1px solid #CBD5E1',
    backgroundColor: '#FFFFFF',
    color: '#1E293B',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    width: '100%',
  },
  selectCell: {
    height: '30px',
    padding: '0 8px',
    fontSize: '12.5px',
    borderRadius: '6px',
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
    fontSize: '12.5px',
    fontWeight: 600,
    color: '#64748B',
    fontFamily: 'monospace',
  },
  radioGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  radioLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    fontSize: '13.5px',
    color: '#334155',
    cursor: 'pointer',
  },
  radioButton: {
    width: '18px',
    height: '18px',
    cursor: 'pointer',
  },
  panelList: {
    backgroundColor: '#FFFFFF',
    border: '1px solid #E2E8F0',
    borderRadius: '12px',
    padding: '24px',
    boxShadow: '0 1px 3px 0 rgba(0, 0, 0, 0.05)',
    display: 'flex',
    flexDirection: 'column',
    gap: '20px',
  },
  panelListHeaderRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    borderBottom: '1px solid #F1F5F9',
    paddingBottom: '16px',
  },
  toggleWrapper: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  toggleLabel: {
    fontSize: '12.5px',
    fontWeight: 600,
    color: '#475569',
  },
  toggleSwitch: {
    width: '36px',
    height: '18px',
    cursor: 'pointer',
  },
  tableWrapper: {
    border: '1px solid #E2E8F0',
    borderRadius: '8px',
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
    padding: '12px 16px',
    fontSize: '12px',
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
    padding: '12px 16px',
    fontSize: '13px',
    color: '#334155',
  },
  inlineLoadingBadge: {
    fontSize: '12.5px',
    color: '#2563EB',
    backgroundColor: '#EFF6FF',
    padding: '8px 12px',
    borderRadius: '6px',
    border: '1px solid #DBEAFE',
  },
  modeTogglePanel: {
    display: 'flex',
    gap: '12px',
  },
  modeToggleBtn: {
    flex: '1',
    height: '42px',
    fontSize: '13.5px',
    fontWeight: 600,
    borderRadius: '8px',
    border: '1px solid',
    cursor: 'pointer',
    transition: 'all 150ms ease',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '8px',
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
};

export default SchemaConfigurePanel;
