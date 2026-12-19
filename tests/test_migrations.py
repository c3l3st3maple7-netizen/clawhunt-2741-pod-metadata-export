"""The Alembic migration must produce exactly the schema the models describe."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Boolean, DateTime, Integer, String, Text, Uuid, inspect, text
from sqlalchemy.dialects.postgresql import JSONB

from app.db import Base, engine

ROOT = Path(__file__).resolve().parent.parent


def _reset_schema() -> None:
    """Drop the tables and the revision marker, so each test starts from nothing."""
    Base.metadata.drop_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


def _config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def _canonical(type_: object) -> str:
    if isinstance(type_, JSONB):
        return "jsonb"
    if isinstance(type_, Uuid):
        return "uuid"
    if isinstance(type_, Text):
        return "text"
    if isinstance(type_, String):
        return f"varchar({type_.length})"
    if isinstance(type_, Boolean):
        return "boolean"
    if isinstance(type_, DateTime):
        return "timestamptz" if type_.timezone else "timestamp"
    if isinstance(type_, Integer):
        return "integer"
    return type(type_).__name__


def test_alembic_head_matches_the_models() -> None:
    _reset_schema()
    command.upgrade(_config(), "head")

    inspector = inspect(engine)
    assert set(inspector.get_table_names()) - {"alembic_version"} == set(Base.metadata.tables)
    for table in Base.metadata.tables.values():
        db_columns = {column["name"]: column for column in inspector.get_columns(table.name)}
        assert set(db_columns) == {column.name for column in table.columns}, table.name
        for column in table.columns:
            assert db_columns[column.name]["nullable"] == column.nullable, column.name
            db_type = _canonical(db_columns[column.name]["type"])
            assert db_type == _canonical(column.type), column.name
        db_indexes = {
            tuple(sorted(str(name) for name in index["column_names"]))
            for index in inspector.get_indexes(table.name)
        }
        model_indexes = {
            tuple(sorted(str(column.name) for column in index.columns))
            for index in table.indexes
        }
        assert db_indexes == model_indexes, table.name
    _reset_schema()


def test_migration_downgrades_cleanly() -> None:
    _reset_schema()
    command.upgrade(_config(), "head")
    command.downgrade(_config(), "base")
    assert set(inspect(engine).get_table_names()) - {"alembic_version"} == set()
