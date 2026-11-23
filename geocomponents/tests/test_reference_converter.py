"""Contract tests for the separate QMS/domain reference converter."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from geocomponents.convert import convert_qms as old_convert_qms
from geocomponents.descriptions.loader import DescriptionError, resolve_dataset
from geocomponents.descriptions.models import DatasetDef, DomainDocument
from geocomponents.reference_converter import convert_qms_reference, main

QMS_FILE = Path(__file__).resolve().parents[2] / "UML-schemas" / "FKBBane_50_qms.json"


@pytest.fixture
def qms():
    return json.loads(QMS_FILE.read_text(encoding="utf-8"))


@pytest.fixture
def domain():
    return {
        "general": {
            "srid": 5973,
            "has_z": True,
            "outward_identifier": "identifikasjon.lokalId",
            "server_managed": {
                "identifikasjon.versjonId": "timestamp_iso",
                "oppdateringsdato": "timestamp_iso",
            },
        }
    }


def _names(fields):
    return {
        (field["name"], *children)
        for field in fields
        for children in (_names(field["fields"]) if "fields" in field else {()})
    } | {(field["name"],) for field in fields}


def test_fkb_bane_preserves_every_declared_name_and_resolves(qms, domain):
    result = yaml.safe_load(convert_qms_reference(qms, domain))
    assert result["name"] == qms["Objektkatalog"]["Kortnavn"] == "FKBBane"
    assert (
        result["title"]
        == qms["Objektkatalog"]["ObjektkatalogFullstendigNavn"]
        == "FKB-Bane"
    )
    assert result["description"] == "FKB-Bane 5.0"
    assert [coll["name"] for coll in result["collections"]] == [
        ft["Name"] for ft in qms["FeatureTypes"]
    ]
    for ft, coll in zip(qms["FeatureTypes"], result["collections"], strict=True):
        assert _names(coll["fields"]) == _names(
            [
                {
                    "name": field["Name"],
                    "fields": [
                        {"name": child["Name"]}
                        for child in field.get("AttributeTypes", [])
                    ],
                }
                for field in ft["AttributeTypes"]
            ]
        )
        assert coll["outward_identifier"] == "identifikasjon.lokalId"
        assert coll["server_managed"] == domain["general"]["server_managed"]
    codelist_names = [item["name"] for item in result["codelists"]]
    assert len(codelist_names) == len(set(codelist_names))
    assert "Høydereferanse" in codelist_names
    dataset = DatasetDef.model_validate(result)
    assert len(resolve_dataset(dataset).collections) == 2
    assert domain["general"]["server_managed"]["oppdateringsdato"] == "timestamp_iso"


def test_collection_can_add_distinct_server_managed_path(qms, domain):
    domain["general"]["server_managed"].pop("oppdateringsdato")
    domain["collections"] = {
        "Spormidt": {"server_managed": {"oppdateringsdato": "timestamp_iso"}}
    }
    result = yaml.safe_load(convert_qms_reference(qms, domain))
    assert "oppdateringsdato" not in result["collections"][0]["server_managed"]
    assert result["collections"][1]["server_managed"]["oppdateringsdato"] == (
        "timestamp_iso"
    )


def test_collection_outward_identifier_when_general_is_absent(qms, domain):
    domain["general"].pop("outward_identifier")
    domain["collections"] = {
        "Spormidt": {"outward_identifier": "identifikasjon.lokalId"}
    }
    result = yaml.safe_load(convert_qms_reference(qms, domain))
    assert "outward_identifier" not in result["collections"][0]
    assert result["collections"][1]["outward_identifier"] == ("identifikasjon.lokalId")


def test_general_outward_identifier_forbids_any_collection_declaration(qms, domain):
    domain["collections"] = {
        "Spormidt": {"outward_identifier": "identifikasjon.lokalId"}
    }
    with pytest.raises(ValueError, match="outward_identifier conflicts"):
        DomainDocument.model_validate(domain)
    with pytest.raises(ValueError, match="outward_identifier conflicts"):
        convert_qms_reference(qms, domain)


def test_general_server_managed_forbids_same_collection_path(qms, domain):
    domain["collections"] = {
        "Spormidt": {"server_managed": {"identifikasjon.versjonId": "timestamp_iso"}}
    }
    with pytest.raises(ValueError, match=r"also declared in domain\.general"):
        DomainDocument.model_validate(domain)
    with pytest.raises(ValueError, match=r"also declared in domain\.general"):
        convert_qms_reference(qms, domain)


def test_general_path_must_exist_in_every_collection(qms, domain):
    qms["FeatureTypes"][1]["AttributeTypes"] = [
        field
        for field in qms["FeatureTypes"][1]["AttributeTypes"]
        if field["Name"] != "identifikasjon"
    ]
    with pytest.raises(DescriptionError, match=r"Spormidt.*identifikasjon"):
        convert_qms_reference(qms, domain)


def test_domain_paths_match_exact_uml_case(qms, domain):
    domain["general"]["outward_identifier"] = "identifikasjon.lokalid"
    with pytest.raises(DescriptionError, match="lokalid"):
        convert_qms_reference(qms, domain)


def test_domain_paths_support_arbitrarily_nested_fields(qms, domain):
    for feature in qms["FeatureTypes"]:
        identifier = next(
            field
            for field in feature["AttributeTypes"]
            if field["Name"] == "identifikasjon"
        )
        identifier["AttributeTypes"].append(
            {
                "Name": "deep",
                "Type": "Struct",
                "AttributeTypes": [{"Name": "target", "Type": "String"}],
            }
        )
    domain["general"]["outward_identifier"] = "identifikasjon.deep.target"
    result = yaml.safe_load(convert_qms_reference(qms, domain))
    assert all(
        collection["outward_identifier"] == "identifikasjon.deep.target"
        for collection in result["collections"]
    )


def test_domain_paths_are_legal_names_before_field_resolution(qms, domain):
    domain["general"]["outward_identifier"] = "identifikasjon.lokal-Id"
    with pytest.raises(ValidationError) as error:
        convert_qms_reference(qms, domain)
    assert error.value.errors()[0]["loc"] == ("general", "outward_identifier")


def test_domain_server_managed_paths_are_legal_names(qms, domain):
    domain["general"]["server_managed"]["identifikasjon.versjon-Id"] = "timestamp_iso"
    with pytest.raises(ValidationError) as error:
        convert_qms_reference(qms, domain)
    assert "server_managed" in str(error.value)


@pytest.mark.parametrize("required_setting", ["srid", "has_z"])
def test_domain_requires_geometry_settings(qms, domain, required_setting):
    domain["general"].pop(required_setting)
    with pytest.raises(ValueError, match=required_setting):
        convert_qms_reference(qms, domain)


@pytest.mark.parametrize(
    ("setting", "value"),
    [("srid", True), ("srid", "5973"), ("has_z", 1), ("has_z", "true")],
)
def test_domain_geometry_settings_are_strict(qms, domain, setting, value):
    domain["general"][setting] = value
    with pytest.raises(ValidationError) as error:
        convert_qms_reference(qms, domain)
    assert error.value.errors()[0]["loc"] == ("general", setting)


def test_domain_rejects_unknown_settings(qms, domain):
    domain["general"]["typo"] = True
    with pytest.raises(ValidationError) as error:
        convert_qms_reference(qms, domain)
    assert error.value.errors()[0]["loc"] == ("general", "typo")
    assert error.value.errors()[0]["type"] == "extra_forbidden"


def test_domain_collection_keys_cannot_differ_only_in_case(qms, domain):
    domain["collections"] = {"Spormidt": {}, "spormidt": {}}
    with pytest.raises(ValueError, match="conflict"):
        convert_qms_reference(qms, domain)


def test_unknown_collection_setting_is_rejected(qms, domain):
    domain["collections"] = {"spormidt": {}}
    with pytest.raises(ValueError, match="unknown collection"):
        convert_qms_reference(qms, domain)


def test_invalid_qms_name_is_not_normalized(qms, domain):
    qms["FeatureTypes"][0]["Name"] = "Invalid-Name"
    with pytest.raises(ValidationError, match="name must start"):
        convert_qms_reference(qms, domain)


def test_invalid_qms_short_name_is_not_normalized(qms, domain):
    qms["Objektkatalog"]["Kortnavn"] = "FKB-Bane"
    with pytest.raises(ValidationError, match="name must start"):
        convert_qms_reference(qms, domain)


def test_qms_casefold_collision_fails(qms, domain):
    duplicate = deepcopy(qms["FeatureTypes"][0])
    duplicate["Name"] = "jernbaneplattformkant"
    qms["FeatureTypes"].append(duplicate)
    with pytest.raises(ValidationError, match="conflict"):
        convert_qms_reference(qms, domain)


def test_nested_qms_casefold_collision_fails(qms, domain):
    identifier = next(
        field
        for field in qms["FeatureTypes"][0]["AttributeTypes"]
        if field["Name"] == "identifikasjon"
    )
    identifier["AttributeTypes"].append({"Name": "lokalid", "Type": "String"})
    with pytest.raises(ValidationError, match="nested fields: names"):
        convert_qms_reference(qms, domain)


def test_invalid_domain_server_managed_token_fails(qms, domain):
    domain["general"]["server_managed"]["oppdateringsdato"] = "unknown"
    with pytest.raises(ValidationError, match="server_managed has invalid token"):
        convert_qms_reference(qms, domain)


def test_unsupported_qms_attribute_fails_with_location(qms, domain):
    qms["FeatureTypes"][0]["AttributeTypes"].append(
        {"Name": "unsupportedField", "Type": "Unsupported"}
    )
    with pytest.raises(ValueError, match=r"Jernbaneplattformkant.*unsupportedField"):
        convert_qms_reference(qms, domain)


def test_unsupported_qms_geometry_fails_with_location(qms, domain):
    qms["FeatureTypes"][0]["GeometryTypes"][0]["Type"] = "GM_Unsupported"
    with pytest.raises(ValueError, match=r"Jernbaneplattformkant.*GM_Unsupported"):
        convert_qms_reference(qms, domain)


def test_missing_feature_types_raises_source_key_error(qms, domain):
    qms.pop("FeatureTypes")
    with pytest.raises(KeyError, match="FeatureTypes"):
        convert_qms_reference(qms, domain)


def test_unusable_qms_multiplicity_raises_naturally(qms, domain):
    qms["FeatureTypes"][0]["AttributeTypes"][0]["MultiplicityMin"] = "1"
    with pytest.raises(TypeError, match="not supported"):
        convert_qms_reference(qms, domain)


def test_cli_writes_only_validated_output(qms, domain, tmp_path, monkeypatch):
    uml_file = tmp_path / "uml.json"
    domain_file = tmp_path / "domain.yaml"
    output_file = tmp_path / "description.yaml"
    uml_file.write_text(json.dumps(qms), encoding="utf-8")
    domain_file.write_text(yaml.safe_dump(domain), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "reference_converter",
            "--uml",
            str(uml_file),
            "--domain",
            str(domain_file),
            "--output",
            str(output_file),
        ],
    )
    main()
    output = yaml.safe_load(output_file.read_text(encoding="utf-8"))
    assert output["name"] == "FKBBane"
    assert output["collections"][0]["name"] == "Jernbaneplattformkant"
    domain["general"]["outward_identifier"] = "identifikasjon.unknown"
    domain_file.write_text(yaml.safe_dump(domain), encoding="utf-8")
    output_file.unlink()
    with pytest.raises(DescriptionError, match="unknown"):
        main()
    assert not output_file.exists()


def test_legacy_converter_remains_unchanged(qms):
    result = yaml.safe_load(old_convert_qms(qms, "fkb_bane", 5973, True))
    assert result["collections"][0]["name"] == "jernbaneplattformkant"
