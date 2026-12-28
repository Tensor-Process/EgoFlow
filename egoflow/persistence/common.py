"""Shared SQL row conversion and UTC timestamps for persistence modules."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def rows(connection: Connection, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute(text(sql), params).mappings()]


def acquire_writer(connection: Connection) -> None:
    """Reserve SQLite's writer before reading state used by a multi-statement update."""
    connection.exec_driver_sql(
        "UPDATE datasets SET updated_at=updated_at WHERE id=(SELECT id FROM datasets LIMIT 1)"
    )
