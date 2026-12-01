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


def _v2_component_manager(conn: Connection) -> None:
    tables = [
        models.ImportHistory.__table__,
        models.SymbolLibrary.__table__,
        models.FootprintLibrary.__table__,
        models.Model3D.__table__,
        models.Datasheet.__table__,
        models.Supplier.__table__,
        models.Component.__table__,
        models.ComponentTag.__table__,
        models.ComponentSupplier.__table__,
    ]
    models.Base.metadata.create_all(conn, tables=tables)


def _v3_circuit_blocks(conn: Connection) -> None:
    tables = [
        models.CircuitBlock.__table__,
        models.BlockDependency.__table__,
    ]
    models.Base.metadata.create_all(conn, tables=tables)


def _v4_calculations(conn: Connection) -> None:
    models.Base.metadata.create_all(conn, tables=[models.CalculationRecord.__table__])


MIGRATIONS = [
    (1, _v1_foundation),
    (2, _v2_component_manager),
    (3, _v3_circuit_blocks),
    (4, _v4_calculations),
]
