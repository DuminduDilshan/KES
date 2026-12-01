"""Database engine, sessions and versioned migrations."""

from __future__ import annotations

import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from core import paths
from core.logging_config import get_logger
from database import models
from database.migrations import MIGRATIONS

log = get_logger("database")


def _enable_sqlite_fk(dbapi_conn, _record):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class Database:
    def __init__(self, db_path: Path | None = None):
        self.path = db_path or paths.database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine: Engine = create_engine(f"sqlite:///{self.path}", future=True)
        event.listen(self.engine, "connect", _enable_sqlite_fk)
        self._sessionmaker = sessionmaker(self.engine, expire_on_commit=False)

    # ------------------------------------------------------------------ schema
    def current_version(self) -> int:
        with self.engine.begin() as conn:
            models.SchemaVersion.__table__.create(conn, checkfirst=True)
            versions = conn.execute(select(models.SchemaVersion.version)).scalars().all()
        return max(versions, default=0)

    def migrate(self, migrations: list[tuple[int, Callable[[Connection], None]]] | None = None) -> int:
        migrations = sorted(migrations or MIGRATIONS, key=lambda m: m[0])
        current = self.current_version()
        pending = [m for m in migrations if m[0] > current]
        if not pending:
            return current
        if current > 0:
            self.backup(f"pre_migration_v{current}")
        for version, fn in pending:
            log.info("Applying database migration v%d", version)
            with self.engine.begin() as conn:  # one transaction per migration
                fn(conn)
                conn.execute(models.SchemaVersion.__table__.insert().values(version=version))
        return pending[-1][0]

    def backup(self, label: str = "manual") -> Path | None:
        if not self.path.exists():
            return None
        dest_dir = paths.backup_dir() / "database"
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        dest = dest_dir / f"kes_{label}_{stamp}.db"
        self.engine.dispose()
        shutil.copy2(self.path, dest)
        log.info("Database backed up to %s", dest)
        return dest

    # ----------------------------------------------------------------- session
    @contextmanager
    def session(self) -> Iterator[Session]:
        """Transactional session: commits on success, rolls back on error."""
        s = self._sessionmaker()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def close(self) -> None:
        self.engine.dispose()
