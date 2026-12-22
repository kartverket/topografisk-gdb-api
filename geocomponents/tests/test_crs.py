"""Coordinates are read and written in the CRS the client names.

Responses use the ``crs`` query parameter and request bodies use the
``Content-Crs`` header; both default to CRS84 (OGC API Features Part 4
Req 40-42). The simple fixture is stored in EPSG:25832 here.
"""

from __future__ import annotations

import json
from http import HTTPStatus

import pyproj
import pytest
from conftest import _schema_conn
from fixtures.simple_description import expected_simple_description
from pytest import approx
from starlette.testclient import TestClient

from geocomponents.api.pygeoapi_provider import PygeoapiProvider
from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.gateway.mounter import build_gateway
from geocomponents.schema.build import build_schema_plan

ITEMS = "/datasets/EksempelDatasett/ogc_api/collections/with_id/items"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
STORAGE_CRS = "http://www.opengis.net/def/crs/EPSG/0/25832"

# The same line in both CRSs; pyproj gives the expected storage coordinates.
TO_STORAGE = pyproj.Transformer.from_crs(4326, 25832, always_xy=True)
CRS84_LINE = [[10.0, 60.0], [10.002, 60.0]]
STORAGE_LINE = [list(TO_STORAGE.transform(lon, lat)) for lon, lat in CRS84_LINE]


def in_crs84(line):
    return {"type": "LineString", "coordinates": [approx(p, abs=1e-8) for p in line]}


def in_storage_crs(line):
    return {"type": "LineString", "coordinates": [approx(p, abs=1e-3) for p in line]}


@pytest.fixture(scope="module")
def client(db):
    description = expected_simple_description()
    description["srid"] = 25832
    dataset = resolve_dataset(DatasetDef.model_validate(description))
    with _schema_conn(db, build_schema_plan(dataset)):
        yield TestClient(
            build_gateway(
                [dataset], PygeoapiProvider(dsn=db), base_url="http://localhost:8000"
            )
        )


def _feature(line) -> str:
    return json.dumps(
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": line},
            "properties": {"identification": {}},
        }
    )


def _headers(content_crs: str | None = None) -> dict[str, str]:
    headers = {"content-type": "application/geo+json"}
    if content_crs is not None:
        headers["content-crs"] = f"<{content_crs}>"
    return headers


def _create(client, line, content_crs=None) -> str:
    response = client.post(ITEMS, content=_feature(line), headers=_headers(content_crs))
    assert response.status_code == HTTPStatus.CREATED
    return response.headers["Location"].rsplit("/", 1)[-1]


def _geometry(client, fid: str, crs: str = CRS84) -> dict:
    return client.get(f"{ITEMS}/{fid}?f=json&crs={crs}").json()["geometry"]


def test_body_without_content_crs_is_crs84(client):
    fid = _create(client, CRS84_LINE)

    assert _geometry(client, fid, crs=STORAGE_CRS) == in_storage_crs(STORAGE_LINE)


def test_body_with_content_crs_is_read_in_that_crs(client):
    fid = _create(client, STORAGE_LINE, content_crs=STORAGE_CRS)

    assert _geometry(client, fid) == in_crs84(CRS84_LINE)


def test_response_defaults_to_crs84(client):
    fid = _create(client, CRS84_LINE)

    response = client.get(f"{ITEMS}/{fid}?f=json")

    assert response.headers["Content-Crs"] == f"<{CRS84}>"
    assert response.json()["geometry"] == in_crs84(CRS84_LINE)


def test_items_are_returned_in_the_requested_crs(client):
    fid = _create(client, CRS84_LINE)

    features = client.get(f"{ITEMS}?f=json&limit=1000&crs={STORAGE_CRS}").json()
    feature = next(f for f in features["features"] if f["id"] == fid)

    assert feature["geometry"] == in_storage_crs(STORAGE_LINE)


def test_put_and_patch_read_their_content_crs(client):
    fid = _create(client, CRS84_LINE)
    reversed_storage_line = STORAGE_LINE[::-1]

    put = client.put(
        f"{ITEMS}/{fid}",
        content=_feature(reversed_storage_line),
        headers=_headers(STORAGE_CRS),
    )
    assert put.status_code == HTTPStatus.NO_CONTENT
    assert _geometry(client, fid) == in_crs84(CRS84_LINE[::-1])

    patch = client.patch(
        f"{ITEMS}/{fid}",
        content=json.dumps(
            {"geometry": {"type": "LineString", "coordinates": CRS84_LINE}}
        ),
        headers=_headers(),
    )
    assert patch.status_code == HTTPStatus.NO_CONTENT
    assert _geometry(client, fid, crs=STORAGE_CRS) == in_storage_crs(STORAGE_LINE)


def test_unsupported_content_crs_is_rejected(client):
    response = client.post(
        ITEMS,
        content=_feature(CRS84_LINE),
        headers=_headers("http://www.opengis.net/def/crs/EPSG/0/3857"),
    )

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["code"] == "InvalidParameterValue"


def test_storage_coordinates_without_content_crs_are_rejected(client):
    response = client.post(ITEMS, content=_feature(STORAGE_LINE), headers=_headers())

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "NoApplicableCode",
        "description": "geometry coordinates are not valid in EPSG:4326",
    }


def _to_storage(points):
    return [approx(list(TO_STORAGE.transform(*p)), abs=1e-3) for p in points]


def test_every_geometry_of_a_collection_is_reprojected(client):
    items = "/datasets/EksempelDatasett/ogc_api/collections/multi_geometry/items"
    ring = [[10.0, 60.0], [10.002, 60.0], [10.0, 60.001], [10.0, 60.0]]
    position = [10.001, 60.0005]
    feature = {
        "type": "Feature",
        "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]},
        "properties": {
            "line": {"type": "MultiLineString", "coordinates": [CRS84_LINE]},
            "position": {"type": "Point", "coordinates": position},
        },
    }
    response = client.post(items, content=json.dumps(feature), headers=_headers())
    assert response.status_code == HTTPStatus.CREATED
    fid = response.headers["Location"].rsplit("/", 1)[-1]

    stored = client.get(f"{items}/{fid}?f=json&crs={STORAGE_CRS}").json()

    assert (
        stored["geometry"],
        stored["properties"]["line"],
        stored["properties"]["position"],
    ) == (
        {"type": "MultiPolygon", "coordinates": [[_to_storage(ring)]]},
        {"type": "MultiLineString", "coordinates": [_to_storage(CRS84_LINE)]},
        {"type": "Point", "coordinates": _to_storage([position])[0]},
    )
