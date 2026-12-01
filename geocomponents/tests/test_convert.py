"""Pre-code and post-code suspect tests for the QMS converter."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from geocomponents.convert import (
    _normalize_domain,
    _safe_id,
    _validate_domain,
    combine_uml_and_domain,
    parse_qms,
)
from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef

FKB_BANE_QMS_FILE = Path(__file__).resolve().parents[0] / "data" / "FKBBane_50_qms.json"
FKB_BANE_PARSED_QMS = (
    Path(__file__).resolve().parents[0] / "data" / "parsed_qms_fkb_bane.yaml"
)
FKB_BANE_DOMAIN_FILE = (
    Path(__file__).resolve().parents[0] / "data" / "domain_fkb_bane.yaml"
)
TEST_DOMAIN_FILE = Path(__file__).resolve().parents[0] / "data" / "test_domain.yaml"
FKB_BANE_DATASET_FILE = (
    Path(__file__).resolve().parents[0] / "data" / "dataset_fkb_bane.yaml"
)


@pytest.fixture(scope="module")
def qms_data():
    return json.loads(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def converted():
    return yaml.safe_load(FKB_BANE_PARSED_QMS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dataset():
    return yaml.safe_load(FKB_BANE_DATASET_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="function")
def test_domain():
    return yaml.safe_load(TEST_DOMAIN_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="function")
def fkb_bane_domain():
    return yaml.safe_load(FKB_BANE_DOMAIN_FILE.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# Collection structure
# --------------------------------------------------------------------------


def test_convert_produces_two_collections(converted):
    """Pre-code suspect: FKB-Bane has two FeatureTypes — output must have two
    collections with the expected transliterated names."""
    assert len(converted["collections"]) == 2
    names = {c["name"] for c in converted["collections"]}
    assert "jernbaneplattformkant" in names
    assert "spormidt" in names


# --------------------------------------------------------------------------
# UML Generation
# --------------------------------------------------------------------------


def test_parse_qms_produces_expected_structure(converted):
    qms_data = yaml.safe_load(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))
    actual = parse_qms(qms_data, _safe_id)
    assert actual == converted


# --------------------------------------------------------------------------
# CodeList handling
# --------------------------------------------------------------------------


def test_medium_field_uses_dataset_codelist_with_correct_values(converted):
    """Pre-code suspect: a CodeList attribute must reference a named dataset-level
    codelist, and that codelist must carry the code values from DefaultAttributeTypes."""
    coll = next(
        c for c in converted["collections"] if c["name"] == "jernbaneplattformkant"
    )
    medium_fld = next(f for f in coll["fields"] if f["name"] == "medium")
    assert "codelist" in medium_fld
    cl_name = medium_fld["codelist"]
    cl = next((c for c in converted["codelists"] if c["name"] == cl_name), None)
    assert cl is not None
    codes = {v["code"] for v in cl["values"]}
    assert "T" in codes  # På terrenget value


def test_shared_codelist_not_duplicated(converted):
    """Post-code suspect: datafangstmetode appears in both top-level and as a
    Struct sub-field (via datafangstmetodeHøyde with same TypeName) — must
    produce only one codelist with that name, not two."""
    names = [c["name"] for c in converted["codelists"]]
    assert len(names) == len(set(names)), "duplicate codelist names found"


# --------------------------------------------------------------------------
# Domain validation and normalization
# --------------------------------------------------------------------------


def test_reject_domain_without_general(test_domain):
    del test_domain["general"]
    with pytest.raises(ValueError, match="general\n  Field required"):
        _validate_domain(test_domain)


def test_reject_duplicate_server_managed_fields(test_domain):
    test_domain["general"]["server_managed"]["metadata.versjon"] = (
        "irrelevant_dummy_value"
    )
    with pytest.raises(
        ValueError,
        match=re.escape(
            "domain general server_managed has key 'metadata.versjon', but collection 'linjeobjekt' also has server_managed for the same key."
        ),
    ):
        _validate_domain(test_domain)


def test_reject_outward_identifier_in_general_and_collections(test_domain):
    test_domain["general"]["outward_identifier"] = "irrelevant_dummy_value"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "domain general outward_identifier is set, but collection 'linjeobjekt' also has an outward_identifier."
        ),
    ):
        _validate_domain(test_domain)


def test_reject_case_sensetive_conflics(test_domain):
    test_domain["general"]["server_managed"]["Metadata.Versjon"] = "timestamp_iso"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "domain general server_managed has key 'metadata.versjon', but collection 'linjeobjekt' also has server_managed for the same key."
        ),
    ):
        _validate_domain(test_domain)


def test_domain_identifier_normalization(test_domain):
    test_domain["collections"]["linjeobjekt"]["outward_identifier"] = (
        "iDeNtIfIkAsJoN.ID"
    )
    normalized_domain = _normalize_domain(test_domain, _safe_id)
    assert (
        normalized_domain["collections"]["linjeobjekt"]["outward_identifier"]
        == "identifikasjon.id"
    )


def test_domain_server_managed_normalization(test_domain):
    test_domain["general"]["server_managed"]["UnNormalized.Key"] = (
        "irrelevant_dummy_value"
    )
    normalized_domain = _normalize_domain(test_domain, _safe_id)
    assert (
        normalized_domain["general"]["server_managed"].get("UnNormalized.Key") is None
    )
    assert (
        normalized_domain["general"]["server_managed"].get("unnormalized.key")
        is not None
    )


# --------------------------------------------------------------------------
# Full dataset validation
# --------------------------------------------------------------------------


def test_convert_output_validates_as_geocomponents_dataset(qms_data):
    """Pre-code suspect (integration): the YAML must parse and resolve without
    error through the full description pipeline."""

    parsed_qms = parse_qms(qms_data, _safe_id)

    print(parsed_qms)

    dataset_dict = combine_uml_and_domain(
        parsed_qms, yaml.safe_load(FKB_BANE_DOMAIN_FILE.read_text(encoding="utf-8"))
    )
    dataset = DatasetDef.model_validate(dataset_dict)
    resolved = resolve_dataset(dataset)
    assert len(resolved.collections) == 2


def test_uml_and_domain_combination(dataset, converted, fkb_bane_domain):
    actual = combine_uml_and_domain(converted, fkb_bane_domain)
    assert actual == dataset


def test_domain_collections_missing_from_uml(converted, fkb_bane_domain):
    fkb_bane_domain["collections"] = {
        "missing_collection": {"server_managed": {"oppdateringsdato": "timestamp_iso"}}
    }

    with pytest.raises(
        ValueError,
        match=re.escape(
            "Some domain collections do not exist in the UML: ['missing_collection']"
        ),
    ):
        combine_uml_and_domain(converted, fkb_bane_domain)


def test_invalid_qms_name(fkb_bane_domain):
    qms_data = json.loads(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))
    qms_data["Objektkatalog"]["Kortnavn"] = "iñváliþ naμε"
    dataset = combine_uml_and_domain(parse_qms(qms_data, _safe_id), fkb_bane_domain)
    print(dataset["name"])
    with pytest.raises(
        ValueError,
        match="name must start with a letter or underscore, contain only ASCII letters, digits, underscores or æøå, and fit in 40 UTF-8 bytes",
    ):
        DatasetDef.model_validate(dataset)
