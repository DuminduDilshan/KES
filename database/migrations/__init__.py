"""Ordered schema migrations.

Each migration is ``(version, fn(connection))`` and runs in its own
transaction. Never edit a released migration; append a new one.
"""

from __future__ import annotations

from sqlalchemy import inspect, text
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


def _v5_bom_and_pricing(conn: Connection) -> None:
    cols = {c["name"] for c in inspect(conn).get_columns("component_suppliers")}
    if "taxes_shipping_included" not in cols:
        conn.execute(
            text("ALTER TABLE component_suppliers ADD COLUMN taxes_shipping_included INTEGER NOT NULL DEFAULT 0")
        )
    models.Base.metadata.create_all(conn, tables=[models.BOMRecord.__table__])


def _v6_datasheet_assistant(conn: Connection) -> None:
    dcols = {c["name"] for c in inspect(conn).get_columns("datasheets")}
    if "page_count" not in dcols:
        conn.execute(text("ALTER TABLE datasheets ADD COLUMN page_count INTEGER NOT NULL DEFAULT 0"))
    if "low_confidence" not in dcols:
        conn.execute(text("ALTER TABLE datasheets ADD COLUMN low_confidence INTEGER NOT NULL DEFAULT 0"))
    models.Base.metadata.create_all(conn, tables=[models.DatasheetPage.__table__])


def _v7_portable_exporter(conn: Connection) -> None:
    models.Base.metadata.create_all(
        conn,
        tables=[
            models.PortableExportRecord.__table__,
            models.DependencyResolutionAudit.__table__,
        ],
    )


def _v8_lcsc_importer(conn: Connection) -> None:
    models.Base.metadata.create_all(conn, tables=[models.LCSCImportRecord.__table__])


def _v9_universal_zip_importer(conn: Connection) -> None:
    models.Base.metadata.create_all(conn, tables=[models.ZipImportRecord.__table__])


MIGRATIONS = [
    (1, _v1_foundation),
    (2, _v2_component_manager),
    (3, _v3_circuit_blocks),
    (4, _v4_calculations),
    (5, _v5_bom_and_pricing),
    (6, _v6_datasheet_assistant),
    (7, _v7_portable_exporter),
    (8, _v8_lcsc_importer),
    (9, _v9_universal_zip_importer),
]
