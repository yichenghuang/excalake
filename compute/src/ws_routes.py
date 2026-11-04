import os
import asyncio
import json
from typing import Any, Optional, Set
import boto3
from botocore.client import Config as BotoConfig
import duckdb
import pyarrow as pa
from pydantic import ValidationError
from starlette.endpoints import WebSocketEndpoint
from starlette.websockets import WebSocket

from config import S3Config, logger
from state import db_instance, active_queries, session_lock, execute_duckdb_query
from storage import default_storage

# Threshold for WebSocket monstrous scale query streaming (spill over to disk parquet)
MONSTROUS_LIMIT = 100000

class QueryWebSocketEndpoint(WebSocketEndpoint):
    encoding = "text"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.session_id: Optional[str] = None
        self.active_query_ids: Set[str] = set()

    async def on_connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        logger.info("New WebSocket connection established.")

    async def on_receive(self, websocket: WebSocket, data: Any) -> None:
        try:
            msg = json.loads(data)
        except Exception as e:
            await websocket.send_json({"type": "error", "message": f"Malformed JSON: {str(e)}"})
            return

        msg_type = msg.get("type")
        if msg_type == "init":
            self.session_id = msg.get("session_id")
            if not self.session_id:
                await websocket.send_json({"type": "error", "message": "Missing session_id in init"})
                await websocket.close()
                return
            logger.info(f"WebSocket session initialized: {self.session_id}")
            await websocket.send_json({"type": "status", "status": "session_ready", "session_id": self.session_id})

        elif msg_type == "query":
            if not self.session_id:
                await websocket.send_json({"type": "error", "message": "WebSocket session not initialized"})
                return

            query_id = msg.get("query_id")
            sql = msg.get("sql")
            s3_config_data = msg.get("s3_config")

            if not query_id or not sql:
                await websocket.send_json({"type": "error", "message": "Missing query_id or sql"})
                return

            # Apply SQL AST rewriting logic for time travel queries
            from http_routes import rewrite_time_travel_query
            sql = rewrite_time_travel_query(sql)

            logger.info(f"Received query request - Session: {self.session_id}, Query ID: {query_id}")

            try:
                cursor = db_instance.cursor()
            except Exception as e:
                await websocket.send_json({
                    "type": "error", 
                    "query_id": query_id, 
                    "message": f"Failed to initialize DuckDB cursor: {str(e)}"
                })
                return

            if s3_config_data:
                try:
                    s3_cfg = S3Config(**s3_config_data)
                    cursor.execute(f"SET s3_access_key_id='{s3_cfg.access_key_id}';")
                    cursor.execute(f"SET s3_secret_access_key='{s3_cfg.secret_access_key}';")
                    cursor.execute(f"SET s3_endpoint='{s3_cfg.endpoint_url.replace('http://', '').replace('https://', '')}';")
                    use_ssl = "true" if s3_cfg.endpoint_url.startswith("https") else "false"
                    cursor.execute(f"SET s3_use_ssl={use_ssl};")
                    cursor.execute(f"SET s3_region='{s3_cfg.region}';")
                except ValidationError as ve:
                    await websocket.send_json({
                        "type": "error",
                        "query_id": query_id,
                        "message": f"Invalid S3 Configuration: {str(ve)}"
                    })
                    return
                except Exception as e:
                    await websocket.send_json({
                        "type": "error",
                        "query_id": query_id,
                        "message": f"Failed to configure S3 extension in DuckDB: {str(e)}"
                    })
                    return

            self.active_query_ids.add(query_id)
            with session_lock:
                active_queries[query_id] = cursor

            await websocket.send_json({"type": "status", "query_id": query_id, "status": "running"})

            try:
                # 1. Profile execution plan using relation row count
                # Run plan estimation synchronously in thread to avoid blocking event loop
                def _profile():
                    rel = cursor.sql(sql)
                    return rel.shape[0]

                row_count = await asyncio.to_thread(_profile)
                logger.info(f"WebSocket query {query_id} row count profile: {row_count}")

                if row_count > MONSTROUS_LIMIT:
                    # 2. Monstrous scale: Abort inline loop, COPY to disk Parquet, send Spillover frame
                    logger.info(f"WebSocket query {query_id} exceeds {MONSTROUS_LIMIT} rows. Aborting socket stream and spilling to disk.")
                    
                    dir_path = query_id
                    default_storage.ensure_directory(dir_path)

                    # Run the copy to disk Parquet in thread pool via storage abstraction
                    def _run_copy():
                        default_storage.copy_query_to_parquet(cursor, sql, f"{dir_path}/chunk.parquet", codec="ZSTD")
                    await asyncio.to_thread(_run_copy)

                    chunks = [f"{dir_path}/{f}" for f in os.listdir(dir_path)]
                    spillover_url = chunks[0] if chunks else ""

                    await websocket.send_json({
                        "type": "spillover",
                        "query_id": query_id,
                        "url": spillover_url
                    })

                    # Send End-Of-Stream (EOS)
                    await websocket.send_json({
                        "type": "eos",
                        "query_id": query_id,
                        "status": "success"
                    })
                else:
                    # 3. Standard scale: Obtain RecordBatchReader with batch_size=10000
                    def _get_reader():
                        return cursor.execute(sql).to_arrow_reader(batch_size=10000)
                    
                    reader = await asyncio.to_thread(_get_reader)

                    # Initialize schema text frame
                    await websocket.send_json({
                        "type": "schema",
                        "query_id": query_id,
                        "schema": str(reader.schema)
                    })

                    # Loop through RecordBatchReader
                    # We run the fetch iteration in thread pool to keep event loop fully responsive
                    def _fetch_batches():
                        return list(reader)

                    batches = await asyncio.to_thread(_fetch_batches)

                    # Stream each batch down as a Binary Frame
                    for batch in batches:
                        sink = pa.BufferOutputStream()
                        with pa.ipc.new_stream(sink, reader.schema) as writer:
                            writer.write_batch(batch)
                        buf = sink.getvalue()
                        arrow_bytes = buf.to_pybytes()

                        # Binary frame structure: [36-byte Query ID] + [Arrow IPC Bytes]
                        padded_query_id = query_id.ljust(36)[:36].encode("utf-8")
                        binary_payload = padded_query_id + arrow_bytes

                        await websocket.send_bytes(binary_payload)

                    # Send End-Of-Stream (EOS) Text Frame
                    await websocket.send_json({
                        "type": "eos",
                        "query_id": query_id,
                        "status": "success"
                    })

            except duckdb.InterruptException:
                logger.info(f"Query {query_id} execution was interrupted.")
                await websocket.send_json({
                    "type": "eos",
                    "query_id": query_id,
                    "status": "cancelled"
                })

            except Exception as e:
                logger.error(f"Error executing query {query_id}: {e}")
                await websocket.send_json({
                    "type": "error", 
                    "query_id": query_id, 
                    "message": f"Query execution failed: {str(e)}"
                })

            finally:
                self.active_query_ids.discard(query_id)
                with session_lock:
                    active_queries.pop(query_id, None)

        elif msg_type == "generate_presigned_url":
            query_id = msg.get("query_id")
            s3_path = msg.get("s3_path")
            s3_config_data = msg.get("s3_config")

            if not query_id or not s3_path or not s3_config_data:
                await websocket.send_json({"type": "error", "message": "Missing parameters for presigned URL"})
                return

            try:
                s3_cfg = S3Config(**s3_config_data)
                if s3_path.startswith("s3://"):
                    path_parts = s3_path[5:].split("/", 1)
                    bucket_name = path_parts[0]
                    object_key = path_parts[1] if len(path_parts) > 1 else ""
                else:
                    bucket_name = s3_cfg.bucket
                    object_key = s3_path

                s3_client = boto3.client(
                    "s3",
                    endpoint_url=s3_cfg.endpoint_url,
                    aws_access_key_id=s3_cfg.access_key_id,
                    aws_secret_access_key=s3_cfg.secret_access_key,
                    region_name=s3_cfg.region,
                    config=BotoConfig(signature_version="s3v4")
                )

                presigned_url = s3_client.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": bucket_name, "Key": object_key},
                    ExpiresIn=3600
                )

                await websocket.send_json({
                    "type": "presigned_url",
                    "query_id": query_id,
                    "url": presigned_url
                })
                logger.info(f"Generated presigned URL for query {query_id}: {presigned_url}")
            except Exception as e:
                logger.error(f"Failed to generate presigned URL: {e}")
                await websocket.send_json({
                    "type": "error",
                    "query_id": query_id,
                    "message": f"Presigned URL generation failed: {str(e)}"
                })

    async def on_disconnect(self, websocket: WebSocket, close_code: int) -> None:
        if self.active_query_ids:
            logger.info(f"WebSocket disconnected. Cleaning up {len(self.active_query_ids)} active queries...")
            with session_lock:
                for qid in list(self.active_query_ids):
                    if qid in active_queries:
                        try:
                            active_queries[qid].interrupt()
                        except Exception as e:
                            logger.error(f"Error auto-interrupting query {qid}: {e}")
                        active_queries.pop(qid, None)
            self.active_query_ids.clear()
