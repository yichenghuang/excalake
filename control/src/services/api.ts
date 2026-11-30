import { DatabaseCredentials } from '../context/DatabaseSessionContext';

export interface JobBuilderForm {
  name: string;
  schedule: string;
  sourceType: string;
  tableName: string;
  transformQuery: string;
  targetType: string;      // "parquet", "duckdb", "csv"
  targetNamespace: string; // e.g. "local" or "s3" (acts as physical storage id)
  targetCatalog: string;   // target catalog name (e.g. "excaflake" or "excalake")
  targetDatabase: string;  // target database/schema name
  targetTableName: string; // e.g. "product" (without extension)
  writeMode: 'overwrite' | 'append';
}

export function generateUUID(): string {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function(c) {
    const r = Math.random() * 16 | 0, v = c === 'x' ? r : (r & 0x3 | 0x8);
    return v.toString(16);
  });
}

export async function openDatabaseSession(
  creds: DatabaseCredentials,
  type: string,
  namespace: string
): Promise<{ session_token: string }> {
  const response = await fetch('/api/v1/namespaces/open', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      type,
      host: creds.host,
      port: Number(creds.port),
      user: creds.user,
      username: creds.user,
      password: creds.password,
      database: creds.database,
      namespace: namespace,
    }),
  });

  if (!response.ok) {
    const errText = await response.text();
    let cleanMsg = 'Failed to open database connection session';
    try {
      const parsed = JSON.parse(errText);
      cleanMsg = parsed.message || cleanMsg;
    } catch {
      if (errText) {
        cleanMsg = errText;
      }
    }
    throw new Error(cleanMsg);
  }

  return response.json();
}

export async function closeDatabaseSession(token: string): Promise<void> {
  const response = await fetch('/api/v1/namespaces/close', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_token: token,
    }),
  });

  if (!response.ok) {
    throw new Error('Failed to close database session');
  }
}

export async function fetchStorageNamespaces(): Promise<string[]> {
  // Lists registered catalog instances
  const response = await fetch(`/app/v1/catalogs`);
  if (!response.ok) throw new Error('Failed to query registered catalogs');
  return await response.json();
}
export function fetchStorageNamespacesWithCache(forceRefresh: boolean = false) {
  return fetchWithCache('excalake_ns_cache', fetchStorageNamespaces, forceRefresh);
}

export async function fetchAppStorages(catalog?: string): Promise<string[]> {
  // Lists physical storage targets, optionally filtered by catalog
  const url = catalog ? `/api/v1/storages?catalog=${encodeURIComponent(catalog)}` : `/api/v1/storages`;
  const response = await fetch(url);
  if (!response.ok) {
    const fallbackRes = await fetch(catalog ? `/app/v1/storages?catalog=${encodeURIComponent(catalog)}` : `/app/v1/storages`);
    if (!fallbackRes.ok) {
      throw new Error('Failed to query physical storage targets');
    }
    const data = await fallbackRes.json();
    return Array.isArray(data) ? data : Object.keys(data) || [];
  }
  const data = await response.json();
  return Array.isArray(data) ? data : Object.keys(data) || [];
}

export interface StageFile {
  name: string;
  path: string;
  size: number;
  last_modified: number;
}

export interface StageExploreResponse {
  status: string;
  location: string;
  path: string;
  files: StageFile[];
  message?: string;
}

export interface InferredColumn {
  name: string;
  inferred_type: string;
}

export interface StageInspectPayload {
  location: string;
  stage_path: string;
  pattern?: string;
  selected_files?: string[];
}

export interface StageInspectResponse {
  status: string;
  matched_files_count: number;
  columns: InferredColumn[];
  preview_rows: Record<string, any>[];
  message?: string;
}

export interface IngestPayload {
  mode: 'create' | 'append';
  catalog: string;
  schema: string;
  table: string;
  location: string;
  stage_path: string;
  pattern?: string;
  selected_files?: string[];
  column_mapping?: Record<string, string>;
}

