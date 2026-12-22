"""Language-agnostic DB contract: the ``ogc.feature_*`` dispatch surface.

These tests connect to PostGIS and call ONLY the public dispatch functions with
OGC identifiers ``(dataset, collection)`` — never a table or internal function
name, never any geocomponents Python internals. Any database that exposes the same
``ogc.feature_*`` contract (in any language) passes them unchanged.

They are *generic*: the checks are derived from each dataset description, so they
apply to any dataset. A couple of *fixed* golden assertions pin the examples.
"""

from __future__ import annotations

import json
from uuid import uuid4

import psycopg
import pytest
from conftest import _schema_conn
from fixtures.collection_cases import (
    COLLECTION_CASES,
    PLAIN,
    SIMPLE_CASES,
    SIMPLE_DATASET,
    TOPOLOGY_CASES,
    WITH_ID,
    CollectionCase,
)
from fixtures.features import GEOM, OMIT_GEOMETRY, field_value, sample_feature
from fixtures.schema_examples import (
    expected_logical_schema,
    schema_example_description,
)

from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.schema.build import build_schema_plan


# -- thin wrappers over the contract surface --------------------------------
def _items(cur, ds, coll, bbox=None, lim=10, off=0, with_matched=True):  # noqa: PLR0913, PLR0917 - mirrors the ogc.feature_items dispatch signature
    cur.execute(
        "select ogc.feature_items(%s,%s,%s,%s,%s,%s)",
        (ds, coll, bbox, lim, off, with_matched),
    )
    return cur.fetchone()[0]


def _item(cur, ds, coll, fid):
    cur.execute("select ogc.feature_item(%s,%s,%s)", (ds, coll, fid))
    return cur.fetchone()[0]


def test_logical_schema_of_simple_collection(db, simple_description):
    dataset = resolve_dataset(
        DatasetDef.model_validate(schema_example_description(simple_description))
    )
    with _schema_conn(db, build_schema_plan(dataset)) as conn:
        schema = conn.execute(
            "select ogc.schema(%s, 'with_id')",
            (dataset.name,),
        ).fetchone()[0]
    assert schema == expected_logical_schema()


def _create(cur, ds, coll, feature):
    cur.execute(
        "select ogc.feature_create(%s,%s,%s)",
        (ds, coll, json.dumps(feature)),
    )
    return cur.fetchone()[0]


def _replace(cur, ds, coll, fid, feature):
    cur.execute(
        "select ogc.feature_replace(%s,%s,%s,%s)",
        (ds, coll, fid, json.dumps(feature)),
    )
    return cur.fetchone()[0]


def _update(cur, ds, coll, fid, feature):
    cur.execute(
        "select ogc.feature_update(%s,%s,%s,%s)",
        (ds, coll, fid, json.dumps(feature)),
    )
    return cur.fetchone()[0]


def _delete(cur, ds, coll, fid):
    cur.execute("select ogc.feature_delete(%s,%s,%s)", (ds, coll, fid))
    return cur.fetchone()[0]


def _write_entrypoints(cur):
    cur.execute(
        """
        select p.proname
        from pg_proc p
        join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'ogc'
          and p.proname like 'feature_%'
          and p.proname not in ('feature_item', 'feature_items')
        order by p.proname
        """
    )
    return [row[0].removeprefix("feature_") for row in cur.fetchall()]


def _call_write_entrypoint(cur, op, ds, coll, feature):
    fid = uuid4()
    if op == "create":
        return _create(cur, ds, coll, feature)
    if op == "delete":
        return _delete(cur, ds, coll, fid)
    if op == "replace":
        return _replace(cur, ds, coll, fid, feature)
    if op == "update":
        return _update(cur, ds, coll, fid, feature)
    raise AssertionError(f"unhandled public write entrypoint: {op}")


def _collection(datasets, dataset_name, collection_name):
    for dataset in datasets:
        if dataset.name != dataset_name:
            continue
        for collection in dataset.collections:
            if collection.name == collection_name:
                return collection
    raise AssertionError(f"missing collection {dataset_name}.{collection_name}")


