"""Tiny additive migrations: add columns and indexes that newer versions introduced.

create_all() creates missing tables but never alters existing ones, so
columns added after the first deploy are added here (idempotent).
Move to Alembic before doing anything beyond adding nullable columns.
"""
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

from .db import Base


def _add_missing_columns(sync_conn) -> list[str]:
    insp = inspect(sync_conn)
    added = []
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            if not col.nullable and col.server_default is None:
                raise RuntimeError(f"Can't auto-add NOT NULL column {table.name}.{col.name}; use Alembic")
            col_type = col.type.compile(dialect=sync_conn.dialect)
            sync_conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col_type}'))
            added.append(f"{table.name}.{col.name}")
        have = {i["name"] for i in insp.get_indexes(table.name)}
        for idx in table.indexes:
            if idx.name not in have:
                idx.create(sync_conn)
    return added


async def run_migrations(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        added = await conn.run_sync(_add_missing_columns)
    if added:
        print(f"[migrate] added columns: {', '.join(added)}")
