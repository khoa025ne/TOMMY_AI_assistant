from tommy.core.storage.migration import migrate
from tommy.core.storage.repositories import create_sqlite_engine


def test_migration_up_down_up(tmp_path):
    engine = create_sqlite_engine(tmp_path / "migration.db")
    try:
        migrate(engine)
        migrate(engine, "base", downgrade=True)
        with engine.connect() as db:
            assert not db.exec_driver_sql("SELECT name FROM sqlite_master WHERE name LIKE 'core_%'").fetchall()
        migrate(engine)
        with engine.connect() as db:
            assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0002_integration"
            assert db.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert db.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    finally:
        engine.dispose()