@pytest.mark.parametrize(
    "case", COLLECTION_CASES, ids=[case.id for case in COLLECTION_CASES]
)
def test_items_returns_valid_featurecollection_for_every_collection(
    case: CollectionCase, conn
):
    with conn.cursor() as cur:
        fc = _items(cur, case.dataset, case.collection.name)
        assert fc["type"] == "FeatureCollection"
        assert isinstance(fc["features"], list)
        assert isinstance(fc["numberReturned"], int)
        assert "numberMatched" in fc  # with_matched default true


@pytest.mark.parametrize(
    "case", COLLECTION_CASES, ids=[case.id for case in COLLECTION_CASES]
)
def test_with_matched_toggles_numbermatched(case: CollectionCase, conn):
    with conn.cursor() as cur:
        assert "numberMatched" not in _items(
            cur, case.dataset, case.collection.name, with_matched=False
        )


# TODO: Use one explicit model for PATCH; picking fields by position hides
# server-managed behavior.
@pytest.mark.parametrize("case", SIMPLE_CASES, ids=[case.id for case in SIMPLE_CASES])
def test_simple_collections_support_full_crud_roundtrip(case: CollectionCase, conn):
    with conn.cursor() as cur:
        coll = case.collection
        writable = [
            f for f in coll.fields if not coll.id_path or f.name != coll.id_path[0]
        ]
        witness, changed = writable[:2] if len(writable) >= 2 else (None, None)
        feat = sample_feature(
            coll,
            properties={witness.name: field_value(witness)} if witness else None,
        )
        fid = _create(cur, case.dataset, coll.name, feat)

        got = _item(cur, case.dataset, coll.name, fid)
        assert got["type"] == "Feature"
        assert str(got["id"]) == str(fid)

        # A second declared property witnesses that PATCH leaves other values intact.
        if changed is not None and witness is not None:
            cur.execute(
                "select ogc.feature_update(%s,%s,%s,%s)",
                (
                    case.dataset,
                    coll.name,
                    fid,
                    json.dumps({"properties": {changed.name: field_value(changed, 1)}}),
                ),
            )
            props = _item(cur, case.dataset, coll.name, fid)["properties"]
            assert props[changed.name] == field_value(changed, 1)
            assert props[witness.name] == field_value(witness)

        cur.execute(
            "select ogc.feature_delete(%s,%s,%s)", (case.dataset, coll.name, fid)
        )
        assert cur.fetchone()[0] is True
        assert _item(cur, case.dataset, coll.name, fid) is None


@pytest.mark.parametrize(
    "case", TOPOLOGY_CASES, ids=[case.id for case in TOPOLOGY_CASES]
)
def test_topology_collections_reject_writes_at_the_db(case: CollectionCase, conn):
    with conn.cursor() as cur:
        write_ops = _write_entrypoints(cur)
        coll = case.collection
        for op in write_ops:
            with pytest.raises(psycopg.errors.RaiseException) as excinfo:
                _call_write_entrypoint(
                    cur,
                    op,
                    case.dataset,
                    coll.name,
                    sample_feature(coll),
                )
            assert excinfo.value.sqlstate == "P0001"
        # Reads still work.
        assert _items(cur, case.dataset, coll.name)["type"] == "FeatureCollection"


