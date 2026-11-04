import os
import time
import datetime
import logging
import asyncio
import duckdb
from typing import Dict, Any, Optional

from state import ALL_TASKS, ACTIVE_CONNECTIONS, tasks_lock

logger = logging.getLogger("compute.cleanup")

async def start_ttl_cleanup_worker(default_ttl_minutes=30, check_interval_seconds=60):
    """
    Symmetrically runs a background task loop that monitors ALL_TASKS
    and auto-purges any expired result materialization tables and connections.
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
                    expired_tasks.append(task_id)
            elif status in ["PENDING", "RUNNING"]:
                # If uncompleted stalled task has exceeded 2x TTL, clean it up
                diff = now - created_at
                if diff.total_seconds() > (ttl_minutes * 2 * 60):
                    expired_tasks.append(task_id)
                    
    for task_id in expired_tasks:
        sanitized_id = task_id.replace("-", "_")
        temp_table_name = f"res_{sanitized_id}"
        
        logger.info(f"[TTL Cleanup] Task <{task_id}> expired. Dropping result table {temp_table_name}...")
        
        with tasks_lock:
            active_con = ACTIVE_CONNECTIONS.pop(task_id, None)
            ALL_TASKS.pop(task_id, None)
            
        if active_con:
            try:
                active_con.execute(f'DROP TABLE IF EXISTS {temp_table_name};')
            except Exception as e:
                logger.error(f"[TTL Cleanup] Failed to drop temporary table {temp_table_name}: {e}")
            finally:
                try:
                    active_con.close()
                except Exception:
                    pass
