"""Pre-code and post-code suspect tests for the QMS converter."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from geocomponents.convert import (
    combine_uml_and_domain,
    parse_qms,
)
from geocomponents.descriptions.models import DomainDef, ParsedUML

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


@pytest.fixture(scope="function")
def fkb_bane_qms_data():
    return json.loads(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fkb_bane_parsed_qms():
    return ParsedUML(**yaml.safe_load(FKB_BANE_PARSED_QMS.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def fkb_bane_dataset():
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


def test_convert_produces_two_collections(fkb_bane_parsed_qms):
    """Pre-code suspect: FKB-Bane has two FeatureTypes — output must have two
    collections with the expected transliterated names."""
    assert len(fkb_bane_parsed_qms.collections) == 2
    names = {c["name"] for c in fkb_bane_parsed_qms.collections}
    assert "Jernbaneplattformkant" in names
    assert "Spormidt" in names


def test_convert_declares_srid_once_for_the_dataset(fkb_bane_dataset):
    assert fkb_bane_dataset["srid"] == 5973
    assert all(
        "srid" not in coll["geometry"] for coll in fkb_bane_dataset["collections"]
    )


# --------------------------------------------------------------------------
# UML Generation
# --------------------------------------------------------------------------


def test_parse_qms_produces_expected_structure(fkb_bane_parsed_qms):
    fkb_bane_qms_data = json.loads(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))
    actual = parse_qms(fkb_bane_qms_data)
    assert actual == fkb_bane_parsed_qms


def test_reject_unknown_qms_type(fkb_bane_qms_data):
    fkb_bane_qms_data["FeatureTypes"][0]["AttributeTypes"][0]["Type"] = "unknown_type"
    with pytest.raises(ValueError, match="Unknown QMS type: unknown_type"):
        parse_qms(fkb_bane_qms_data)


# --------------------------------------------------------------------------
# CodeList handling
# --------------------------------------------------------------------------


def test_medium_field_uses_dataset_codelist_with_correct_values(fkb_bane_parsed_qms):
    """Pre-code suspect: a CodeList attribute must reference a named dataset-level
    codelist, and that codelist must carry the code values from DefaultAttributeTypes."""
    coll = next(
        c
        for c in fkb_bane_parsed_qms.collections
        if c["name"] == "Jernbaneplattformkant"
    )
    medium_fld = next(f for f in coll["fields"] if f["name"] == "medium")
    assert "codelist" in medium_fld
    cl_name = medium_fld["codelist"]
    cl = next((c for c in fkb_bane_parsed_qms.codelists if c["name"] == cl_name), None)
    assert cl is not None
    codes = {v["code"] for v in cl["values"]}
    assert "T" in codes  # På terrenget value


def test_shared_codelist_not_duplicated(fkb_bane_parsed_qms):
    """Post-code suspect: datafangstmetode appears in both top-level and as a
    Struct sub-field (via datafangstmetodeHøyde with same TypeName) — must
    produce only one codelist with that name, not two."""
    names = [c["name"] for c in fkb_bane_parsed_qms.codelists]
    assert len(names) == len(set(names)), "duplicate codelist names found"


# --------------------------------------------------------------------------
# Domain validation
# --------------------------------------------------------------------------


def test_reject_domain_without_general(test_domain):
    del test_domain["general"]
    with pytest.raises(ValueError, match="general\n  Field required"):
        DomainDef.model_validate(test_domain)


def test_reject_duplicate_server_managed_fields(test_domain):
    test_domain["general"]["server_managed"]["metadata.versjon"] = (
        "irrelevant_dummy_value"
    )
    with pytest.raises(
        ValueError,
        match=re.escape(
            "server_managed in general and collections: names 'metadata.versjon' and 'metadata.versjon' conflict"
        ),
    ):
        DomainDef.model_validate(test_domain)


def test_reject_outward_identifier_in_general_and_collections(test_domain):
    test_domain["general"]["outward_identifier"] = "irrelevant_dummy_value"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "domain general outward_identifier is set, but collection 'linjeobjekt' also has an outward_identifier."
        ),
    ):
        DomainDef.model_validate(test_domain)


def test_reject_case_sensetive_general_and_collection_server_managed_conflict(
    test_domain,
):
    test_domain["general"]["server_managed"]["Metadata.Versjon"] = "timestamp_iso"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "server_managed in general and collections: names 'Metadata.Versjon' and 'metadata.versjon' conflict"
        ),
    ):
        DomainDef.model_validate(test_domain)


def test_reject_case_sensetive_general_server_managed_conflict(test_domain):
    test_domain["general"]["server_managed"]["Metadata.Oppdatert"] = "timestamp_iso"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "domain general server_managed: names 'metadata.oppdatert' and 'Metadata.Oppdatert' conflict"
        ),
    ):
        DomainDef.model_validate(test_domain)


def test_reject_case_sensetive_collection_server_managed_conflict(test_domain):
    test_domain["collections"]["linjeobjekt"]["server_managed"]["Metadata.Versjon"] = (
        "timestamp_iso"
    )
    with pytest.raises(
        ValueError,
        match=re.escape(
            " domain collection server_managed: names 'metadata.versjon' and 'Metadata.Versjon' conflict"
        ),
    ):
        DomainDef.model_validate(test_domain)


# --------------------------------------------------------------------------
# Full dataset validation
# --------------------------------------------------------------------------


def test_uml_and_domain_combination(
    fkb_bane_dataset, fkb_bane_parsed_qms, fkb_bane_domain
):
    actual = combine_uml_and_domain(fkb_bane_parsed_qms, fkb_bane_domain)
    assert actual == fkb_bane_dataset


def test_domain_collections_missing_from_uml(fkb_bane_parsed_qms, fkb_bane_domain):
    fkb_bane_domain["collections"] = {
        "missing_collection": {"server_managed": {"oppdateringsdato": "timestamp_iso"}}
    }

    with pytest.raises(
        ValueError,
        match=re.escape(
            "Some domain collections do not exist in the UML: ['missing_collection']"
        ),
    ):
        combine_uml_and_domain(fkb_bane_parsed_qms, fkb_bane_domain)


def test_invalid_qms_name(fkb_bane_domain):
    fkb_bane_qms_data = json.loads(FKB_BANE_QMS_FILE.read_text(encoding="utf-8"))
    fkb_bane_qms_data["Objektkatalog"]["Kortnavn"] = "iñváliþ naμε"
    with pytest.raises(
        ValueError,
        match="name must start with a letter or underscore, contain only ASCII letters, digits, underscores or æøå, and fit in 40 UTF-8 bytes",
    ):
        combine_uml_and_domain(parse_qms(fkb_bane_qms_data), fkb_bane_domain)


def test_outward_identifier_not_in_collection(fkb_bane_parsed_qms, fkb_bane_domain):
    fkb_bane_domain["general"]["outward_identifier"] = "non_existent_field"
    with pytest.raises(
        ValueError,
        match=re.escape(
            "dataset 'FKBBane' / collection 'Jernbaneplattformkant': outward_identifier path 'non_existent_field' — segment 'non_existent_field' not found"
        ),
    ):
        combine_uml_and_domain(fkb_bane_parsed_qms, fkb_bane_domain)


def test_server_managed_not_in_collection(fkb_bane_parsed_qms, fkb_bane_domain):
    fkb_bane_domain["general"]["server_managed"] = {
        "non_existent_field": "timestamp_iso"
    }
    with pytest.raises(
        ValueError,
        match=re.escape(
            "dataset 'FKBBane' / collection 'Jernbaneplattformkant': server_managed path 'non_existent_field' — segment 'non_existent_field' not found"
        ),
    ):
        combine_uml_and_domain(fkb_bane_parsed_qms, fkb_bane_domain)
