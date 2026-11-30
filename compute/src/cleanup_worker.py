import os
import time
import datetime
import logging
import asyncio
import duckdb
from typing import Dict, Any, Optional

from state import ALL_TASKS, ACTIVE_CONNECTIONS, QUERIES_DIR, tasks_lock

logger = logging.getLogger("compute.cleanup")

def cleanup_old_cache_files(queries_dir: str = QUERIES_DIR, max_age_hours: int = 24):
    """
    Lightweight background cleanup removing query cache files in QUERIES_DIR
    with mtime older than max_age_hours (default 24h).
    """
    if not os.path.exists(queries_dir):
        return
    now = time.time()
    cutoff = now - (max_age_hours * 3600)
    try:
        for entry in os.scandir(queries_dir):
            if entry.is_file() and entry.name.endswith(".parquet"):
                try:
                    if entry.stat().st_mtime < cutoff:
                        os.remove(entry.path)
                        logger.info(f"[Cache Cleanup] Removed stale query cache file older than {max_age_hours}h: {entry.path}")
                except Exception as file_err:
                    logger.debug(f"[Cache Cleanup] Error checking/removing file {entry.path}: {file_err}")
    except Exception as e:
        logger.warning(f"[Cache Cleanup] Error scanning queries directory {queries_dir}: {e}")

async def start_ttl_cleanup_worker(default_ttl_minutes=30, check_interval_seconds=60):
    """
    Symmetrically runs a background task loop that monitors ALL_TASKS
    and auto-purges any expired result materialization cache files and connections.
    """
    logger.info(f"[TTL Cleanup] Starting Background TTL Cleanup Worker (TTL: {default_ttl_minutes} mins, Check Interval: {check_interval_seconds}s)")
    while True:
        try:
            await asyncio.sleep(check_interval_seconds)
            run_ttl_cleanup_cycle(default_ttl_minutes)
        except asyncio.CancelledError:
            logger.info("[TTL Cleanup] Background TTL Cleanup Worker stopped.")
            break
        except Exception as e:
            logger.error(f"[TTL Cleanup] Exception in background cleanup worker loop: {e}")

def run_ttl_cleanup_cycle(ttl_minutes: int):
    """
    Symmetrically executes a single cycle of the TTL cleanup worker logic thread-safely.
    """
    now = datetime.datetime.now()
    expired_tasks = []
    
    with tasks_lock:
        for task_id, task in list(ALL_TASKS.items()):
            # Symmetrically calculate time differences safely
            last_accessed = task.get("last_accessed_at", task.get("created_at", now))
            created_at = task.get("created_at", now)
            
            # If not datetime, parse it
            if isinstance(last_accessed, str):
                try:
                    last_accessed = datetime.datetime.fromisoformat(last_accessed)
                except Exception:
                    last_accessed = now
            if isinstance(created_at, str):
                try:
                    created_at = datetime.datetime.fromisoformat(created_at)
                except Exception:
                    created_at = now
                    
            status = task.get("status")
            
            # Check if task is completed and has exceeded TTL
            if status in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                diff = now - last_accessed
                if diff.total_seconds() > (ttl_minutes * 60):
                    expired_tasks.append((task_id, task))
            elif status in ["PENDING", "RUNNING"]:
                # If uncompleted stalled task has exceeded 2x TTL, clean it up
                diff = now - created_at
                if diff.total_seconds() > (ttl_minutes * 2 * 60):
                    expired_tasks.append((task_id, task))
                    
    for task_id, task in expired_tasks:
        logger.info(f"[TTL Cleanup] Task <{task_id}> expired. Cleaning up task resources...")
        
        with tasks_lock:
            active_con = ACTIVE_CONNECTIONS.pop(task_id, None)
            ALL_TASKS.pop(task_id, None)
            
        if active_con:
            try:
                active_con.close()
            except Exception:
                pass

        target_file = task.get("target_file")
        is_bypassed = task.get("is_bypassed", False)
        if target_file and not is_bypassed:
            norm_target = os.path.abspath(target_file)
            norm_queries = os.path.abspath(QUERIES_DIR)
            if norm_target.startswith(norm_queries) and os.path.exists(norm_target):
                try:
                    os.remove(norm_target)
                    logger.info(f"[TTL Cleanup] Removed query cache file: {norm_target}")
                except Exception as rm_err:
                    logger.warning(f"[TTL Cleanup] Error removing cache file {norm_target}: {rm_err}")

    # Run 24h cache directory cleanup
    cleanup_old_cache_files(QUERIES_DIR, max_age_hours=24)
