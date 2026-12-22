"""Integration test for ``apply_tables`` transaction / savepoint semantics."""

from __future__ import annotations

from dataclasses import replace

import psycopg
import pytest
from conftest import _schema_conn

from geocomponents.schema import functions, postgis
from geocomponents.schema.plan import (
    CollectionPlan,
    ColumnPlan,
    ForeignKeyPlan,
    GeometryColumnPlan,
    NestedFieldPlan,
    SchemaPlan,
    TablePlan,
)


def _fk_plan(
    schema: str, table_names: list[str], geometry_type: str = "Point"
) -> SchemaPlan:
    """Minimal SchemaPlan where each table has a self-referential FK."""
    colls = []
    for name in table_names:
        table = TablePlan(
            schema=schema,
            name=name,
            columns=(
                ColumnPlan(
                    "id",
                    "uuid",
                    nullable=False,
                    primary_key=True,
                    default="gen_random_uuid()",
                ),
                ColumnPlan("parent_id", "uuid"),
            ),
            geometries=(GeometryColumnPlan("geometry", geometry_type, 4326),),
            primary_geometry="geometry",
            foreign_keys=(ForeignKeyPlan("parent_id", ref_table=f"{schema}.{name}"),),
        )
        colls.append(
            CollectionPlan(
                collection_name=name,
                feature_model="simple",
                table=table,
                functions={},  # apply_tables doesn't touch functions
            )
        )
    return SchemaPlan(schema_name=schema, collections=tuple(colls))


def test_apply_tables_grown_plan_survives_duplicate_fk_from_prior_run(db):
    """Re-applying a grown plan (new collection added since last apply) must
    create the new table cleanly, even though the pre-existing FKs raise
    DuplicateObject partway through the run. If DuplicateObject aborted the
    whole transaction, the freshly created table would be rolled back and the
    follow-up ``ALTER TABLE <new_table> ADD CONSTRAINT`` would fail with
    UndefinedTable.
    """
    schema = "tx_repro"
    conn = psycopg.connect(db, autocommit=False)
    try:
        with conn.transaction():
            conn.execute(f"drop schema if exists {schema} cascade")

        # Step 1: apply small plan (table 'a' with self-FK).
        postgis.apply_tables(conn, _fk_plan(schema, ["a"]))

        # Step 2: apply grown plan (adds table 'b' with its own self-FK).
        # Old code: raises psycopg.errors.UndefinedTable during 'b's ALTER.
        # Fixed code: DuplicateObject on 'a's FK is savepoint-scoped, 'b' survives.
        postgis.apply_tables(conn, _fk_plan(schema, ["a", "b"]))

        with conn.transaction():
            rows = conn.execute(
                "select table_name from information_schema.tables "
                "where table_schema = %s order by table_name",
                (schema,),
            ).fetchall()
        assert [r[0] for r in rows] == [
            "a",
            "b",
            "collection_capability",
            "schema_rule",
        ]
    finally:
        try:
            with conn.transaction():
                conn.execute(f"drop schema if exists {schema} cascade")
        finally:
            conn.close()


def test_apply_tables_refuses_changed_geometry_and_keeps_table(db):
    with _schema_conn(
        db, _fk_plan("tx_schema_guard", ["a"]), with_functions=False
    ) as conn:
        with pytest.raises(ValueError, match="reset or migrate"):
            postgis.apply_tables(
                conn, _fk_plan("tx_schema_guard", ["a"], geometry_type="LineString")
            )
        geometry_type = conn.execute(
            "select postgis_typmod_type(atttypmod) from pg_attribute "
            "where attrelid = 'tx_schema_guard.a'::regclass and attname = 'geometry'"
        ).fetchone()[0]
    assert geometry_type == "Point"


def test_logical_schema_takes_type_from_applied_column(db):
    with _schema_conn(
        db, _fk_plan("tx_catalog_schema", ["a"]), with_functions=False
    ) as conn:
        conn.execute("alter table tx_catalog_schema.a drop constraint a_parent_id_fkey")
        conn.execute(
            "alter table tx_catalog_schema.a alter column parent_id type integer "
            "using null::integer"
        )
        (schema,) = conn.execute(
            "select ogc.schema('tx_catalog_schema', 'a')"
        ).fetchone()
    assert schema["properties"]["parent_id"] == {"type": "integer"}


def test_logical_schema_of_plain_and_nested_columns(db):
    base = _fk_plan("tx_schema_fields", ["a"])
    coll = base.collections[0]
    table = replace(
        coll.table,
        columns=(
            *coll.table.columns,
            ColumnPlan("payload", "jsonb"),
            ColumnPlan(
                "details",
                "jsonb",
                nested_fields=(
                    NestedFieldPlan("seen_at", "timestamptz", required=True),
                ),
            ),
            ColumnPlan("short", "varchar(4)", max_length=4),
        ),
    )
    plan = replace(base, collections=(replace(coll, table=table),))
    with _schema_conn(db, plan, with_functions=False) as conn:
        (schema,) = conn.execute(
            "select ogc.schema('tx_schema_fields', 'a')"
        ).fetchone()
    assert schema == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "id": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
            "geometry": {"format": "geometry-point", "x-ogc-role": "primary-geometry"},
            "parent_id": {"type": "string", "format": "uuid"},
            "payload": {"type": "object"},
            "details": {
                "type": "object",
                "properties": {"seen_at": {"type": "string", "format": "date-time"}},
                "additionalProperties": False,
                "required": ["seen_at"],
            },
            "short": {"type": "string", "maxLength": 4},
        },
        "required": ["geometry"],
    }


def test_apply_functions_rejects_changed_plan_before_replacing_writers(db):
    plan = _fk_plan("tx_writer_guard", ["a"])
    with (
        _schema_conn(db, plan, with_functions=False),
        psycopg.connect(db, autocommit=False) as conn,
        pytest.raises(ValueError, match="reset or migrate"),
    ):
        functions.apply_functions(
            conn, _fk_plan("tx_writer_guard", ["a"], geometry_type="LineString")
        )


def test_apply_tables_is_atomic_on_unexpected_error(db, monkeypatch):
    """An unexpected error mid-plan must roll the DB back to the pre-apply
    state — schema installs shouldn't half-apply."""
    schema = "tx_atomic"
    conn = psycopg.connect(db, autocommit=False)
    try:
        with conn.transaction():
            conn.execute(f"drop schema if exists {schema} cascade")

        # Inject a bogus statement after the CREATE TABLEs by monkeypatching
        # table_statements to append one that will fail with a non-DuplicateObject
        # error.
        original = postgis.table_statements

        def patched(plan):
            stmts = original(plan)
            # Insert a syntactically-invalid statement AFTER the table creates.
            stmts.append("this is not valid sql")
            return stmts

        monkeypatch.setattr(postgis, "table_statements", patched)

        with pytest.raises(psycopg.Error):
            postgis.apply_tables(conn, _fk_plan(schema, ["a"]))

        # After the failure, the whole schema apply should be rolled back:
        # the schema itself should not exist.
        with conn.transaction():
            rows = conn.execute(
                "select schema_name from information_schema.schemata "
                "where schema_name = %s",
                (schema,),
            ).fetchall()
        assert rows == [], f"schema '{schema}' leaked despite mid-apply failure"
    finally:
        try:
            with conn.transaction():
                conn.execute(f"drop schema if exists {schema} cascade")
        finally:
            conn.close()
