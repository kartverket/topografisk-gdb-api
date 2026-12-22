"""Contract tests for the rule that a collection's id path carries the feature id."""

from __future__ import annotations

import json
import uuid as _uuid_mod
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
import yaml
from conftest import _schema_conn
from starlette.testclient import TestClient

from geocomponents.api.geojson_schema import geojson_feature_schema
from geocomponents.api.pygeoapi_provider import PygeoapiProvider
from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.gateway.mounter import build_gateway
from geocomponents.schema.build import build_schema_plan

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "simple_features.yaml"


_DS = "EksempelDatasett"
_COLL = "with_id"
_PLAIN = "NårwegiænØbject"
_GEOM = {"type": "LineString", "coordinates": [[10.0, 55.0], [11.0, 56.0]]}


def test_simple_feature_yaml_matches_expected_description(simple_description):
    assert (
        yaml.safe_load(_FIXTURE_PATH.read_text(encoding="utf-8")) == simple_description
    )


def _u(n: int) -> str:
    """Deterministic UUID from integer; no hand-typed hex strings."""
    return str(_uuid_mod.UUID(int=n))


# Only two named constants; everything else is inline _u(n).
_A = _u(0xA)  # identity via feature.id
_B = _u(0xB)  # identity via the id path


@pytest.fixture
def oid_conn(db, simple_dataset):
    with _schema_conn(db, build_schema_plan(simple_dataset)) as conn:
        yield conn


def _feature(*, fid: str | None = None, id_field: str | None = None) -> dict:
    props: dict = {"identification": {}}
    if id_field is not None:
        props["identification"]["testid"] = id_field
    f: dict = {"type": "Feature", "geometry": _GEOM, "properties": props}
    if fid is not None:
        f["id"] = fid
    return f


def _plain_feature() -> dict:
    return {
        "type": "Feature",
        "geometry": _GEOM,
        "properties": {"feltØ": "før", "egenskaper": {"verdiÅ": 2026}},
    }


def _create(conn, feature, *, coll: str = _COLL) -> str:
    row = conn.execute(
        "select ogc.feature_create(%s, %s, %s)",
        (_DS, coll, json.dumps(feature)),
    ).fetchone()
    return str(row[0])


def _replace(conn, fid: str, feature) -> bool:
    row = conn.execute(
        "select ogc.feature_replace(%s, %s, %s, %s)",
        (_DS, _COLL, fid, json.dumps(feature)),
    ).fetchone()
    return row[0]


def _update(conn, fid: str, feature) -> bool:
    row = conn.execute(
        "select ogc.feature_update(%s, %s, %s, %s)",
        (_DS, _COLL, fid, json.dumps(feature)),
    ).fetchone()
    return row[0]


def _fetch(conn, fid: str, *, coll: str = _COLL) -> dict | None:
    row = conn.execute(
        "select ogc.feature_item(%s, %s, %s::uuid)",
        (_DS, coll, fid),
    ).fetchone()
    return row[0] if row else None


def _id_path_of(feature: dict) -> str | None:
    return feature["properties"]["identification"].get("testid")


# ── Insert identity resolution ─────────────────────────────────────────────────


@dataclass(frozen=True)
class CreateCase:
    id: str
    fid: str | None  # value for GeoJSON feature.id
    id_field: str | None  # value for identification.testid
    expected_id: str | None  # expected row id; None means server-minted
    expected_sqlstate: str | None  # None means success


_CREATE_CASES: list[CreateCase] = [
    CreateCase("feature-id-only", _A, None, _A, None),
    CreateCase("id-path-only", None, _B, _B, None),
    CreateCase("both-equal", _u(0xC), _u(0xC), _u(0xC), None),
    CreateCase("both-different", _A, _B, None, "P0001"),
    CreateCase("neither", None, None, None, None),
    CreateCase("non-uuid-feature-id", "NOT-A-UUID", None, None, "P0001"),
    CreateCase("non-uuid-id-path", None, "NOT-A-UUID", None, "P0001"),
]

_ACCEPTED = [c for c in _CREATE_CASES if c.expected_sqlstate is None]
_REJECTED = [c for c in _CREATE_CASES if c.expected_sqlstate is not None]


@pytest.mark.parametrize("case", _ACCEPTED, ids=[c.id for c in _ACCEPTED])
def test_create_accepted(oid_conn, case: CreateCase):
    """Accepted inserts are stored under the resolved id, projected back on read."""
    new_id = _create(oid_conn, _feature(fid=case.fid, id_field=case.id_field))
    if case.expected_id is not None:
        assert new_id == case.expected_id
    got = _fetch(oid_conn, new_id)
    assert got is not None
    assert got["id"] == new_id
    assert _id_path_of(got) == new_id


@pytest.mark.parametrize("case", _REJECTED, ids=[c.id for c in _REJECTED])
def test_create_rejected(oid_conn, case: CreateCase):
    """Invalid inserts are rejected with the declared SQLSTATE."""
    with pytest.raises(psycopg.Error) as exc:
        _create(oid_conn, _feature(fid=case.fid, id_field=case.id_field))
    assert exc.value.sqlstate == case.expected_sqlstate
    if "NOT-A-UUID" in (case.fid, case.id_field):
        assert "NOT-A-UUID" in str(exc.value)


# ── Update identity guard ──────────────────────────────────────────────────────


def test_update_with_different_id_path_value_is_rejected(oid_conn):
    """A patch carrying a different id path value is rejected P0001."""
    fid = _u(0xE0)
    _create(oid_conn, _feature(fid=fid))
    with pytest.raises(psycopg.Error) as exc:
        _update(oid_conn, fid, _feature(id_field=_u(0xE1)))
    assert exc.value.sqlstate == "P0001"