def test_create_without_geometry_is_rejected(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    feature = sample_feature(coll, geometry=OMIT_GEOMETRY)

    with conn.cursor() as cur, pytest.raises(psycopg.errors.RaiseException) as excinfo:
        # autocommit: the failed statement is its own transaction.
        _create(cur, SIMPLE_DATASET, PLAIN, feature)

    assert excinfo.value.sqlstate == "P0001"


def test_create_with_null_geometry_is_rejected(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    feature = sample_feature(coll, geometry=None)

    with conn.cursor() as cur, pytest.raises(psycopg.errors.RaiseException) as excinfo:
        _create(cur, SIMPLE_DATASET, PLAIN, feature)

    assert excinfo.value.sqlstate == "P0001"


def test_create_with_invalid_geometry_payload_is_rejected(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    feature = sample_feature(coll, geometry="nonsense")

    with conn.cursor() as cur, pytest.raises(psycopg.errors.RaiseException) as excinfo:
        _create(cur, SIMPLE_DATASET, PLAIN, feature)

    assert excinfo.value.sqlstate == "P0001"


def test_replace_without_geometry_is_rejected(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur, pytest.raises(psycopg.errors.RaiseException) as excinfo:
        fid = _create(cur, SIMPLE_DATASET, PLAIN, sample_feature(coll))
        replacement = sample_feature(
            coll,
            geometry=OMIT_GEOMETRY,
            properties={"feltØ": "replaced"},
        )
        _replace(cur, SIMPLE_DATASET, PLAIN, fid, replacement)

    assert excinfo.value.sqlstate == "P0001"


def test_update_without_geometry_keeps_existing_geometry(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur:
        fid = _create(cur, SIMPLE_DATASET, PLAIN, sample_feature(coll))
        before = _item(cur, SIMPLE_DATASET, PLAIN, fid)
        assert before is not None

        _update(
            cur,
            SIMPLE_DATASET,
            PLAIN,
            fid,
            {"properties": {"feltØ": "patched-without-geometry"}},
        )

        after = _item(cur, SIMPLE_DATASET, PLAIN, fid)
        assert after is not None
        assert after["geometry"] == before["geometry"]
        assert after["properties"]["feltØ"] == "patched-without-geometry"


def test_update_with_null_geometry_is_rejected(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur, pytest.raises(psycopg.errors.RaiseException) as excinfo:
        fid = _create(cur, SIMPLE_DATASET, PLAIN, sample_feature(coll))
        _update(
            cur,
            SIMPLE_DATASET,
            PLAIN,
            fid,
            {
                "geometry": None,
                "properties": {"feltØ": "patched-null-geometry"},
            },
        )

    assert excinfo.value.sqlstate == "P0001"


# ===========================================================================
# Fixed golden (the simple fixture)
# ===========================================================================
def test_golden_plain_feature_shape(conn):
    properties = {"feltØ": "G1", "egenskaper": {"verdiÅ": 5}}
    with conn.cursor() as cur:
        fid = _create(
            cur,
            SIMPLE_DATASET,
            PLAIN,
            {
                "type": "Feature",
                "geometry": GEOM["LineString"],
                "properties": properties,
            },
        )
        feat = _item(cur, SIMPLE_DATASET, PLAIN, fid)
        assert (feat["geometry"], feat["properties"]) == (
            GEOM["LineString"],
            properties,
        )
        _delete(cur, SIMPLE_DATASET, PLAIN, fid)


@pytest.mark.parametrize("operation", ["create", "replace", "update"])
def test_declared_string_length_is_enforced(conn, operation):
    with conn.cursor() as cur:
        feature = {
            "type": "Feature",
            "geometry": GEOM["LineString"],
            "properties": {"label": "1234", "identification": {}},
        }
        fid = _create(cur, SIMPLE_DATASET, WITH_ID, feature)
        feature["properties"]["label"] = "12345"
        with pytest.raises(psycopg.Error, match=r"label.*max_length"):
            if operation == "create":
                _create(cur, SIMPLE_DATASET, WITH_ID, feature)
            elif operation == "replace":
                _replace(cur, SIMPLE_DATASET, WITH_ID, fid, feature)
            else:
                _update(
                    cur,
                    SIMPLE_DATASET,
                    WITH_ID,
                    fid,
                    {"properties": {"label": "12345"}},
                )
        assert _item(cur, SIMPLE_DATASET, WITH_ID, fid)["properties"]["label"] == "1234"
        _delete(cur, SIMPLE_DATASET, WITH_ID, fid)
