"""SQLAlchemy ORM models for the KES local database."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

VERIFICATION_STATES = (
    "unverified",
    "imported",
    "metadata_checked",
    "symbol_checked",
    "footprint_checked",
    "3d_checked",
    "engineering_verified",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SchemaVersion(Base):
    __tablename__ = "schema_version"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApplicationSetting(Base):
    __tablename__ = "application_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    project_file: Mapped[str] = mapped_column(String(1024), unique=True)
    kicad_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    reports: Mapped[list["ValidationReport"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ValidationReport(Base):
    __tablename__ = "validation_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    report_type: Mapped[str] = mapped_column(String(32))  # erc, drc, export, backup
    status: Mapped[str] = mapped_column(String(32))  # ok, warnings, errors, failed
    summary: Mapped[str | None] = mapped_column(Text)
    report_path: Mapped[str | None] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="reports")


# ------------------------------------------------ Module 3: Component Manager
class ImportHistory(Base):
    __tablename__ = "import_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_path: Mapped[str] = mapped_column(String(1024))
    destination_path: Mapped[str] = mapped_column(String(1024))
    scope: Mapped[str] = mapped_column(String(32))  # global | project
    status: Mapped[str] = mapped_column(String(32))  # ok | rolled_back | failed
    summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SymbolLibrary(Base):
    __tablename__ = "symbol_libraries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nickname: Mapped[str] = mapped_column(String(255), index=True)
    file_path: Mapped[str] = mapped_column(String(1024), unique=True)
    scope: Mapped[str] = mapped_column(String(32), default="global")
    symbol_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FootprintLibrary(Base):
    __tablename__ = "footprint_libraries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nickname: Mapped[str] = mapped_column(String(255), index=True)
    dir_path: Mapped[str] = mapped_column(String(1024), unique=True)
    scope: Mapped[str] = mapped_column(String(32), default="global")
    footprint_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Model3D(Base):
    __tablename__ = "models_3d"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    file_path: Mapped[str] = mapped_column(String(1024), unique=True)
    format: Mapped[str] = mapped_column(String(16))  # step | wrl
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Datasheet(Base):
    __tablename__ = "datasheets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str | None] = mapped_column(String(1024))
    url: Mapped[str | None] = mapped_column(String(1024))
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    low_confidence: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    pages: Mapped[list["DatasheetPage"]] = relationship(
        back_populates="datasheet", cascade="all, delete-orphan"
    )


class DatasheetPage(Base):
    __tablename__ = "datasheet_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    datasheet_id: Mapped[int] = mapped_column(ForeignKey("datasheets.id"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)

    datasheet: Mapped[Datasheet] = relationship(back_populates="pages")


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    website: Mapped[str | None] = mapped_column(String(512))


class Component(Base):
    __tablename__ = "components"
    __table_args__ = (
        Index("ix_components_search", "part_number", "manufacturer", "package"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    manufacturer: Mapped[str] = mapped_column(String(255), default="", index=True)
    part_number: Mapped[str] = mapped_column(String(255), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    package: Mapped[str] = mapped_column(String(255), default="", index=True)

    symbol_library_id: Mapped[int | None] = mapped_column(ForeignKey("symbol_libraries.id"))
    symbol_library: Mapped[str] = mapped_column(String(255), default="")
    symbol_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    pin_count: Mapped[int] = mapped_column(Integer, default=0)

    footprint_library_id: Mapped[int | None] = mapped_column(ForeignKey("footprint_libraries.id"))
    footprint_library: Mapped[str] = mapped_column(String(255), default="")
    footprint_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    footprint_file: Mapped[str | None] = mapped_column(String(1024))
    pad_count: Mapped[int] = mapped_column(Integer, default=0)

    model_3d_id: Mapped[int | None] = mapped_column(ForeignKey("models_3d.id"))
    model_path: Mapped[str | None] = mapped_column(String(1024))

    datasheet_id: Mapped[int | None] = mapped_column(ForeignKey("datasheets.id"))
    datasheet_path: Mapped[str | None] = mapped_column(String(1024))
    datasheet_url: Mapped[str | None] = mapped_column(String(1024))

    source: Mapped[str] = mapped_column(String(512), default="")
    verified_status: Mapped[str] = mapped_column(String(32), default="imported", index=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("import_history.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tags: Mapped[list["ComponentTag"]] = relationship(
        back_populates="component", cascade="all, delete-orphan"
    )
    supplier_links: Mapped[list["ComponentSupplier"]] = relationship(
        back_populates="component", cascade="all, delete-orphan"
    )


class ComponentTag(Base):
    __tablename__ = "component_tags"
    __table_args__ = (UniqueConstraint("component_id", "tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    tag: Mapped[str] = mapped_column(String(128), index=True)

    component: Mapped[Component] = relationship(back_populates="tags")


class ComponentSupplier(Base):
    __tablename__ = "component_suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier_part_number: Mapped[str] = mapped_column(String(255), index=True)
    unit_price: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    quantity_break: Mapped[int] = mapped_column(Integer, default=1)
    taxes_shipping_included: Mapped[int] = mapped_column(Integer, default=0)
    source_url: Mapped[str | None] = mapped_column(String(1024))
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    component: Mapped[Component] = relationship(back_populates="supplier_links")
    supplier: Mapped[Supplier] = relationship()


# -------------------------------------------- Module 4: Circuit Block Manager
class CircuitBlock(Base):
    __tablename__ = "circuit_blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    category: Mapped[str] = mapped_column(String(128), default="General", index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    intended_application: Mapped[str] = mapped_column(Text, default="")
    input_voltage_range: Mapped[str] = mapped_column(String(128), default="")
    output_limits: Mapped[str] = mapped_column(String(255), default="")
    external_connections: Mapped[str] = mapped_column(Text, default="")  # comma/JSON list
    known_limitations: Mapped[str] = mapped_column(Text, default="")
    revision_history: Mapped[str] = mapped_column(Text, default="")
    datasheet_refs: Mapped[str] = mapped_column(Text, default="")
    verified_status: Mapped[str] = mapped_column(String(32), default="unverified")
    package_dir: Mapped[str] = mapped_column(String(1024), unique=True)
    schematic_relpath: Mapped[str] = mapped_column(String(255), default="circuit.kicad_sch")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    dependencies: Mapped[list["BlockDependency"]] = relationship(
        back_populates="block", cascade="all, delete-orphan"
    )


class BlockDependency(Base):
    __tablename__ = "block_dependencies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    block_id: Mapped[int] = mapped_column(ForeignKey("circuit_blocks.id"), index=True)
    dep_type: Mapped[str] = mapped_column(String(32))  # symbol_lib | footprint_lib | model_3d
    identifier: Mapped[str] = mapped_column(String(255))
    bundled_relpath: Mapped[str | None] = mapped_column(String(512))

    block: Mapped[CircuitBlock] = relationship(back_populates="dependencies")


# ----------------------------------------- Module 6: Engineering Calculators
class CalculationRecord(Base):
    __tablename__ = "calculations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    calculator: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(255))
    inputs_json: Mapped[str] = mapped_column(Text)
    outputs_json: Mapped[str] = mapped_column(Text)
    equation: Mapped[str] = mapped_column(Text)
    assumptions: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ----------------------------------------- Module 8: BOM & Procurement Manager
class BOMRecord(Base):
    __tablename__ = "bom_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)
    project_name: Mapped[str] = mapped_column(String(255))
    line_count: Mapped[int] = mapped_column(Integer)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    snapshot_json: Mapped[str] = mapped_column(Text)
    export_path: Mapped[str | None] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------ KES v2.0: Project Dependency Manager & Portable Exporter
class PortableExportRecord(Base):
    __tablename__ = "portable_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_name: Mapped[str] = mapped_column(String(255), index=True)
    export_mode: Mapped[str] = mapped_column(String(64))
    portability_status: Mapped[str] = mapped_column(String(64))
    export_dir: Mapped[str] = mapped_column(String(1024))
    zip_path: Mapped[str | None] = mapped_column(String(1024))
    manifest_path: Mapped[str] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DependencyResolutionAudit(Base):
    __tablename__ = "dependency_resolutions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_name: Mapped[str] = mapped_column(String(255), index=True)
    issue_id: Mapped[str] = mapped_column(String(32))
    dependency_key: Mapped[str] = mapped_column(String(512))
    action: Mapped[str] = mapped_column(String(64))
    original_path: Mapped[str] = mapped_column(String(1024), default="")
    chosen_path: Mapped[str] = mapped_column(String(1024), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------ KES v2.1: LCSC Component Importer
class LCSCImportRecord(Base):
    __tablename__ = "lcsc_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lcsc_id: Mapped[str] = mapped_column(String(32), index=True)
    scope: Mapped[str] = mapped_column(String(32))  # project | global
    library_nickname: Mapped[str] = mapped_column(String(255))
    symbol_name: Mapped[str] = mapped_column(String(255))
    footprint_library: Mapped[str] = mapped_column(String(255))
    footprint_name: Mapped[str] = mapped_column(String(255))
    model_base_name: Mapped[str] = mapped_column(String(255), default="")
    library_root: Mapped[str] = mapped_column(String(1024))
    manifest_path: Mapped[str] = mapped_column(String(1024))
    manufacturer: Mapped[str] = mapped_column(String(255), default="")
    mpn: Mapped[str] = mapped_column(String(255), default="")
    warnings_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------ KES v2.2: Universal ZIP Component Importer
class ZipImportRecord(Base):
    __tablename__ = "zip_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_zip: Mapped[str] = mapped_column(String(1024), index=True)
    archive_sha256: Mapped[str] = mapped_column(String(64), index=True)
    scope: Mapped[str] = mapped_column(String(32))
    compatibility_class: Mapped[str] = mapped_column(String(64))
    symbol_library: Mapped[str] = mapped_column(String(255), default="")
    symbol_name: Mapped[str] = mapped_column(String(255), default="")
    footprint_library: Mapped[str] = mapped_column(String(255), default="")
    footprint_name: Mapped[str] = mapped_column(String(255), default="")
    model_names_json: Mapped[str] = mapped_column(Text, default="[]")
    library_root: Mapped[str] = mapped_column(String(1024))
    manifest_path: Mapped[str] = mapped_column(String(1024))
    converter_used: Mapped[str] = mapped_column(String(255), default="")
    warnings_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