def test_update_with_same_id_path_value_is_accepted(oid_conn):
    """A patch carrying the matching id path value is a valid round-trip."""
    fid = _u(0xF0)
    _create(oid_conn, _feature(fid=fid))
    assert _update(oid_conn, fid, _feature(id_field=fid)) is True


# ── Projection and addressability ─────────────────────────────────────────────────


def test_id_path_is_projected_and_addressable(oid_conn):
    """The id path equals feature.id on read; the feature is reachable by it."""
    fid = _u(0x70)
    _create(oid_conn, _feature(fid=fid))
    got = _fetch(oid_conn, fid)
    assert got is not None
    assert got["id"] == fid
    assert _id_path_of(got) == fid


# ── Replace identity guard ──────────────────────────────────────────────────────


def test_replace_with_different_id_path_value_is_rejected(oid_conn):
    """A replace carrying a different id path value is rejected P0001."""
    fid = _u(0x80)
    _create(oid_conn, _feature(fid=fid))
    with pytest.raises(psycopg.Error) as exc:
        _replace(oid_conn, fid, _feature(id_field=_u(0x81)))
    assert exc.value.sqlstate == "P0001"


def test_replace_with_same_id_path_value_is_accepted(oid_conn):
    """A replace carrying the matching id path value is a valid round-trip."""
    fid = _u(0x90)
    _create(oid_conn, _feature(fid=fid))
    assert _replace(oid_conn, fid, _feature(id_field=fid)) is True


# ── Top-level id path ─────────────────────────────────────────────────────────


def test_top_level_id_path_is_projected_from_the_row_id(db, simple_description):
    collection = simple_description["collections"][0]
    collection["fields"].append({"name": "lokalid", "type": "string"})
    collection["id"] = "lokalid"
    dataset = resolve_dataset(DatasetDef.model_validate(simple_description))
    fid = _u(0x21)
    feature = {
        "type": "Feature",
        "geometry": _GEOM,
        "properties": {"identification": {}, "lokalid": fid},
    }
    with _schema_conn(db, build_schema_plan(dataset)) as conn:
        assert _create(conn, feature) == fid
        assert _fetch(conn, fid)["properties"] == feature["properties"]
        columns = conn.execute(
            "select column_name from information_schema.columns "
            "where table_schema = %s and table_name = %s",
            (_DS, _COLL),
        ).fetchall()
        assert "lokalid" not in {name for (name,) in columns}
        schema = conn.execute("select ogc.schema(%s, %s)", (_DS, _COLL)).fetchone()[0]
        assert schema["properties"]["lokalid"] == {
            "type": "string",
            "format": "uuid",
            "x-ogc-role": "id",
        }
        geojson = geojson_feature_schema(schema)["properties"]
        assert geojson["id"] == {"type": "string", "format": "uuid"}
        assert (
            geojson["properties"]["properties"]["lokalid"]
            == (schema["properties"]["lokalid"])
        )
        with pytest.raises(
            psycopg.Error, match="lokalid does not match the feature id"
        ):
            _update(conn, fid, {"properties": {"lokalid": _u(0x22)}})


# ── Two minted features must not collide (proves the old index is gone) ───────────


def test_two_features_without_identifier_both_succeed(oid_conn):
    """Minting two features must not collide; proves the old NULLS NOT DISTINCT index is gone."""
    id1 = _create(oid_conn, _feature())
    id2 = _create(oid_conn, _feature())
    assert id1 != id2


# ── Uniqueness via primary key ──────────────────────────────────────────────────


def test_duplicate_identifier_is_rejected(oid_conn):
    """Uniqueness is preserved by the primary key after the functional index is dropped."""
    fid = _u(0x11)
    _create(oid_conn, _feature(fid=fid))
    with pytest.raises(psycopg.Error) as exc:
        _create(oid_conn, _feature(fid=fid))
    assert exc.value.sqlstate == "P0001"
    assert fid in str(exc.value)


# ── Collection without an id path is unaffected ───────────────────────────────────────


def test_simple_collection_round_trips_declared_fields_without_id_path(
    oid_conn, db, simple_dataset
):
    new_id = _create(oid_conn, _plain_feature(), coll=_PLAIN)
    got = _fetch(oid_conn, new_id, coll=_PLAIN)
    assert got is not None
    assert got["id"] == new_id
    assert got["properties"] == _plain_feature()["properties"]
    columns = oid_conn.execute(
        "select column_name from information_schema.columns "
        "where table_schema = %s and table_name = %s",
        (_DS, _PLAIN),
    ).fetchall()
    assert {name for (name,) in columns} == {"id", "line", "feltØ", "egenskaper"}
    indexes = oid_conn.execute(
        "select indexdef from pg_indexes where schemaname = %s and tablename = %s",
        (_DS, _PLAIN),
    ).fetchall()
    assert any("'verdiÅ'" in definition for (definition,) in indexes)
    updated = oid_conn.execute(
        "select ogc.feature_update(%s, %s, %s, %s)",
        (
            _DS,
            _PLAIN,
            new_id,
            json.dumps({"properties": {"feltØ": "etter"}}),
        ),
    ).fetchone()[0]
    assert updated is True
    expected_properties = {"feltØ": "etter", "egenskaper": {"verdiÅ": 2026}}
    assert _fetch(oid_conn, new_id, coll=_PLAIN)["properties"] == expected_properties
    client = TestClient(
        build_gateway(
            [simple_dataset], PygeoapiProvider(dsn=db), base_url="http://localhost:8000"
        )
    )
    response = client.get(
        f"/datasets/{_DS}/ogc_api/collections/{_PLAIN}/items/{new_id}?f=json"
    )
    assert response.status_code == 200
    assert response.json()["properties"] == expected_properties
