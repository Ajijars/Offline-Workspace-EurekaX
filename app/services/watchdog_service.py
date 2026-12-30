"""
Watchdog Service — Auto-ingests files from data directories.
"""

import asyncio
import json
import logging
import os
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from app.services.catalog_service import catalog_service
from app.services.mongodb_service import mongodb_service
from app.db.database import async_session

logger = logging.getLogger(__name__)

MYSQL_URL = os.getenv("EUREKAX_WATCHDOG_MYSQL_URL", "").strip()
DATA_DIR = Path("data")


class AutoIngestHandler(FileSystemEventHandler):
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.processing = set()

    def on_created(self, event):
        if event.is_directory:
            return
        self._handle_file(event.src_path)

    def on_modified(self, event):
        if event.is_directory:
            return
        self._handle_file(event.src_path)

    def _handle_file(self, src_path: str):
        path = Path(src_path)
        if path.name.startswith(".") or path.name.startswith("~"):
            return
        
        # Debounce to avoid multiple triggers
        if path in self.processing:
            return
        self.processing.add(path)
        
        # Dispatch to asyncio loop
        asyncio.run_coroutine_threadsafe(self._process_file_async(path), self.loop)

    async def _process_file_async(self, path: Path):
        try:
            # Wait briefly to ensure file is fully written
            await asyncio.sleep(1.0)
            logger.info(f"[Watchdog] Processing new file: {path.name}")
            
            ext = path.suffix.lower()
            table_name = path.stem.replace(" ", "_").replace("-", "_").lower()
            
            if ext in [".csv", ".xlsx"]:
                # Parse with pandas
                if ext == ".csv":
                    df = pd.read_csv(path)
                else:
                    df = pd.read_excel(path)
                
                # Push to MySQL when configured
                if not MYSQL_URL:
                    logger.info("[Watchdog] EUREKAX_WATCHDOG_MYSQL_URL not configured; skipping MySQL ingest")
                    return
                engine = create_engine(MYSQL_URL)
                df.to_sql(table_name, engine, if_exists="replace", index=False)
                engine.dispose()
                
                # Register in catalog
                await self._register_catalog(table_name, "MySQL (Auto-Ingested)", "sql")
                logger.info(f"[Watchdog] Ingested {path.name} into MySQL table '{table_name}'")

            elif ext == ".json":
                # Parse JSON
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                if isinstance(data, dict):
                    data = [data]
                
                # Push to MongoDB (sync PyMongo client wrapped in thread)
                if mongodb_service._client is not None:
                    db_name = os.getenv("MONGODB_DEFAULT_DB", "").strip() or "eurekax"
                    collection = mongodb_service._client[db_name][table_name]

                    def _replace_mongo_docs():
                        collection.delete_many({})
                        if data:
                            collection.insert_many(data)

                    await asyncio.to_thread(_replace_mongo_docs)
                    await self._register_catalog(table_name, "MongoDB (Auto-Ingested)", "mongodb")
                    logger.info(f"[Watchdog] Ingested {path.name} into MongoDB collection '{table_name}'")
                else:
                    logger.warning("[Watchdog] MongoDB not connected; skipping JSON auto-ingest")
                    
        except Exception as e:
            logger.error(f"[Watchdog] Failed to process {path.name}: {e}")
        finally:
            self.processing.discard(path)

    async def _register_catalog(self, table_name: str, desc: str, source: str):
        # Find data source ID using catalog_service's actual API
        async with async_session() as db:
            sources = await catalog_service.list_sources(db)
            source_id = next((s["id"] for s in sources if s.get("source_type") == source), None)

            if source_id:
                await catalog_service.add_entry(
                    db,
                    data_source_id=source_id,
                    table_name=table_name,
                    description=f"{desc}. Auto-inferred schema.",
                    tags="auto-ingested",
                )


class WatchdogService:
    def __init__(self):
        self.observer = Observer()
        self.is_running = False

    def start(self):
        if self.is_running:
            return
        
        loop = asyncio.get_running_loop()
        handler = AutoIngestHandler(loop)
        
        for subdir in ["csv", "json", "excel"]:
            path = DATA_DIR / subdir
            path.mkdir(parents=True, exist_ok=True)
            self.observer.schedule(handler, str(path), recursive=False)
            
        self.observer.start()
        self.is_running = True
        logger.info("[Watchdog] Started monitoring data directories")

    def stop(self):
        if self.is_running:
            self.observer.stop()
            self.observer.join()
            self.is_running = False
            logger.info("[Watchdog] Stopped")

watchdog_service = WatchdogService()
