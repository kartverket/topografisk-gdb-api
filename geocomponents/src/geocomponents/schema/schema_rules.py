"""Record the rules an applied description declares, one row per property path.

``ogc.schema`` builds logical schemas from these rows, taking the type from
the physical column where one exists. The generated writer
functions enforce the same rules from the same plan, so a description may only
be reapplied while its recorded rules are unchanged.
"""
# ruff: noqa: S608 - SQL is built from validated identifiers and psycopg literals.

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import psycopg
from psycopg import sql

from geocomponents.schema.plan import CollectionPlan, NestedFieldPlan, SchemaPlan
from geocomponents.schema.sql_identifiers import identifier


class SchemaRule(NamedTuple):
    collection: str
    path: tuple[str, ...]
    sql_type: str
    nullable: bool
    writable: bool
    required: bool  # required to send by client, i.e no server default
    ogc_role: str | None = None
    allowed_values: tuple[str, ...] = ()
    target_collection: str | None = None
    identifier_leaf: str | None = None


_COLUMNS = ", ".join(SchemaRule._fields)


def schema_rules(plan: SchemaPlan) -> list[SchemaRule]:
    return [rule for coll in plan.collections for rule in _collection_rules(coll)]


def _collection_rules(coll: CollectionPlan) -> Iterator[SchemaRule]:
    name = coll.collection_name
    table = coll.table
    id_column = next(col for col in table.columns if col.primary_key)
    oi_column = next((col for col in table.property_columns if col.id_inject_key), None)
    if oi_column is None:
        # Clients may suggest the id on create; the server generates it otherwise.
        yield SchemaRule(
            name,
            (id_column.name,),
            id_column.sql_type,
            nullable=False,
            writable=True,
            required=False,
            ogc_role="id",
        )
    geom = table.geometry
    yield SchemaRule(
        name,
        (geom.name,),
        f"geometry({geom.postgis_type}, {geom.srid})",
        nullable=geom.nullable,
        writable=coll.geometry_writable,
        required=not geom.nullable and coll.derived is None,
        ogc_role="primary-geometry",
    )
    writable = {col.name for col in table.writable_columns}
    for col in table.property_columns:
        server_fills = (
            col.default is not None
            or col.auto_increment
            or col.server_write_expr is not None
        )
        yield SchemaRule(
            name,
            (col.name,),
            col.sql_type,
            nullable=col.nullable,
            writable=col.name in writable,
            required=not col.nullable and not server_fills,
            allowed_values=col.codelist_values,
        )
        identifier_path = (
            (col.name, *col.id_inject_key.split(".")) if col is oi_column else None
        )
        yield from _nested_rules(
            name, (col.name,), col.nested_fields, identifier_path, id_column.sql_type
        )
    for role in coll.roles:
        yield SchemaRule(
            name,
            (role.property,),
            "reference",
            nullable=True,
            writable=True,
            required=False,
            target_collection=role.target_collection,
            identifier_leaf=role.oi_leaf,
        )


def _nested_rules(
    collection: str,
    parent: tuple[str, ...],
    fields: tuple[NestedFieldPlan, ...],
    identifier_path: tuple[str, ...] | None,
    id_type: str,
) -> Iterator[SchemaRule]:
    for field in fields:
        path = (*parent, field.name)
        if path == identifier_path:
            # The outward identifier holds the row id, so it takes the id's type and role.
            yield SchemaRule(
                collection,
                path,
                id_type,
                nullable=False,
                writable=True,
                required=False,
                ogc_role="id",
            )
        else:
            yield SchemaRule(
                collection,
                path,
                field.sql_type,
                nullable=not field.required,
                writable=not field.server_supplied,
                required=field.required and not field.server_supplied,
                allowed_values=field.codelist_values,
            )
        yield from _nested_rules(
            collection, path, field.fields, identifier_path, id_type
        )


def table_ddl(plan: SchemaPlan) -> str:
    return (
        f"create table if not exists {identifier(plan.schema_name, 'schema_rule')} ("
        "collection text not null, path text[] not null, sql_type text not null, "
        "nullable boolean not null, writable boolean not null, "
        "required boolean not null, ogc_role text, allowed_values text[] not null, "
        "target_collection text, identifier_leaf text, "
        "primary key (collection, path))"
    )


def _literal(value: object) -> str:
    # psycopg renders tuples as records; text[] columns need lists.
    return sql.Literal(list(value) if isinstance(value, tuple) else value).as_string()


def seed_ddl(plan: SchemaPlan) -> str:
    values = ", ".join(
        f"({', '.join(map(_literal, rule))})" for rule in schema_rules(plan)
    )
    return (
        f"insert into {identifier(plan.schema_name, 'schema_rule')} ({_COLUMNS}) "
        f"values {values} on conflict (collection, path) do nothing"
    )


def assert_unchanged(conn: psycopg.Connection, plan: SchemaPlan) -> None:
    """Refuse to reapply a changed description; that needs a reset or a migration.

    New collections may be added. Existing collections must keep exactly the
    rules they were applied with.
    """
    schema = plan.schema_name
    if conn.execute("select to_regnamespace(%s)", (schema,)).fetchone()[0] is None:
        return
    table = identifier(schema, "schema_rule")
    if conn.execute("select to_regclass(%s)", (table,)).fetchone()[0] is None:
        raise ValueError(f"dataset '{schema}' needs a reset or migration")
    applied = {
        rule._replace(path=tuple(rule.path), allowed_values=tuple(rule.allowed_values))
        for rule in map(
            SchemaRule._make, conn.execute(f"select {_COLUMNS} from {table}")
        )
    }
    applied_collections = {rule.collection for rule in applied}
    proposed = {
        rule for rule in schema_rules(plan) if rule.collection in applied_collections
    }
    if applied != proposed:
        raise ValueError(
            f"dataset '{schema}' schema changed; reset or migrate before applying"
        )
