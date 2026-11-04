import React, { createContext, useContext, useState, useEffect, ReactNode } from 'react';

export interface DatabaseCredentials {
  host: string;
  port: number;
  database: string;
  user: string;
  password?: string;
}

export interface RemoteDatabaseNamespace {
  name: string;
  type: string; // e.g. postgresql, mysql, sqlite, mock_db
  credentials: DatabaseCredentials;
  sessionToken?: string;
}

interface DatabaseSessionContextType {
  workspaceToken: string | null;
  setWorkspaceToken: (token: string | null) => void;
  isWorkspaceAuthenticated: boolean;
  setWorkspaceAuthenticated: (auth: boolean) => void;

  sessionToken: string | null;
  setSessionToken: (token: string | null) => void;
  isDatabaseAuthenticated: boolean;
  setDatabaseAuthenticated: (auth: boolean) => void;

  credentials: DatabaseCredentials;
  setCredentials: React.Dispatch<React.SetStateAction<DatabaseCredentials>>;
  clearCredentials: () => void;
  remoteNamespaces: RemoteDatabaseNamespace[];
  registerRemoteNamespace: (name: string, type: string, creds: DatabaseCredentials, sessionToken?: string) => void;
  clearRemoteNamespaces: () => void;

  // Global Catalog Selection and Schema Loading State
  selectedNS: string;
  setSelectedNS: (ns: string) => void;
  selectedDB: string;
  setSelectedDB: (db: string) => void;
  selectedSchema: string;
  setSelectedSchema: (schema: string) => void;
  selectedTable: string;
  setSelectedTable: (tbl: string) => void;
  schemaColumns: any[];
  setSchemaColumns: (cols: any[]) => void;
  schemaLoading: boolean;
  setSchemaLoading: (loading: boolean) => void;
  schemaError: string | null;
  setSchemaError: (err: string | null) => void;

  // Real-Time DDL Catalog Refresh Trigger Counter
  refreshCounter: number;
  triggerCatalogRefresh: () => void;
}

const defaultCredentials: DatabaseCredentials = {
  host: '',
  port: 5432,
  database: '',
  user: '',
  password: '',
};

const DatabaseSessionContext = createContext<DatabaseSessionContextType | undefined>(undefined);