export async function exploreStageDirectory(
  location: string,
  path: string = "/stage/",
  limit: number = 2000
): Promise<StageExploreResponse> {
  const token = window.__sessionToken || '';
  const response = await fetch(
    `/api/v1/stage/explore?location=${encodeURIComponent(location)}&path=${encodeURIComponent(path)}&limit=${limit}`,
    {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        'X-Session-Token': token,
      },
    }
  );

  if (!response.ok) {
    const errorText = await response.text();
    let errorMsg = 'Failed to explore staging directory';
    try {
      const errorJson = JSON.parse(errorText);
      errorMsg = errorJson.message || errorMsg;
    } catch {
      if (errorText) errorMsg = errorText;
    }
    throw new Error(errorMsg);
  }

  return response.json();
}

export async function inspectStageDirectory(
  payload: StageInspectPayload
): Promise<StageInspectResponse> {
  const token = window.__sessionToken || '';
  const response = await fetch(`/api/v1/stage/inspect`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Session-Token': token,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errorText = await response.text();
    let errorMsg = 'Failed to inspect staging directory';
    try {
      const errorJson = JSON.parse(errorText);
      errorMsg = errorJson.message || errorMsg;
    } catch {
      if (errorText) errorMsg = errorText;
    }
    throw new Error(errorMsg);
  }

  return response.json();
}

export async function executeIngestion(
  payload: IngestPayload
): Promise<{ status: string; message: string; inserted_row_count?: number; execution_time_seconds?: number; mode_used?: string }> {
  const token = window.__sessionToken || '';
  const response = await fetch(`/api/v1/ingest/execute`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Session-Token': token,
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errorText = await response.text();
    let errorMsg = 'Failed to execute data ingestion pipeline';
    try {
      const errorJson = JSON.parse(errorText);
      errorMsg = errorJson.message || errorMsg;
    } catch {
      if (errorText) errorMsg = errorText;
    }
    throw new Error(errorMsg);
  }

  return response.json();
}

const CACHE_TTL_MS = 2 * 60 * 60 * 1000; // 2 hours

async function fetchWithCache<T>(
  cacheKey: string,
  fetchFunction: () => Promise<T>,
  forceRefresh: boolean = false
): Promise<T> {
  if (typeof window === 'undefined') {
    return fetchFunction();
  }

  if (!forceRefresh) {
    try {
      const cachedItem = sessionStorage.getItem(cacheKey);
      if (cachedItem) {
        const { timestamp, data } = JSON.parse(cachedItem);
        if (Date.now() - timestamp < CACHE_TTL_MS) {
          console.log(`Returning cached data for key: ${cacheKey}`);
          return data as T;
        }
      }
    } catch (error) {
      console.error("Failed to read from sessionStorage:", error);
    }
  }

  console.log(`Fetching fresh data for key: ${cacheKey}`);
  const freshData = await fetchFunction();

  try {
    const itemToCache = {
      timestamp: Date.now(),
      data: freshData,
    };
    sessionStorage.setItem(cacheKey, JSON.stringify(itemToCache));
  } catch (error) {
    console.error("Failed to write to sessionStorage:", error);
  }

  return freshData;
}

export async function fetchDatabases(catalog: string): Promise<string[]> {
  // Lists databases in the catalog
  const response = await fetch(`/api/v1/catalog/${catalog}/databases`);
  if (!response.ok) {
    throw new Error(`Failed to query databases for catalog ${catalog} (status: ${response.status})`);
  }
  return await response.json();
}
export function fetchDatabasesWithCache(catalog: string, forceRefresh: boolean = false) {
  const cacheKey = `excalake_db_cache_${catalog}`;
  return fetchWithCache(cacheKey, () => fetchDatabases(catalog), forceRefresh || true); // Symmetrically enforce real-time database discovery
}


