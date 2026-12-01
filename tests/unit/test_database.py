import pytest
from sqlalchemy import inspect, select

from database.database import Database
from database.models import Project, ValidationReport


def test_migrate_creates_tables():
    db = Database()
    assert db.migrate() >= 1
    names = set(inspect(db.engine).get_table_names())
    assert {"projects", "validation_reports", "application_settings", "schema_version"} <= names
    db.close()


def test_migrate_is_idempotent():
    db = Database()
    v1 = db.migrate()
    v2 = db.migrate()
    assert v1 == v2 == db.current_version()
    db.close()


def test_session_commit_and_rollback():
    db = Database()
    db.migrate()
    with db.session() as s:
        s.add(Project(name="demo", project_file="C:/demo/demo.kicad_pro"))
    with pytest.raises(RuntimeError):
        with db.session() as s:
            s.add(Project(name="lost", project_file="C:/lost/lost.kicad_pro"))
            raise RuntimeError("boom")
    with db.session() as s:
        names = s.execute(select(Project.name)).scalars().all()
    assert names == ["demo"]
    db.close()


def test_foreign_keys_enforced():
    db = Database()
    db.migrate()
    with pytest.raises(Exception):
        with db.session() as s:
            s.add(ValidationReport(project_id=999, report_type="erc", status="ok"))
    db.close()


def test_backup_before_new_migration():
    db = Database()
    db.migrate()
    calls = []
    new_version = db.current_version() + 1
    db.migrate(migrations=[(new_version, lambda conn: calls.append(1))])
    assert calls == [1]
    backups = list((db.path.parent / "backups" / "database").glob("*.db"))
    assert backups, "database should be backed up before migrating"
    db.close()