export const DatabaseSessionProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [workspaceToken, setWorkspaceTokenState] = useState<string | null>(null);
  const [isWorkspaceAuthenticated, setWorkspaceAuthenticatedState] = useState<boolean>(false);
  
  const [sessionToken, setSessionTokenState] = useState<string | null>(null);
  const [isDatabaseAuthenticated, setDatabaseAuthenticatedState] = useState<boolean>(false);

  const [credentials, setCredentials] = useState<DatabaseCredentials>(defaultCredentials);
  const [remoteNamespaces, setRemoteNamespaces] = useState<RemoteDatabaseNamespace[]>([]);

  // Global Catalog Selections
  const [selectedNS, setSelectedNS] = useState<string>('');
  const [selectedDB, setSelectedDB] = useState<string>('');
  const [selectedSchema, setSelectedSchema] = useState<string>('');
  const [selectedTable, setSelectedTable] = useState<string>('');
  const [schemaColumns, setSchemaColumns] = useState<any[]>([]);
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState<string | null>(null);

  // Dynamic DDL refresh states
  const [refreshCounter, setRefreshCounter] = useState<number>(0);
  const triggerCatalogRefresh = () => {
    if (typeof window !== 'undefined') {
      try {
        const storages = [sessionStorage, localStorage];
        storages.forEach((storage) => {
          const keysToRemove: string[] = [];
          for (let i = 0; i < storage.length; i++) {
            const key = storage.key(i);
            if (key && (
              key.startsWith('excalake_ns_cache') ||
              key.startsWith('excalake_db_cache_') ||
              key.startsWith('excalake_tbl_cache_') ||
              key.startsWith('excalake_schema_cache_')
            )) {
              keysToRemove.push(key);
            }
          }
          keysToRemove.forEach(key => storage.removeItem(key));
        });
      } catch (e) {
        console.error("Failed to clear cached metadata:", e);
      }
    }
    setRefreshCounter((prev) => prev + 1);
  };

  // Clear all transient catalog metadata caches on fresh application startup (page load/reload/refresh)
  useEffect(() => {
    if (typeof window !== 'undefined') {
      try {
        const storages = [sessionStorage, localStorage];
        storages.forEach((storage) => {
          const keysToRemove: string[] = [];
          for (let i = 0; i < storage.length; i++) {
            const key = storage.key(i);
            if (key && (
              key.startsWith('excalake_ns_cache') ||
              key.startsWith('excalake_db_cache_') ||
              key.startsWith('excalake_tbl_cache_') ||
              key.startsWith('excalake_schema_cache_')
            )) {
              keysToRemove.push(key);
            }
          }
          keysToRemove.forEach(key => storage.removeItem(key));
        });
      } catch (e) {
        console.error("Failed to clear startup metadata caches:", e);
      }
    }
  }, []);

  // Consolidated startup validation flow: URL Token takes absolute precedence over localStorage
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const tokenParam = params.get('token');

    if (tokenParam) {
      const validateUrlToken = async () => {
        try {
          const response = await fetch(`/app/v1/auth/verify?token=${tokenParam}`);

          if (response.ok) {
            // Save valid token and authenticate immediately
            localStorage.setItem('workspace_auth_token', tokenParam);
            setWorkspaceTokenState(tokenParam);
            setWorkspaceAuthenticatedState(true);
            
            // Wipe URL params from address bar for a clean, secure view
            window.history.replaceState({}, document.title, window.location.pathname);
          } else {
            localStorage.removeItem('workspace_auth_token');
            setWorkspaceTokenState(null);
            setWorkspaceAuthenticatedState(false);
          }
        } catch (err) {
          localStorage.removeItem('workspace_auth_token');
          setWorkspaceTokenState(null);
          setWorkspaceAuthenticatedState(false);
        }
      };
      validateUrlToken();
      return; // Stop execution to bypass old localStorage validations!
    }

    // Standard localStorage startup validation
    const savedToken = localStorage.getItem('workspace_auth_token');
    if (savedToken) {
      const validateTokenOnStartup = async () => {
        try {
          const response = await fetch('/app/v1/auth/verify');

          if (response.ok) {
            setWorkspaceTokenState(savedToken);
            setWorkspaceAuthenticatedState(true);
          } else {
            // Purge expired token
            localStorage.removeItem('workspace_auth_token');
            setWorkspaceTokenState(null);
            setWorkspaceAuthenticatedState(false);
          }
        } catch (err) {
          localStorage.removeItem('workspace_auth_token');
          setWorkspaceTokenState(null);
          setWorkspaceAuthenticatedState(false);
        }
      };
      validateTokenOnStartup();
    }
  }, []);

  const setWorkspaceToken = (token: string | null) => {
    setWorkspaceTokenState(token);
    if (token) {
      localStorage.setItem('workspace_auth_token', token);
      setWorkspaceAuthenticatedState(true);
    } else {
      localStorage.removeItem('workspace_auth_token');
      setWorkspaceAuthenticatedState(false);
    }
  };

  const setWorkspaceAuthenticated = (auth: boolean) => {
    setWorkspaceAuthenticatedState(auth);
    if (!auth) {
      localStorage.removeItem('workspace_auth_token');
      setWorkspaceTokenState(null);
    }
  };

  const setSessionToken = (token: string | null) => {
    setSessionTokenState(token);
    setDatabaseAuthenticatedState(!!token);
    if (!token) {
      clearCredentials();
    }
  };

  const setDatabaseAuthenticated = (auth: boolean) => {
    setDatabaseAuthenticatedState(auth);
    if (!auth) {
      setSessionTokenState(null);
      clearCredentials();
    }
  };

  const clearCredentials = () => {
    setCredentials(defaultCredentials);
  };

  const registerRemoteNamespace = (name: string, type: string, creds: DatabaseCredentials, token?: string) => {
    const canonicalName = name.toLowerCase().trim();
    setRemoteNamespaces((prev) => {
      // Avoid duplicate names by filtering out old entry if exists
      const filtered = prev.filter((ns) => ns.name !== canonicalName);
      return [
        ...filtered,
        {
          name: canonicalName,
          type: type,
          credentials: { ...creds },
          sessionToken: token,
        },
      ];
    });
  };

  const clearRemoteNamespaces = () => {
    setRemoteNamespaces([]);
  };

  // Symmetrically auto-recover established database sessions from the Python backend on startup or page refresh
  useEffect(() => {
    const recoverSessions = async () => {
      try {
        const listResponse = await fetch('/api/v1/catalogs');
        if (listResponse.ok) {
          const namespacesList: string[] = await listResponse.json();
          for (const rawNs of namespacesList) {
            const ns = rawNs.toLowerCase().trim();
            const detailResponse = await fetch(`/api/v1/catalogs/${ns}`);
            if (detailResponse.ok) {
              const body = await detailResponse.json();
              if (body.status === 'healthy' && body.metadata) {
                const meta = body.metadata;
                registerRemoteNamespace(
                  meta.namespace || ns,
                  meta.type,
                  {
                    host: meta.host || '',
                    port: Number(meta.port) || 5432,
                    database: meta.database || '',
                    user: meta.username || meta.user || '',
                    password: '',
                  },
                  meta.token || `sess_recovered_${ns}`
                );
              }
            }
          }
        }
      } catch (err) {
        console.warn('Failed to auto-recover established backend sessions:', err);
      }
    };
    if (isWorkspaceAuthenticated) {
      recoverSessions();
    }
  }, [isWorkspaceAuthenticated]);

  return (
    <DatabaseSessionContext.Provider
      value={{
        workspaceToken,
        setWorkspaceToken,
        isWorkspaceAuthenticated,
        setWorkspaceAuthenticated,
        sessionToken,
        setSessionToken,
        isDatabaseAuthenticated,
        setDatabaseAuthenticated,
        credentials,
        setCredentials,
        clearCredentials,
        remoteNamespaces,
        registerRemoteNamespace,
        clearRemoteNamespaces,
        // Catalog States
        selectedNS,
        setSelectedNS,
        selectedDB,
        setSelectedDB,
        selectedSchema,
        setSelectedSchema,
        selectedTable,
        setSelectedTable,
        schemaColumns,
        setSchemaColumns,
        schemaLoading,
        setSchemaLoading,
        schemaError,
        setSchemaError,
        // Refresh triggers
        refreshCounter,
        triggerCatalogRefresh,
      }}
    >
      {children}
    </DatabaseSessionContext.Provider>
  );
};

export const useDatabaseSession = () => {
  const context = useContext(DatabaseSessionContext);
  if (!context) {
    throw new Error('useDatabaseSession must be used within a DatabaseSessionProvider');
  }
  return context;
};
