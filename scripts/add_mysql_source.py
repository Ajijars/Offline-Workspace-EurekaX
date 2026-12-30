import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.database import async_session, init_db
from app.services.catalog_service import catalog_service

async def run():
    mysql_url = os.getenv("EUREKAX_MYSQL_URL", "").strip()
    if not mysql_url:
        raise RuntimeError(
            "EUREKAX_MYSQL_URL environment variable is required (e.g. mysql+aiomysql://<user>@localhost:3306/your_database)."
        )
    await init_db()
    async with async_session() as db:
        source = await catalog_service.create_source(
            db,
            name="My Local MySQL Database",
            source_type="sql",
            connection_config={
                "connection_string": mysql_url
            },
            description="Configured local or LAN MySQL data source.",
            created_by="system",
        )
        print(f"Created data source: {source['name']}")

if __name__ == "__main__":
    asyncio.run(run())