export async function fetchSchemas(catalog: string, database: string): Promise<string[]> {
  // Lists schemas in the database
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas`);
  if (!response.ok) {
    throw new Error(`Failed to query schemas for database ${database} (status: ${response.status})`);
  }
  return await response.json();
}
export function fetchSchemasWithCache(catalog: string, database: string, forceRefresh: boolean = false) {
  const cacheKey = `excalake_schema_list_cache_${catalog}_${database}`;
  return fetchWithCache(cacheKey, () => fetchSchemas(catalog, database), forceRefresh || true); // Symmetrically enforce real-time schema discovery
}


export async function fetchTables(catalog: string, database: string, schema: string): Promise<{name: string, type: string}[]> {
  // Lists tables inside a schema
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas/${schema}/tables?nocache=true`);
  if (!response.ok) throw new Error(`Failed to query tables for schema ${schema}`);
  const list: string[] = await response.json();
  // Map strings cleanly back to table view objects for the React tree
  return list.map((name) => ({ name, type: 'view' }));
}
export function fetchTablesWithCache(catalog: string, database: string, schema: string, forceRefresh: boolean = false) {
  const cacheKey = `excalake_tbl_cache_${catalog}_${database}_${schema}`;
  return fetchWithCache(cacheKey, () => fetchTables(catalog, database, schema), forceRefresh || true); // Symmetrically enforce real-time table discovery
}


export async function fetchSchema(catalog: string, database: string, schema: string, table: string): Promise<any> {
  // Return table schema and column details
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas/${schema}/tables/${table}?nocache=true`);
  if (!response.ok) throw new Error(`Failed to query table details for ${table}`);
  return await response.json();
}
export function fetchSchemaWithCache(catalog: string, database: string, schema: string, table: string, forceRefresh: boolean = false) {
  const cacheKey = `excalake_schema_cache_${catalog}_${database}_${schema}_${table}`;
  return fetchWithCache(cacheKey, () => fetchSchema(catalog, database, schema, table), forceRefresh || true); // Symmetrically enforce real-time table schema metadata previews
}

export interface Snapshot {
  snapshot_id: string;
  timestamp_ms: number;
  operation: string;
  summary: Record<string, string>;
  append_metadata?: {
    type: 'table' | 'csv';
    mode?: 'incremental' | 'full';
    column?: string;
    last_value?: string | number;
    filter?: string;
    last_file?: string;
  };
}

export async function fetchSnapshots(catalog: string, database: string, schema: string, table: string): Promise<Snapshot[]> {
  // Fetches snapshot history using the selected catalog with real-time cache bypassing
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas/${schema}/tables/${table}/snapshots?nocache=true`);
  if (!response.ok) {
    throw new Error('Failed to query snapshot history');
  }
  return await response.json();
}

export async function expireSnapshots(catalog: string, database: string, schema: string, table: string, olderThanTimestampMs: number): Promise<{status: string, message: string}> {
  const payload = { older_than_timestamp_ms: olderThanTimestampMs };
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas/${schema}/tables/${table}/snapshots/expire`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new Error('Failed to expire table snapshots');
  }
  return await response.json();
}

export async function dropTable(catalog: string, database: string, schema: string, table: string): Promise<any> {
  const response = await fetch(`/api/v1/catalog/${catalog}/databases/${database}/schemas/${schema}/tables/${table}`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    throw new Error('Failed to drop table');
  }
  if (typeof window !== 'undefined') {
    try {
      const tblCacheKey = `excalake_tbl_cache_${catalog}_${database}_${schema}`;
      const schemaCacheKey = `excalake_schema_cache_${catalog}_${database}_${schema}_${table}`;
      sessionStorage.removeItem(tblCacheKey);
      sessionStorage.removeItem(schemaCacheKey);
      localStorage.removeItem(tblCacheKey);
      localStorage.removeItem(schemaCacheKey);
    } catch (e) {
      console.error("Failed to clear dropTable cache keys:", e);
    }
  }
  return response.json();
}

export async function validateDatabaseConnection(
  _credentials: DatabaseCredentials,
  _type: string
): Promise<any> {
  return { status: "success", message: "Mock validation success" };
}

export async function refreshCatalogCache(): Promise<any> {
  const response = await fetch('/api/v1/catalog/refresh', {
    method: 'POST',
  });
  if (!response.ok) {
    throw new Error('Failed to refresh catalog cache');
  }
  return await response.json();
}
