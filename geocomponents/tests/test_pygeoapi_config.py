import importlib

import psycopg.errors
import pytest
from fixtures.description_cache import resolved_dataset
from pygeoapi.process.base import ProcessorExecuteError

from geocomponents.api.db_function_provider import (
    ProviderValidationError,
    _rethrow_pg_raise,
)
from geocomponents.api.pygeoapi_provider import (
    PROVIDER_PATH,
    build_config,
)
from geocomponents.processes.registry import PROCESS_REGISTRY

PUBLIC_URL = "http://example.org/datasets/cadastre/ogc_api"


def _build_config(dataset, public_url):
    schemas = {
        coll.name: {
            "properties": {
                "id": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
                coll.geometry_field: {
                    "format": f"geometry-{coll.geometry_type.lower()}",
                    "x-ogc-role": "primary-geometry",
                },
            }
        }
        for coll in dataset.collections
    }
    return build_config(dataset, public_url, "postgresql://x", schemas)


def _config():
    return _build_config(resolved_dataset("cadastre"), PUBLIC_URL)


def test_resources_are_collections_plus_declared_processes():
    cfg = _config()
    # cadastre declares process 'hello' and has a topology collection 'blocks'.
    assert set(cfg["resources"]) == {"parcels", "buildings", "blocks", "hello"}
    assert cfg["resources"]["hello"]["type"] == "process"


def test_fkb_bane_config_exposes_batch_upsert_process():
    fkb_bane = resolved_dataset("fkb_bane")
    cfg = _build_config(fkb_bane, "http://example.org/datasets/fkb_bane/ogc_api")
    process = cfg["resources"]["upsert-batch"]
    assert process["type"] == "process"
    assert (
        process["processor"]["provider_defs"]["jernbaneplattformkant"]["collection"]
        == "jernbaneplattformkant"
    )


def test_fkb_bane_config_exposes_import_process_shell():
    fkb_bane = resolved_dataset("fkb_bane")
    cfg = _build_config(fkb_bane, "http://example.org/datasets/fkb_bane/ogc_api")

    process = cfg["resources"]["import"]
    assert process["type"] == "process"
    assert process["processor"]["name"] == PROCESS_REGISTRY["import"]
    assert process["processor"]["dataset"] == "fkb_bane"
    assert process["processor"]["dataset_title"] == "FKB-Bane"


def test_bygning_config_exposes_batch_upsert_process():
    bygning = resolved_dataset("bygning")
    cfg = _build_config(bygning, "http://example.org/datasets/bygning/ogc_api")
    process = cfg["resources"]["upsert-batch"]
    assert process["type"] == "process"
    assert sorted(process["processor"]["provider_defs"]) == [
        "bygning",
        "bygning_omrade",
        "bygning_posisjon",
        "bygning_senterlinje",
    ]


def test_import_processor_matches_gcjobs_shell_metadata_and_is_not_executable():
    module_name, _, class_name = PROCESS_REGISTRY["import"].rpartition(".")
    import_module = importlib.import_module(module_name)
    processor_class = getattr(import_module, class_name)
    processor = processor_class(
        {
            "name": PROCESS_REGISTRY["import"],
            "dataset_title": "FKB-Bane",
        }
    )

    assert processor.metadata["id"] == "import"
    assert processor.metadata["title"] == {"en": "Import FKB-Bane"}
    assert processor.metadata["description"] == {
        "en": "Asynchronously import a multipart upload into the FKB-Bane dataset."
    }
    assert processor.metadata["jobControlOptions"] == ["async-execute"]
    assert processor.metadata["outputs"] == {
        "jobID": {
            "title": "Job ID",
            "description": "Identifier of the accepted import job.",
            "schema": {"type": "string"},
        }
    }
    with pytest.raises(
        ProcessorExecuteError,
        match="gcapi routes import execution to gcjobs",
    ):
        processor.execute({})


def test_processes_are_only_the_declared_ones():
    hydro = resolved_dataset("hydro")
    cfg = _build_config(hydro, PUBLIC_URL)
    # hydro declares no processes.
    assert all(r["type"] != "process" for r in cfg["resources"].values())


