"""One easily-explainable end-to-end happy path.

Description -> schema -> serve (gateway) -> HTTP CRUD roundtrip. If any seam is
broken, these readable tests fail.

The module applies the simple fixture with a ``status`` codelist and
server-managed ``identification.version`` and ``updated`` on ``with_id``.
"""

from __future__ import annotations

import json
import uuid
from http import HTTPStatus
from urllib.parse import quote

import psycopg
import pytest
from conftest import _schema_conn
from fixtures.collection_cases import PLAIN, SIMPLE_DATASET, WITH_ID
from fixtures.features import GEOM
from fixtures.schema_examples import schema_example_description
from fixtures.simple_description import expected_simple_description
from starlette.testclient import TestClient

from geocomponents.api.pygeoapi_provider import PygeoapiProvider
from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.gateway.mounter import build_gateway
from geocomponents.schema.build import build_schema_plan

API = f"/datasets/{SIMPLE_DATASET}/ogc_api"
PLAIN_ITEMS = f"{API}/collections/{quote(PLAIN)}/items"
WITH_ID_ITEMS = f"{API}/collections/{WITH_ID}/items"
GEOJSON = {"content-type": "application/geo+json"}
FEATURE = {
    "type": "Feature",
    "geometry": GEOM["LineString"],
    "properties": {"feltØ": "integration"},
}
# A self-crossing line is not simple, so the database rejects it.
_INVALID_GEOM = {"type": "LineString", "coordinates": [[0, 0], [1, 1], [0, 1], [1, 0]]}


def _description() -> dict:
    description = schema_example_description(expected_simple_description())
    with_id = description["collections"][0]
    with_id["fields"][1]["fields"].append({"name": "version", "type": "string"})
    with_id["fields"].append({"name": "updated", "type": "timestamp", "required": True})
    with_id["server_managed"] = {
        "identification.version": "timestamp_iso",
        "updated": "timestamp_iso",
    }
    return description


@pytest.fixture(scope="module")
def client(db):
    dataset = resolve_dataset(DatasetDef.model_validate(_description()))
    with _schema_conn(db, build_schema_plan(dataset)):
        yield TestClient(
            build_gateway(
                [dataset], PygeoapiProvider(dsn=db), base_url="http://localhost:8000"
            )
        )


def _post(client, url, feature):
    return client.post(url, content=json.dumps(feature), headers=GEOJSON)


def test_description_to_api_crud_roundtrip(client):
    # 1. the dataset is discoverable
    datasets = client.get("/datasets").json()["datasets"]
    assert SIMPLE_DATASET in {d["id"] for d in datasets}

    # 2. create a feature
    r = _post(client, PLAIN_ITEMS, FEATURE)
    assert r.status_code == HTTPStatus.CREATED
    fid = r.headers["Location"].rstrip("/").split("/")[-1]

    # 3. read it back
    assert client.get(f"{PLAIN_ITEMS}/{fid}?f=json").json()["id"] == fid

    # 4. partial update
    client.patch(
        f"{PLAIN_ITEMS}/{fid}",
        content=json.dumps({"properties": {"feltØ": "updated"}}),
        headers=GEOJSON,
    )

    # 5. it appears in the collection with the new value
    feats = client.get(f"{PLAIN_ITEMS}?f=json").json()["features"]
    match = next(f for f in feats if f["id"] == fid)
    assert match["properties"]["feltØ"] == "updated"

    # 6. delete -> gone
    assert client.delete(f"{PLAIN_ITEMS}/{fid}").status_code == HTTPStatus.OK
    assert client.get(f"{PLAIN_ITEMS}/{fid}?f=json").status_code == HTTPStatus.NOT_FOUND


def test_create_with_invalid_codelist_value_returns_422(client):
    """A codelist violation in the write function surfaces as HTTP 422, not 500,
    via the P0001 -> ProviderValidationError path."""
    feature = {
        "type": "Feature",
        "geometry": GEOM["LineString"],
        "properties": {
            "identification": {"namespace": "http://example.com"},
            "status": "not_a_real_status",
        },
    }
    r = _post(client, WITH_ID_ITEMS, feature)
    assert r.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_create_with_invalid_geometry_returns_422(client):
    """A geometry the database rejects surfaces as HTTP 422 via the
    P0001 -> ProviderValidationError path."""
    r = _post(client, PLAIN_ITEMS, {**FEATURE, "geometry": _INVALID_GEOM})
    assert r.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


# --------------------------------------------------------------------------
# id path: strip on write, inject on read
# --------------------------------------------------------------------------


def test_client_uuid_id_path_becomes_row_id_and_version_is_server_managed(client):
    """The client's UUID testid becomes the row id; version is server-managed."""
    testid = str(uuid.uuid4())
    feature = {
        "type": "Feature",
        "geometry": GEOM["LineString"],
        "properties": {
            "identification": {
                "testid": testid,
                "namespace": "http://example.com",
                "version": "client-supplied-version",
            }
        },
    }
    r = _post(client, WITH_ID_ITEMS, feature)
    assert r.status_code == HTTPStatus.CREATED
    fid = r.headers["Location"].rstrip("/").split("/")[-1]

    assert fid == testid

    got = client.get(f"{WITH_ID_ITEMS}/{fid}?f=json").json()
    identification = got["properties"]["identification"]
    assert identification["testid"] == testid  # projected from row id
    assert identification["version"] != "client-supplied-version"  # server timestamp


@pytest.mark.usefixtures("client")
def test_logical_schema_gives_id_path_the_id_role(db):
    with psycopg.connect(db, autocommit=True) as conn:
        schema = conn.execute(
            "select ogc.schema(%s, %s)", (SIMPLE_DATASET, WITH_ID)
        ).fetchone()[0]
    assert schema == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "line": {
                "format": "geometry-linestring",
                "x-ogc-role": "primary-geometry",
            },
            "label": {"type": "string", "maxLength": 4},
            "identification": {
                "type": "object",
                "properties": {
                    "testid": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
                    "namespace": {"type": "string"},
                    "version": {"type": "string", "readOnly": True},
                },
                "additionalProperties": False,
                "required": ["namespace"],
            },
            "status": {"type": "string", "enum": ["active", "retired"]},
            "updated": {"type": "string", "format": "date-time", "readOnly": True},
        },
        "required": ["identification", "line"],
    }


def test_id_path_and_version_are_injected_when_absent(client):
    """When testid and version are absent from the request, testid is injected
    from the row UUID and version from the server clock on read."""
    feature = {
        "type": "Feature",
        "geometry": GEOM["LineString"],
        "properties": {"identification": {"namespace": "http://example.com"}},
    }
    r = _post(client, WITH_ID_ITEMS, feature)
    assert r.status_code == HTTPStatus.CREATED
    fid = r.headers["Location"].rstrip("/").split("/")[-1]

    got = client.get(f"{WITH_ID_ITEMS}/{fid}?f=json").json()
    identification = got["properties"]["identification"]
    assert identification["testid"] == fid  # row UUID injected
    assert "version" in identification  # server timestamp injected
