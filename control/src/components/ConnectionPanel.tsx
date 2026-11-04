import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useDatabaseSession } from '../context/DatabaseSessionContext';
import { openDatabaseSession } from '../services/api';

export const ConnectionPanel: React.FC = () => {
  const { t } = useTranslation();
  const { registerRemoteNamespace, setSessionToken, setDatabaseAuthenticated, triggerCatalogRefresh } = useDatabaseSession();

  // Local state for credentials setup
  const [nsName, setNsName] = useState('');
  const [sourceType, setSourceType] = useState('postgresql');
  const [host, setHost] = useState('');
  const [port, setPort] = useState(5432);
  const [database, setDatabase] = useState('postgres');
  const [user, setUser] = useState('');
  const [password, setPassword] = useState('');

  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{ success: boolean; message: string } | null>(null);

  // Sync port default value on source type changes
  const handleTypeChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const val = e.target.value;
    setSourceType(val);
    if (val === 'postgresql') {
      setPort(5432);
      setDatabase('postgres');
    }
    else if (val === 'mysql') {
      setPort(3306);
      setDatabase('');
    }
    else if (val === 'mssql') {
      setPort(1433);
      setDatabase('master');
    }
    else if (val === 'oracle') {
      setPort(1521);
      setDatabase('ORCLPDB1');
    }
    else if (val === 'sqlite') {
      setPort(0);
      setDatabase('');
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const canonicalName = nsName.trim().toLowerCase();
    if (!canonicalName) return;

    setLoading(true);
    setResult(null);

    const creds = {
      host: host,
      port: Number(port),
      database: database,
      user: user,
      password: password,
    };

    try {
      // 1. Initiate backend session layer handshake via /api/v1/namespaces/open
      const sessionResult = await openDatabaseSession(creds, sourceType, canonicalName);
      
      // 2. Set the global session token in memory state
      setSessionToken(sessionResult.session_token);
      setDatabaseAuthenticated(true);
      
      // 3. Register remote namespace in volatile Context
      registerRemoteNamespace(canonicalName, sourceType, creds, sessionResult.session_token);

      // Trigger catalog refresh to invalidate metadata cache so that switching to 'Data Explorer' loads the new namespace/catalog!
      triggerCatalogRefresh();

      // 4. Cache connection metadata (excluding password) for re-authentication / timeout recovery
      localStorage.setItem('last_connected_namespace_name', canonicalName);
      localStorage.setItem('last_connected_namespace_type', sourceType);
      localStorage.setItem('last_connected_namespace_creds', JSON.stringify({
        host,
        port: Number(port),
        database,
        user,
      }));

      setResult({
        success: true,
        message: t('connection.successMessage', { name: canonicalName }),
      });

      // Clear input fields (including the password)
      setNsName('');
      setHost('');
      setDatabase('');
      setUser('');
      setPassword('');
    } catch (err: any) {
      setResult({
        success: false,
        message: err.message || t('connection.errorMessage'),
      });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={styles.container}>
      <div style={styles.header}>
        <h2 style={styles.title}>{t('connection.title')}</h2>
      </div>

      <form onSubmit={handleSubmit} style={styles.form}>
        <div style={styles.section}>
          <div style={styles.grid}>
            <div style={styles.field}>
              <label style={styles.label}>{t('connection.catalogName')}</label>
              <input
                type="text"
                placeholder={t('connection.catalogPlaceholder')}
                value={nsName}
                onChange={(e) => setNsName(e.target.value)}
                required
                style={styles.input}
              />
            </div>

            <div style={styles.field}>
              <label style={styles.label}>{t('connection.databaseType')}</label>
              <select value={sourceType} onChange={handleTypeChange} style={styles.select}>
                <option value="postgresql">PostgreSQL</option>
                <option value="mysql">MySQL</option>
                <option value="mssql">MSSQL</option>
                <option value="oracle">Oracle</option>
                {/*
                <option value="sqlite">SQLite File Attachment</option>
                <option value="mock_db">Simulated Memory Database (Test)</option>  */}
              </select>
            </div>

            {sourceType !== 'sqlite' && sourceType !== 'mock_db' && (
              <>
                <div style={styles.field}>
                  <label style={styles.label}>{t('connection.hostAddress')}</label>
                  <input
                    type="text"
                    placeholder={t('connection.hostPlaceholder')}
                    value={host}
                    onChange={(e) => setHost(e.target.value)}
                    required
                    style={styles.input}
                  />
                </div>

                <div style={styles.field}>
                  <label style={styles.label}>{t('connection.port')}</label>
                  <input
                    type="number"
                    value={port}
                    onChange={(e) => setPort(Number(e.target.value))}
                    required
                    style={styles.input}
                  />
                </div>
              </>
            )}

            <div style={styles.fieldFull}>
              <label style={styles.label}>
                {sourceType === 'oracle' ? 'Service' : sourceType === 'sqlite' ? t('connection.sqliteFilePath') : t('connection.databaseName')}
              </label>
              <input
                type="text"
                placeholder={sourceType === 'oracle' ? 'e.g. ORCLPDB1' : sourceType === 'sqlite' ? t('connection.sqlitePlaceholder') : ''}
                value={database}
                onChange={(e) => setDatabase(e.target.value)}
                required={sourceType !== 'mysql'}
                style={styles.input}
              />
            </div>

            {sourceType !== 'sqlite' && sourceType !== 'mock_db' && (
              <>
                <div style={styles.field}>
                  <label style={styles.label}>{t('connection.username')}</label>
                  <input
                    type="text"
                    placeholder={t('connection.usernamePlaceholder')}
                    value={user}
                    onChange={(e) => setUser(e.target.value)}
                    required
                    style={styles.input}
                  />
                </div>

                <div style={styles.field}>
                  <label style={styles.label}>{t('connection.password')}</label>
                  <input
                    type="password"
                    placeholder={t('connection.passwordPlaceholder')}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    style={styles.input}
                  />
                </div>
              </>
            )}
          </div>
        </div>

        <button type="submit" disabled={loading} style={loading ? styles.submitBtnDisabled : styles.submitBtn}>
          {loading ? t('connection.loadingBtn') : t('connection.addBtn')}
        </button>
      </form>

      {result && (
        <div style={result.success ? styles.successBox : styles.errorBox}>
          <h4 style={styles.boxTitle}>{result.success ? t('connection.successTitle') : t('connection.errorTitle')}</h4>
          <p style={styles.boxText}>{result.message}</p>
        </div>
      )}
    </div>
  );
};

// Muted, Minimal dbt-style SaaS spacing and borders tokens
const styles: { [key: string]: React.CSSProperties } = {
  container: {
    backgroundColor: 'transparent',
    width: '100%',
    boxSizing: 'border-box',
  },
  header: {
    borderBottom: '1px solid #E2E8F0', // subtle header border
    paddingBottom: '16px',
    marginBottom: '32px',
    boxSizing: 'border-box',
  },
  title: {
    margin: '0 0 6px 0',
    color: '#111827', // var(--text-primary)
    fontSize: '22px',
    fontWeight: 600,
    letterSpacing: '-0.3px',
  },
  subtitle: {
    margin: 0,
    color: '#64748B', // var(--text-secondary)
    fontSize: '13.5px',
    lineHeight: 1.5,
  },
  form: {
    display: 'flex',
    flexDirection: 'column',
    gap: '32px',
    width: '100%',
    boxSizing: 'border-box',
  },
  section: {
    display: 'flex',
    flexDirection: 'column',
    gap: '18px',
    width: '100%',
    boxSizing: 'border-box',
  },
  sectionHeader: {
    display: 'flex',
    alignItems: 'center',
    boxSizing: 'border-box',
  },
  sectionTitle: {
    margin: 0,
    fontSize: '14px',
    fontWeight: 600,
    color: '#111827', // dark, clean semibold title
    letterSpacing: '0.1px',
    textTransform: 'uppercase',
  },
  grid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
    gap: '20px',
    width: '100%',
    boxSizing: 'border-box',
  },
  field: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
    width: '100%',
    boxSizing: 'border-box',
    minWidth: 0,
  },
  fieldFull: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
    gridColumn: '1 / -1', // span full row grid
    width: '100%',
    boxSizing: 'border-box',
    minWidth: 0,
  },
  label: {
    fontSize: '11.5px',
    fontWeight: 500,
    color: '#64748B', // muted secondary label text
    letterSpacing: '0.2px',
  },
  input: {
    width: '100%',
    height: '38px', // standard SaaS input height
    padding: '0 12px',
    fontSize: '13px',
    borderRadius: '8px', // consistent 8px corners
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#111827',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    minWidth: 0,
    transition: 'all 150ms ease',
  },
  select: {
    width: '100%',
    height: '38px', // standard SaaS select height
    padding: '0 12px',
    fontSize: '13px',
    borderRadius: '8px', // consistent 8px corners
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#111827',
    outline: 'none',
    boxSizing: 'border-box',
    fontFamily: 'inherit',
    minWidth: 0,
    transition: 'all 150ms ease',
  },
  submitBtn: {
    backgroundColor: '#2563EB', // standard SaaS primary blue
    color: '#FFFFFF',
    border: 'none',
    height: '40px',
    padding: '0 24px',
    borderRadius: '8px', // consistent 8px corners
    fontSize: '13.5px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 150ms ease',
    alignSelf: 'flex-start',
    boxSizing: 'border-box',
  },
  submitBtnDisabled: {
    backgroundColor: '#E2E8F0',
    color: '#94A3B8',
    border: 'none',
    height: '40px',
    padding: '0 24px',
    borderRadius: '8px',
    fontSize: '13.5px',
    fontWeight: 600,
    cursor: 'not-allowed',
    alignSelf: 'flex-start',
    boxSizing: 'border-box',
  },
  successBox: {
    marginTop: '24px',
    backgroundColor: '#DCFCE7',
    border: '1px solid #DCFCE7',
    borderRadius: '8px',
    padding: '20px',
    boxSizing: 'border-box',
  },
  errorBox: {
    marginTop: '24px',
    backgroundColor: '#FEF2F2',
    border: '1px solid #FEE2E2',
    borderRadius: '8px',
    padding: '20px',
    boxSizing: 'border-box',
  },
  boxTitle: {
    margin: '0 0 6px 0',
    fontSize: '13px',
    fontWeight: 700,
    color: '#111827',
    textTransform: 'uppercase',
  },
  boxText: {
    margin: '0 0 12px 0',
    fontSize: '13px',
    color: '#475569',
  },
};

export default ConnectionPanel;
