"""DB contract tests for the association_role and association tables.

These tests prove that the description generates exactly the relationship schema
it claims to, that links round-trip through the public ``ogc.feature_*`` surface,
and that reapplying a description without a role keeps the links already written.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import psycopg
import pytest
from conftest import _schema_conn
from fixtures.collection_cases import PLAIN, SIMPLE_DATASET, WITH_ID
from fixtures.description_cache import resolved_dataset
from fixtures.features import GEOM

from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.schema import postgis
from geocomponents.schema.build import build_schema_plan

SOURCE = "with_links"
_SCHEMA = psycopg.sql.Identifier(SIMPLE_DATASET)


# --------------------------------------------------------------------------
# Shared setup
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def links_conn(db):
    """Apply a fresh simple fixture schema; yield an autocommit connection."""
    plan = build_schema_plan(resolved_dataset(SIMPLE_DATASET))
    with _schema_conn(db, plan, with_functions=True) as conn:
        yield conn


def _create(conn, collection, properties, *, geometry_type="LineString"):
    feature = {
        "type": "Feature",
        "geometry": GEOM[geometry_type],
        "properties": properties,
    }
    return conn.execute(
        "select ogc.feature_create(%s, %s, %s::jsonb)",
        (SIMPLE_DATASET, collection, json.dumps(feature)),
    ).fetchone()[0]


def _create_with_id(conn):
    return _create(conn, WITH_ID, {"identification": {}})


def _create_source(conn, properties):
    return _create(conn, SOURCE, properties, geometry_type="MultiPolygon")


def _item(conn, collection, fid):
    return conn.execute(
        "select ogc.feature_item(%s, %s, %s)", (SIMPLE_DATASET, collection, fid)
    ).fetchone()[0]


def _delete(conn, collection, fid):
    conn.execute(
        "select ogc.feature_delete(%s, %s, %s)", (SIMPLE_DATASET, collection, fid)
    )


def _association_count(conn, source_id):
    return conn.execute(
        psycopg.sql.SQL(
            "select count(*) from {}.association where source_id = %s"
        ).format(_SCHEMA),
        (source_id,),
    ).fetchone()[0]


def _reference(target_collection):
    return {
        "type": "array",
        "items": {
            "type": "string",
            "format": "uuid",
            "x-ogc-role": "reference",
            "x-ogc-collectionId": target_collection,
        },
    }


def test_logical_schema_lists_relationships_as_references(links_conn):
    schema = links_conn.execute(
        "select ogc.schema(%s, %s)", (SIMPLE_DATASET, SOURCE)
    ).fetchone()[0]
    assert schema["properties"] == {
        "id": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
        "area": {
            "format": "geometry-multipolygon",
            "x-ogc-role": "primary-geometry",
        },
        "boundedBy": _reference(WITH_ID),
        "describedBy": _reference(PLAIN),
    }


@pytest.mark.parametrize(
    "collection", ["missing", "schema_rule", "association", "association_role"]
)
def test_logical_schema_rejects_names_that_are_not_collections(links_conn, collection):
    with pytest.raises(psycopg.errors.UndefinedTable):
        links_conn.execute("select ogc.schema(%s, %s)", (SIMPLE_DATASET, collection))


def test_links_round_trip_through_crud(links_conn):
    target_id = _create_with_id(links_conn)
    plain_id = _create(links_conn, PLAIN, {})
    bounded_by = [{"featuretype": WITH_ID, "testid": str(target_id)}]
    described_by = [{"featuretype": PLAIN, "id": str(plain_id)}]
    source_id = _create_source(
        links_conn, {"boundedBy": bounded_by, "describedBy": described_by}
    )
    try:
        created_properties = _item(links_conn, SOURCE, source_id)["properties"]

        # PATCH rewrites only the named link property.
        links_conn.execute(
            "select ogc.feature_update(%s, %s, %s, %s::jsonb)",
            (
                SIMPLE_DATASET,
                SOURCE,
                source_id,
                json.dumps({"properties": {"boundedBy": []}}),
            ),
        )
        patched_properties = _item(links_conn, SOURCE, source_id)["properties"]

        _delete(links_conn, SOURCE, source_id)
        assert (
            created_properties,
            patched_properties,
            _association_count(links_conn, source_id),
        ) == (
            {"boundedBy": bounded_by, "describedBy": described_by},
            {"describedBy": described_by},
            0,
        )
    finally:
        _delete(links_conn, SOURCE, source_id)
        _delete(links_conn, PLAIN, plain_id)
        _delete(links_conn, WITH_ID, target_id)


@pytest.mark.parametrize(
    ("link", "error_fragment"),
    [
        ({"featuretype": PLAIN, "testid": str(uuid.uuid4())}, "featuretype"),
        ({"featuretype": WITH_ID, "id": str(uuid.uuid4())}, "identifier key"),
        ({"featuretype": WITH_ID, "testid": str(uuid.uuid4())}, "not found"),
    ],
    ids=["wrong-featuretype", "wrong-identifier-key", "unknown-target"],
)
def test_invalid_links_are_rejected(links_conn, link, error_fragment):
    with pytest.raises(psycopg.errors.RaiseException, match=error_fragment):
        _create_source(links_conn, {"boundedBy": [link]})


def test_deleting_a_linked_target_is_rejected_until_the_source_is_updated(
    links_conn,
):
    target_id = _create_with_id(links_conn)
    source_id = _create_source(
        links_conn,
        {"boundedBy": [{"featuretype": WITH_ID, "testid": str(target_id)}]},
    )
    try:
        with pytest.raises(
            psycopg.errors.RaiseException,
            match=rf"linked from {SOURCE}\.boundedBy \({source_id}\); "
            "update the source first",
        ):
            _delete(links_conn, WITH_ID, target_id)
        assert _item(links_conn, WITH_ID, target_id) is not None

        links_conn.execute(
            "select ogc.feature_update(%s, %s, %s, %s::jsonb)",
            (
                SIMPLE_DATASET,
                SOURCE,
                source_id,
                json.dumps({"properties": {"boundedBy": []}}),
            ),
        )
        _delete(links_conn, WITH_ID, target_id)
        assert _item(links_conn, WITH_ID, target_id) is None
    finally:
        _delete(links_conn, SOURCE, source_id)
        _delete(links_conn, WITH_ID, target_id)


def test_duplicate_link_target_is_rejected(links_conn):
    target_id = _create_with_id(links_conn)
    link = {"featuretype": WITH_ID, "testid": str(target_id)}
    try:
        with pytest.raises(psycopg.errors.RaiseException, match="duplicate target"):
            _create_source(links_conn, {"boundedBy": [link, link]})
    finally:
        _delete(links_conn, WITH_ID, target_id)


# --------------------------------------------------------------------------
# Golden-table helpers
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleRow:
    source_collection: str
    property: str
    target_collection: str


@dataclass(frozen=True)
class ColumnInfo:
    column_name: str
    data_type: str
    is_nullable: str


def _render_role_rows(rows: list[RoleRow]) -> str:
    header = f"{'source_collection':<20} {'property':<20} {'target_collection'}"
    sep = "-" * len(header)
    lines = [header, sep]
    for r in sorted(rows, key=lambda r: (r.source_collection, r.property)):
        lines.append(
            f"{r.source_collection:<20} {r.property:<20} {r.target_collection}"
        )
    return "\n".join(lines)


def _render_column_info(rows: list[ColumnInfo]) -> str:
    header = f"{'column_name':<22} {'data_type':<10} is_nullable"
    sep = "-" * len(header)
    lines = [header, sep]
    for r in sorted(rows, key=lambda r: r.column_name):
        lines.append(f"{r.column_name:<22} {r.data_type:<10} {r.is_nullable}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Expected
# --------------------------------------------------------------------------

_EXPECTED_ROLE_ROWS: list[RoleRow] = [
    RoleRow(SOURCE, "boundedBy", WITH_ID),
    RoleRow(SOURCE, "describedBy", PLAIN),
]

_EXPECTED_ROLE_COLUMNS: list[ColumnInfo] = [
    ColumnInfo("property", "text", "NO"),
    ColumnInfo("source_collection", "text", "NO"),
    ColumnInfo("target_collection", "text", "NO"),
]

_EXPECTED_ASSOC_COLUMNS: list[ColumnInfo] = [
    ColumnInfo("property", "text", "NO"),
    ColumnInfo("source_collection", "text", "NO"),
    ColumnInfo("source_id", "uuid", "NO"),
    ColumnInfo("target_id", "uuid", "NO"),
]


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------


def test_catalogue_rows_expected(links_conn):
    rows = links_conn.execute(
        psycopg.sql.SQL(
            "select source_collection, property, target_collection "
            "from {}.association_role order by source_collection, property"
        ).format(_SCHEMA)
    ).fetchall()
    actual = [RoleRow(*r) for r in rows]
    assert _render_role_rows(actual) == _render_role_rows(_EXPECTED_ROLE_ROWS)


def test_association_and_role_column_shapes(links_conn):
    """Column names, types, and nullability sorted by name."""

    def _columns(table: str) -> list[ColumnInfo]:
        rows = links_conn.execute(
            "select column_name, data_type, is_nullable "
            "from information_schema.columns "
            "where table_schema = %s and table_name = %s "
            "order by column_name",
            (SIMPLE_DATASET, table),
        ).fetchall()
        return [ColumnInfo(*r) for r in rows]

    assert _render_column_info(_columns("association_role")) == _render_column_info(
        _EXPECTED_ROLE_COLUMNS
    )
    assert _render_column_info(_columns("association")) == _render_column_info(
        _EXPECTED_ASSOC_COLUMNS
    )


def test_constraints_are_canonical(links_conn):
    """Constraints via pg_get_constraintdef match the declared primary key and
    foreign key; Postgres regenerates this string so it is canonical.
    """

    def _constraints(table: str) -> list[str]:
        return sorted(
            row[0]
            for row in links_conn.execute(
                "select pg_get_constraintdef(oid) "
                "from pg_constraint "
                "where conrelid = %s::regclass",
                (f'"{SIMPLE_DATASET}".{table}',),
            ).fetchall()
        )

    assert _constraints("association_role") == [
        "PRIMARY KEY (source_collection, property)",
    ]
    assert _constraints("association") == sorted(
        [
            "PRIMARY KEY (source_collection, source_id, property, target_id)",
            "FOREIGN KEY (source_collection, property) "
            f'REFERENCES "{SIMPLE_DATASET}".association_role(source_collection, property)',
        ]
    )


def test_dataset_with_no_relationships_applies_cleanly(db, simple_description):
    """A dataset with no relationships gets no association tables"""
    simple_description["collections"] = [
        c for c in simple_description["collections"] if c["name"] != SOURCE
    ]
    plan = build_schema_plan(
        resolve_dataset(DatasetDef.model_validate(simple_description))
    )
    assert plan.association_role_rows == ()

    with _schema_conn(db, plan, with_functions=False) as conn:
        exists = conn.execute(
            "select to_regclass(%s)", (f'"{plan.schema_name}".association_role',)
        ).fetchone()[0]
        assert exists is None


def test_apply_tables_refuses_removed_role_and_keeps_its_links(
    links_conn, db, simple_description
):
    target_id = _create_with_id(links_conn)
    source_id = _create_source(
        links_conn,
        {"boundedBy": [{"featuretype": WITH_ID, "testid": str(target_id)}]},
    )
    try:
        source = next(
            c for c in simple_description["collections"] if c["name"] == SOURCE
        )
        source["relationships"] = [
            r for r in source["relationships"] if r["property"] != "boundedBy"
        ]
        stripped_plan = build_schema_plan(
            resolve_dataset(DatasetDef.model_validate(simple_description))
        )

        with (
            psycopg.connect(db, autocommit=True) as apply_conn,
            pytest.raises(ValueError, match="reset or migrate"),
        ):
            postgis.apply_tables(apply_conn, stripped_plan)

        # The existing link must still be there; nothing was changed.
        assert _association_count(links_conn, source_id) == 1
    finally:
        _delete(links_conn, SOURCE, source_id)
        _delete(links_conn, WITH_ID, target_id)