def test_provider_carries_ogc_identifiers_not_physical_names():
    cfg = _config()
    provider = cfg["resources"]["parcels"]["providers"][0]
    assert provider["name"] == PROVIDER_PATH
    assert provider["dataset"] == "cadastre"
    assert provider["collection"] == "parcels"
    assert provider["editable"] is True
    # The provider config never names a table or a per-collection function.
    blob = repr(provider)
    assert "_parcels_items" not in blob
    assert "from cadastre.parcels" not in blob


def test_editable_reflects_feature_model():
    cfg = _config()
    assert cfg["resources"]["parcels"]["providers"][0]["editable"] is True  # simple
    assert cfg["resources"]["blocks"]["providers"][0]["editable"] is False  # topology


def test_server_url_is_the_mount_url_for_correct_links():
    cfg = _config()
    assert cfg["server"]["url"] == PUBLIC_URL


def test_bygning_config_exposes_editable_multilinestring_collection():
    bygning = resolved_dataset("bygning")
    cfg = _build_config(bygning, "http://example.org/datasets/bygning/ogc_api")
    provider = cfg["resources"]["bygning"]["providers"][0]
    assert provider["editable"] is True
    assert provider["upsert_field"] == "lokalid"
    assert provider["storage_crs"] == "http://www.opengis.net/def/crs/EPSG/0/5972"
    assert provider["crs"] == [
        "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
        "http://www.opengis.net/def/crs/EPSG/0/5972",
    ]
    assert provider["always_xy"] is True


def test_bygning_config_exposes_editable_multipolygon_collection():
    bygning = resolved_dataset("bygning")
    cfg = _build_config(bygning, "http://example.org/datasets/bygning/ogc_api")
    provider = cfg["resources"]["bygning_omrade"]["providers"][0]
    assert provider["editable"] is True
    assert provider["upsert_field"] == "lokalid"
    assert provider["storage_crs"] == "http://www.opengis.net/def/crs/EPSG/0/5972"
    assert provider["crs"] == [
        "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
        "http://www.opengis.net/def/crs/EPSG/0/5972",
    ]
    assert provider["always_xy"] is True


def test_bygning_config_exposes_editable_centerline_collection():
    bygning = resolved_dataset("bygning")
    cfg = _build_config(bygning, "http://example.org/datasets/bygning/ogc_api")
    provider = cfg["resources"]["bygning_senterlinje"]["providers"][0]
    assert provider["editable"] is True
    assert provider["upsert_field"] == "lokalid"
    assert provider["storage_crs"] == "http://www.opengis.net/def/crs/EPSG/0/5972"
    assert provider["crs"] == [
        "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
        "http://www.opengis.net/def/crs/EPSG/0/5972",
    ]
    assert provider["always_xy"] is True


def test_bygning_config_exposes_editable_point_collection():
    bygning = resolved_dataset("bygning")
    cfg = _build_config(bygning, "http://example.org/datasets/bygning/ogc_api")
    provider = cfg["resources"]["bygning_posisjon"]["providers"][0]
    assert provider["editable"] is True
    assert provider["upsert_field"] == "lokalid"
    assert provider["storage_crs"] == "http://www.opengis.net/def/crs/EPSG/0/5972"
    assert provider["crs"] == [
        "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
        "http://www.opengis.net/def/crs/EPSG/0/5972",
    ]
    assert provider["always_xy"] is True


def test_fkb_bane_config_exposes_derived_eksternpeker_upsert_field():
    fkb_bane = resolved_dataset("fkb_bane")
    cfg = _build_config(fkb_bane, "http://example.org/datasets/fkb_bane/ogc_api")
    provider = cfg["resources"]["jernbaneplattformkant"]["providers"][0]
    assert provider["editable"] is True
    assert provider["upsert_field"] == "identifikasjon.lokalid"
    assert provider["storage_crs"] == "http://www.opengis.net/def/crs/EPSG/0/5973"


def test_wgs84_collections_keep_default_crs_behaviour():
    cfg = _config()
    provider = cfg["resources"]["parcels"]["providers"][0]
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
