from dataclasses import replace

import psycopg.errors
import pytest
from fixtures.collection_cases import PLAIN, SIMPLE_DATASET, WITH_ID
from fixtures.description_cache import resolved_dataset

from geocomponents.api.db_function_provider import (
    ProviderValidationError,
    _rethrow_pg_raise,
)
from geocomponents.api.pygeoapi_provider import (
    PROVIDER_PATH,
    build_config,
)

PUBLIC_URL = f"http://example.org/datasets/{SIMPLE_DATASET}/ogc_api"


def _build_config(dataset, public_url):
    schemas = {
        coll.name: {
            "properties": {
                "id": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
                coll.primary_geometry: {
                    "format": "geometry-"
                    + coll.geometry(coll.primary_geometry).geometry_type.lower(),
                    "x-ogc-role": "primary-geometry",
                },
            }
        }
        for coll in dataset.collections
    }
    return build_config(dataset, public_url, "postgresql://x", schemas)


def _simple_dataset():
    return replace(resolved_dataset(SIMPLE_DATASET), processes=("hello",))


def _config():
    return _build_config(_simple_dataset(), PUBLIC_URL)


def test_resources_are_collections_plus_declared_processes():
    cfg = _config()
    assert set(cfg["resources"]) == {WITH_ID, PLAIN, "multi_geometry", "hello"}
    assert cfg["resources"]["hello"]["type"] == "process"


def test_processes_are_only_the_declared_ones():
    cfg = _build_config(replace(_simple_dataset(), processes=()), PUBLIC_URL)
    assert all(r["type"] != "process" for r in cfg["resources"].values())


def test_provider_carries_ogc_identifiers_not_physical_names():
    cfg = _config()
    provider = cfg["resources"][PLAIN]["providers"][0]
    assert provider["name"] == PROVIDER_PATH
    assert provider["dataset"] == SIMPLE_DATASET
    assert provider["collection"] == PLAIN
    assert provider["editable"] is True
    # The provider config never names a table or a per-collection function.
    blob = repr(provider)
    assert f"_{PLAIN}_items" not in blob
    assert f"{SIMPLE_DATASET}.{PLAIN}" not in blob


def test_editable_reflects_feature_model():
    simple = _config()["resources"][PLAIN]["providers"][0]
    topology = _build_config(resolved_dataset("topology"), PUBLIC_URL)["resources"][
        "NotatÅ"
    ]["providers"][0]
    assert (simple["editable"], topology["editable"]) == (True, False)


def test_server_url_is_the_mount_url_for_correct_links():
    cfg = _config()
    assert cfg["server"]["url"] == PUBLIC_URL


def test_projected_storage_crs_is_advertised_next_to_crs84():
    cfg = _build_config(replace(_simple_dataset(), srid=25832), PUBLIC_URL)
    provider = cfg["resources"][PLAIN]["providers"][0]
    assert {key: provider[key] for key in ("storage_crs", "crs", "always_xy")} == {
        "storage_crs": "http://www.opengis.net/def/crs/EPSG/0/25832",
        "crs": [
            "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
            "http://www.opengis.net/def/crs/EPSG/0/25832",
        ],
        "always_xy": True,
    }


def test_wgs84_collections_keep_default_crs_behaviour():
    cfg = _config()
    provider = cfg["resources"][PLAIN]["providers"][0]
    assert "storage_crs" not in provider
    assert "crs" not in provider
    assert "always_xy" not in provider


# --------------------------------------------------------------------------
# ProviderValidationError + _rethrow_pg_raise (Commit 7)
# --------------------------------------------------------------------------


def test_provider_validation_error_maps_to_422():
    """Pre-code suspect: ProviderValidationError must carry HTTP 422 so pygeoapi
    returns Unprocessable Content, not 500, for DB validation rejections."""
    from http import HTTPStatus

    assert ProviderValidationError().http_status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_rethrow_pg_raise_converts_p0001_to_validation_error():
    """Pre-code suspect: RaiseException (P0001) must be caught and re-raised as
    ProviderValidationError — the gateway contract for validation failures."""
    with pytest.raises(ProviderValidationError), _rethrow_pg_raise():
        raise psycopg.errors.RaiseException()


def test_rethrow_pg_raise_reraises_unknown_sqlstate_unchanged():
    """Pre-code suspect: a RaiseException with a non-P0001 sqlstate must pass
    through — the handler must not swallow unexpected DB errors."""

    class _OtherRaise(psycopg.errors.RaiseException):
        sqlstate = "P9999"

    with pytest.raises(_OtherRaise), _rethrow_pg_raise():
        raise _OtherRaise()
