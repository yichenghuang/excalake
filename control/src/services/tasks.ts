import { useState, useEffect, useRef } from 'react';

export interface TaskStatus {
  task_id: string;
  status: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  metrics?: any;
  error?: string;
  data?: any;
  meta?: any[];
  chunks?: { url: string }[];
  output_chunks?: string[];
  columns?: { name: string; type: string }[];
  row_count?: number;
  duration_ms?: number;
}

export async function submitStatement(
  sql: string,
  namespace: string,
  database: string,
  schema: string
): Promise<{ task_id: string; status: string }> {
  const response = await fetch('/api/v1/statements', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      statement: sql,
      namespace,
      database,
      schema,
    }),
  });

  if (!response.ok) {
    throw new Error('Failed to submit statement');
  }

  return response.json();
}

export async function submitJob(payload: any): Promise<{ task_id: string; status: string }> {
  const response = await fetch('/api/v1/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw new Error('Failed to submit job');
  }

  return response.json();
}

export async function getTaskStatus(taskId: string): Promise<TaskStatus> {
  const response = await fetch(`/api/v1/tasks/${taskId}`);
  if (!response.ok) {
    throw new Error('Failed to get task status');
  }
  return response.json();
}

export async function cancelTask(taskId: string): Promise<void> {
  const response = await fetch(`/api/v1/tasks/${taskId}`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    throw new Error('Failed to cancel task');
  }
}

/** @deprecated Temporary table deletion is deprecated. Query results are cached as Parquet files managed by the backend. */
export async function deleteTask(_taskId: string, _options?: { keepalive?: boolean }): Promise<void> {
  // Deprecated: No DELETE API call needed.
}

export async function fetchTaskResults(
  taskId: string,
  startRow: number,
  endRow: number
): Promise<{ task_id: string; startRow: number; endRow: number; totalRows: number; rows: any[][] }> {
  const response = await fetch(`/api/v1/tasks/${taskId}/results?startRow=${startRow}&endRow=${endRow}`);
  if (!response.ok) {
    throw new Error('Failed to fetch task results');
  }
  return response.json();
}

// Custom React Hook for task polling
export function useTaskPolling(taskId: string | null) {
  const [task, setTask] = useState<TaskStatus | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const timerRef = useRef<any>(null);

  useEffect(() => {
    if (!taskId) {
      setTask(null);
      setElapsed(0);
      return;
    }

    setElapsed(0);
    timerRef.current = setInterval(() => {
      setElapsed((prev) => prev + 1);
    }, 1000);

    let active = true;
    const poll = async () => {
      try {
        const result = await getTaskStatus(taskId);
        if (!active) return;
        setTask(result);
        
        if (['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(result.status)) {
          if (timerRef.current) clearInterval(timerRef.current);
        }
      } catch (err) {
        if (!active) return;
        setTask({ task_id: taskId, status: 'FAILED', error: String(err) });
        if (timerRef.current) clearInterval(timerRef.current);
      }
    };

    const interval = setInterval(poll, 1500);
    poll(); // initial fetch

    return () => {
      active = false;
      clearInterval(interval);
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [taskId]);

  return { task, elapsed };
}
