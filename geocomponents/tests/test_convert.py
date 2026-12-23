"""QMS and domain conversion against a small verifiable export and real datasets."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from geocomponents.convert import _cli_main, convert_qms, parse_qms_json
from geocomponents.descriptions.factory import UMLGeometry, build_dataset_description
from geocomponents.descriptions.loader import DescriptionError, resolve_dataset
from geocomponents.descriptions.models import DatasetDef, DomainDef, RelationshipDef

ROOT = Path(__file__).resolve().parents[2]
QMS_TILTAK_STRIPPED = json.loads(
    (Path(__file__).parent / "fixtures" / "qms_tiltak_stripped.json").read_text(
        encoding="utf-8"
    )
)


@pytest.fixture
def qms_tiltak():
    return deepcopy(QMS_TILTAK_STRIPPED)


@pytest.fixture
def domain_tiltak():
    return {
        "general": {
            "srid": 5973,
            "has_z": True,
            "id": "identifikasjon.lokalId",
            "server_managed": {"oppdateringsdato": "timestamp_iso"},
        },
        "collections": {"BygningTiltak": {"primary_geometry": "område"}},
    }


def test_parse_qms_preserves_types_names_and_relationships(qms_tiltak):
    parsed_tiltak = parse_qms_json(qms_tiltak)

    assert (parsed_tiltak.name, parsed_tiltak.title, parsed_tiltak.description) == (
        "FKBTiltak",
        "FKB-Tiltak",
        "FKB-Tiltak 5.1",
    )
    building, border = parsed_tiltak.collections
    assert (building.name, building.title, building.description) == (
        "BygningTiltak",
        "BygningTiltak",
        "Bygningstiltak",
    )
    assert building.geometries == [
        UMLGeometry(name="område", type="Polygon", required=False),
        UMLGeometry(name="posisjon", type="Point", required=False),
    ]
    assert border.geometries == [
        UMLGeometry(name="grense", type="LineString", required=True)
    ]
    identifier = building.fields[0]
    assert (identifier.name, identifier.type, identifier.required) == (
        "identifikasjon",
        "object",
        True,
    )
    assert [(field.name, field.type) for field in identifier.fields] == [
        ("lokalId", "string"),
        ("versjonId", "string"),
    ]
    assert building.fields[1].codelist == "Tiltakstype"
    assert [value.code for value in parsed_tiltak.codelists[0].values] == ["N", "E"]
    assert building.relationships == [
        RelationshipDef(property="beskriverTakform", target="BygningKnekklinje")
    ]


def test_multi_geometry_domain_choice_resolves(qms_tiltak, domain_tiltak):
    output = yaml.safe_load(convert_qms(qms_tiltak, domain_tiltak))
    dataset = resolve_dataset(DatasetDef.model_validate(output))

    building, border = dataset.collections
    assert (dataset.name, dataset.srid) == ("FKBTiltak", 5973)
    assert building.primary_geometry == "område"
    assert [
        (geo.name, geo.geometry_type, geo.has_z, geo.required)
        for geo in building.geometries
    ] == [
        ("område", "Polygon", True, False),
        ("posisjon", "Point", True, False),
    ]
    assert border.primary_geometry == "grense"
    assert border.id_path == ("identifikasjon", "lokalId")
    assert building.relationships[0].target == "BygningKnekklinje"
    assert building.server_managed_paths == {"oppdateringsdato": "timestamp_iso"}


@pytest.mark.parametrize(
    ("source", "domain_file", "expected_name", "expected_count"),
    [
        ("FKBBane_50_qms.json", "fkb_bane.yaml", "FKBBane", 2),
        ("Tiltak_51_qms.json", "tiltak.yaml", "FKBTiltak", 4),
    ],
)
def test_committed_domain_converts_real_export(
    source, domain_file, expected_name, expected_count
):
    qms = json.loads((ROOT / "models" / "uml" / source).read_text(encoding="utf-8"))
    domain = yaml.safe_load(
        (ROOT / "models" / "example-domain" / domain_file).read_text(encoding="utf-8")
    )
    result = yaml.safe_load(convert_qms(qms, domain))
    resolved = resolve_dataset(DatasetDef.model_validate(result))

    assert resolved.name == expected_name
    assert len(resolved.collections) == expected_count
    assert all(
        coll.id_path == ("identifikasjon", "lokalId") for coll in resolved.collections
    )
    if source.startswith("Tiltak"):
        assert [geo.name for geo in resolved.collections[0].geometries] == [
            "område",
            "posisjon",
        ]
        assert resolved.collections[0].primary_geometry == "område"
        assert resolved.collections[0].relationships[0].property == "beskriverTakform"
    else:
        assert resolved.collections[0].name == "Jernbaneplattformkant"
        assert resolved.collections[0].geometries[0].geometry_type == "LineString"


def test_multi_geometry_requires_domain_primary(qms_tiltak, domain_tiltak):
    domain_tiltak["collections"].clear()
    with pytest.raises(ValidationError, match="must name its primary_geometry"):
        convert_qms(qms_tiltak, domain_tiltak)


def test_primary_geometry_must_name_a_geometry(qms_tiltak, domain_tiltak):
    domain_tiltak["collections"]["BygningTiltak"]["primary_geometry"] = "missing"
    with pytest.raises(
        ValidationError, match="primary_geometry 'missing' does not exist"
    ):
        convert_qms(qms_tiltak, domain_tiltak)


def test_domain_can_set_collection_specific_identifier(qms_tiltak, domain_tiltak):
    del domain_tiltak["general"]["id"]
    domain_tiltak["collections"]["BygningTiltak"]["id"] = "identifikasjon.lokalId"
    dataset = build_dataset_description(
        parse_qms_json(qms_tiltak), DomainDef.model_validate(domain_tiltak)
    )
    assert dataset.collections[0].id == "identifikasjon.lokalId"
    assert dataset.collections[1].id is None


def test_building_description_does_not_mutate_input(qms_tiltak, domain_tiltak):
    schema = parse_qms_json(qms_tiltak)
    schema_copy = deepcopy(schema)
    domain = DomainDef.model_validate(domain_tiltak)
    domain_copy = deepcopy(domain)
    build_dataset_description(schema, DomainDef.model_validate(domain_tiltak))
    assert schema == schema_copy
    assert domain == domain_copy


@pytest.mark.parametrize(
    ("setting", "value"),
    [("srid", "5973"), ("srid", True), ("has_z", 1), ("has_z", "true")],
)
def test_domain_requires_strict_coordinate_settings(domain_tiltak, setting, value):
    domain_tiltak["general"][setting] = value
    with pytest.raises(ValidationError, match=setting):
        DomainDef.model_validate(domain_tiltak)


def test_domain_unknown_key_and_invalid_path_raises(domain_tiltak):
    domain_tiltak["general"]["unexpected"] = True
    with pytest.raises(ValidationError, match="unexpected"):
        DomainDef.model_validate(domain_tiltak)
    del domain_tiltak["general"]["unexpected"]
    domain_tiltak["general"]["id"] = "invalid-path"
    with pytest.raises(ValidationError, match="invalid-path"):
        DomainDef.model_validate(domain_tiltak)


def test_domain_casefold_conflicts_raises(domain_tiltak):
    domain_tiltak["collections"]["bygningtiltak"] = {}
    with pytest.raises(ValidationError, match="domain collections: names"):
        DomainDef.model_validate(domain_tiltak)
    del domain_tiltak["collections"]["bygningtiltak"]
    domain_tiltak["general"]["server_managed"]["Oppdateringsdato"] = "timestamp_iso"
    with pytest.raises(ValidationError, match="domain general server_managed: names"):
        DomainDef.model_validate(domain_tiltak)


def test_domain_global_and_collection_conflicts_raises(domain_tiltak):
    domain_tiltak["collections"]["BygningTiltak"]["id"] = "identifikasjon.lokalId"
    with pytest.raises(ValidationError, match=r"id conflicts with domain\.general"):
        DomainDef.model_validate(domain_tiltak)
    del domain_tiltak["collections"]["BygningTiltak"]["id"]
    domain_tiltak["collections"]["BygningTiltak"]["server_managed"] = {
        "Oppdateringsdato": "timestamp_iso"
    }
    with pytest.raises(ValidationError, match="server_managed: names"):
        DomainDef.model_validate(domain_tiltak)


def test_collection_server_managed_paths_can_repeat_across_collections(
    qms_tiltak, domain_tiltak
):
    domain_tiltak["general"]["server_managed"].clear()
    domain_tiltak["collections"]["BygningTiltak"]["server_managed"] = {
        "oppdateringsdato": "timestamp_iso"
    }
    domain_tiltak["collections"]["BygningKnekklinje"] = {
        "server_managed": {"oppdateringsdato": "timestamp_iso"}
    }
    dataset = build_dataset_description(
        parse_qms_json(qms_tiltak), DomainDef.model_validate(domain_tiltak)
    )
    assert all(
        collection.server_managed == {"oppdateringsdato": "timestamp_iso"}
        for collection in dataset.collections
    )


def test_domain_unknown_collection_and_field_raises(qms_tiltak, domain_tiltak):
    domain_tiltak["collections"]["UnknownCollection"] = {}
    with pytest.raises(ValueError, match="unknown collection"):
        convert_qms(qms_tiltak, domain_tiltak)
    del domain_tiltak["collections"]["UnknownCollection"]
    domain_tiltak["general"]["id"] = "identifikasjon.lokalid"
    with pytest.raises(DescriptionError, match="lokalid"):
        convert_qms(qms_tiltak, domain_tiltak)


def test_unknown_server_managed_field_raises(qms_tiltak, domain_tiltak):
    domain_tiltak["general"]["server_managed"]["notAField"] = "timestamp_iso"
    with pytest.raises(DescriptionError, match="notAField"):
        convert_qms(qms_tiltak, domain_tiltak)


def test_general_identifier_must_exist_in_every_collection(qms_tiltak, domain_tiltak):
    knekklinje_identifikasjon = qms_tiltak["FeatureTypes"][1]["AttributeTypes"].pop(0)
    assert knekklinje_identifikasjon["Name"] == "identifikasjon"
    with pytest.raises(DescriptionError, match=r"BygningKnekklinje.*identifikasjon"):
        convert_qms(qms_tiltak, domain_tiltak)


@pytest.mark.parametrize(
    ("source_type", "expected_type"),
    [
        ("GM_MultiPoint", "MultiPoint"),
        ("GM_MultiCurve", "MultiLineString"),
        ("GM_MultiSurface", "MultiPolygon"),
        ("GM_Point", "Point"),
        ("GM_Curve", "LineString"),
        ("GM_Surface", "Polygon"),
    ],
)
def test_geometry_maps_correct(qms_tiltak, source_type, expected_type):
    qms_tiltak["FeatureTypes"][0]["GeometryTypes"][1]["Type"] = source_type
    assert parse_qms_json(qms_tiltak).collections[0].geometries[1].type == expected_type


def test_parser_maps_bool(qms_tiltak, domain_tiltak):
    qms_tiltak["FeatureTypes"][0]["AttributeTypes"].append(
        {"Name": "belysning", "Type": "Bool"}
    )
    output = yaml.safe_load(convert_qms(qms_tiltak, domain_tiltak))
    assert output["collections"][0]["fields"][-1] == {
        "name": "belysning",
        "type": "boolean",
    }


def test_parser_rejects_unexpected_role_navigability(qms_tiltak):
    qms_tiltak["FeatureTypes"][0]["Roles"][0]["Navigable"] = "NonNavigable"
    with pytest.raises(
        ValueError, match=r"BygningTiltak.*beskriverTakform.*NonNavigable"
    ):
        parse_qms_json(qms_tiltak)


def test_parser_rejects_unsupported_qms_type(qms_tiltak):
    qms_tiltak["FeatureTypes"][0]["AttributeTypes"].append(
        {"Name": "unknownField", "Type": "UnknownType"}
    )
    with pytest.raises(ValueError, match=r"BygningTiltak.*unknownField.*UnknownType"):
        parse_qms_json(qms_tiltak)


def test_unsupported_qms_geometry_raises(qms_tiltak):
    qms_tiltak["FeatureTypes"][0]["GeometryTypes"][0]["Type"] = "GM_Unknown"
    with pytest.raises(ValueError, match=r"BygningTiltak.*område.*GM_Unknown"):
        parse_qms_json(qms_tiltak)


def test_invalid_uml_name_raises(qms_tiltak, domain_tiltak):
    qms_tiltak["FeatureTypes"][1]["Name"] = "Invalid-Name"
    with pytest.raises(ValidationError, match="Invalid-Name"):
        convert_qms(qms_tiltak, domain_tiltak)


def test_conflicting_codelists_raises(qms_tiltak):
    qms_tiltak["DefaultAttributeTypes"].append(
        {
            "UUID": "other-code",
            "TypeName": "Tiltakstype",
            "CodeList": [{"Value": "X"}],
        }
    )
    qms_tiltak["FeatureTypes"][1]["AttributeTypes"].append(
        {"Name": "anotherType", "Type": "CodeList", "UUID": "other-code"}
    )
    with pytest.raises(ValueError, match="conflicting code lists named 'Tiltakstype'"):
        parse_qms_json(qms_tiltak)


def test_omits_unreferenced_codelists(qms_tiltak):
    qms_tiltak["DefaultAttributeTypes"].append(
        {
            "UUID": "unused-code",
            "TypeName": "Unused",
            "CodeList": [{"Value": "X"}],
        }
    )
    assert [codelist.name for codelist in parse_qms_json(qms_tiltak).codelists] == [
        "Tiltakstype"
    ]


def test_cli_does_not_write_invalid_description(
    qms_tiltak, domain_tiltak, tmp_path, monkeypatch
):
    uml_file = tmp_path / "uml.json"
    domain_file = tmp_path / "domain.yaml"
    output_file = tmp_path / "dataset.yaml"
    uml_file.write_text(json.dumps(qms_tiltak), encoding="utf-8")
    domain_file.write_text(yaml.safe_dump(domain_tiltak), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "convert",
            "--uml",
            str(uml_file),
            "--domain",
            str(domain_file),
            "--output",
            str(output_file),
        ],
    )
    _cli_main()
    assert (
        yaml.safe_load(output_file.read_text(encoding="utf-8"))["name"] == "FKBTiltak"
    )
    output_file.unlink()
    invalid = deepcopy(domain_tiltak)
    invalid["collections"]["BygningTiltak"]["primary_geometry"] = "missing"
    domain_file.write_text(yaml.safe_dump(invalid), encoding="utf-8")
    with pytest.raises(ValidationError, match="primary_geometry"):
        _cli_main()
    assert not output_file.exists()
