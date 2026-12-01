"""Ordered schema migrations.

Each migration is ``(version, fn(connection))`` and runs in its own
transaction. Never edit a released migration; append a new one.
"""

from __future__ import annotations

from sqlalchemy.engine import Connection

from database import models


def _v1_foundation(conn: Connection) -> None:
    tables = [
        models.ApplicationSetting.__table__,
        models.Project.__table__,
        models.ValidationReport.__table__,
    ]
    models.Base.metadata.create_all(conn, tables=tables)


MIGRATIONS = [
    (1, _v1_foundation),
]
