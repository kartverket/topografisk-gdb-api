"""Validation tests for raw description models."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from geocomponents.descriptions.models import (
    CollectionDef,
    DatasetDef,
    DerivedAreas,
    DerivedDef,
    DerivedHoles,
    DerivedRoleDef,
    FieldDef,
    GeometryDef,
)

TOPOLOGY_FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "topology_fixture.yaml"
)

# ---------------------------------------------------------------------------
# FieldDef — pre-code suspects
# ---------------------------------------------------------------------------


def test_object_field_with_empty_fields_raises():
    with pytest.raises(ValidationError, match="object"):
        FieldDef.model_validate({"name": "f", "type": "object"})


def test_valid_object_field_with_sub_fields_parses():
    fld = FieldDef.model_validate(
        {
            "name": "kvalitet",
            "type": "object",
            "fields": [{"name": "datafangstmetode", "type": "string"}],
        }
    )
    assert fld.type == "object"
    assert len(fld.fields) == 1
    assert fld.fields[0].name == "datafangstmetode"


@pytest.mark.parametrize(
    "field",
    [
        {"name": "f", "type": "string", "max_length": 0},
        {"name": "f", "type": "integer", "max_length": 4},
        {
            "name": "f",
            "type": "object",
            "max_length": 4,
            "fields": [{"name": "x", "type": "string"}],
        },
        {"name": "f", "codelist": "c", "max_length": 4},
        {"name": "f", "type_ref": "old"},
    ],
)
def test_invalid_string_length_or_removed_type_ref_is_rejected(field):
    with pytest.raises(ValidationError):
        FieldDef.model_validate(field)


def test_object_field_with_nested_object_parses():
    fld = FieldDef.model_validate(
        {
            "name": "outer",
            "type": "object",
            "fields": [
                {
                    "name": "inner",
                    "type": "object",
                    "fields": [{"name": "leaf", "type": "string"}],
                }
            ],
        }
    )
    assert fld.fields[0].fields[0].name == "leaf"


def test_indexable_on_scalar_field_is_valid():
    fld = FieldDef.model_validate({"name": "f", "type": "string", "indexable": True})
    assert fld.indexable is True


def _surface_geometry() -> dict:
    """The topology fixture's derived surface geometry."""
    raw = yaml.safe_load(TOPOLOGY_FIXTURE.read_text(encoding="utf-8"))
    return raw["collections"][0]["geometries"][0]


@dataclass(frozen=True)
class DerivedGeometryRejectCase:
    id: str
    set_keys: dict
    drop_keys: tuple[str, ...]
    error_fragment: str


DERIVED_GEOMETRY_REJECT_CASES = [
    DerivedGeometryRejectCase(
        "unknown-derived-key-is-rejected", {"nonesuch": "x"}, (), "nonesuch"
    ),
    DerivedGeometryRejectCase("one-of-must-not-be-empty", {"one_of": []}, (), "one_of"),
    DerivedGeometryRejectCase(
        "alternatives-must-not-be-empty", {"one_of": [[]]}, (), "one_of"
    ),
    DerivedGeometryRejectCase("areas-must-be-one-or-many", {"areas": "two"}, (), "two"),
    DerivedGeometryRejectCase(
        "holes-must-be-allowed-or-forbidden", {"holes": "maybe"}, (), "maybe"
    ),
    DerivedGeometryRejectCase("rule-is-required", {}, ("rule",), "rule"),
    DerivedGeometryRejectCase("areas-is-required", {}, ("areas",), "areas"),
    DerivedGeometryRejectCase("holes-is-required", {}, ("holes",), "holes"),
    DerivedGeometryRejectCase(
        "role-must-name-its-geometry",
        {"one_of": [[{"name": "boundedByOuter"}]]},
        (),
        "geometry",
    ),
    DerivedGeometryRejectCase(
        "bare-role-name-is-rejected", {"one_of": [["boundedByOuter"]]}, (), "one_of"
    ),
]


def test_geometry_derived_parses_roles_with_their_target_geometry():
    geometry = GeometryDef.model_validate(_surface_geometry())
    assert geometry.derived == DerivedDef(
        rule="footprint",
        areas=DerivedAreas.ONE,
        holes=DerivedHoles.ALLOWED,
        one_of=[
            [
                DerivedRoleDef(name="boundedByOuter", geometry="line"),
                DerivedRoleDef(name="boundedByShared", geometry="line"),
            ],
            [
                DerivedRoleDef(
                    name="boundedByConditional", geometry="line", when="is_bounding"
                )
            ],
        ],
    )


@pytest.mark.parametrize(
    "case", DERIVED_GEOMETRY_REJECT_CASES, ids=lambda case: case.id
)
def test_geometry_derived_rejects_invalid_shape(case):
    geometry = _surface_geometry()
    geometry["derived"].update(case.set_keys)
    for key in case.drop_keys:
        del geometry["derived"][key]
    with pytest.raises(ValidationError, match=case.error_fragment):
        GeometryDef.model_validate(geometry)


# ---------------------------------------------------------------------------
# CollectionDef — pre-code suspects
# ---------------------------------------------------------------------------


def test_collection_server_managed_with_valid_tokens_parses(simple_description):
    collection = simple_description["collections"][0]
    collection["server_managed"] = {"identification.testid": "timestamp_iso"}
    coll = CollectionDef.model_validate(collection)
    assert coll.server_managed == {"identification.testid": "timestamp_iso"}


def test_collection_server_managed_with_unknown_token_raises(simple_description):
    collection = simple_description["collections"][0]
    collection["server_managed"] = {"label": "outward_identifier"}
    with pytest.raises(ValidationError, match="invalid token"):
        CollectionDef.model_validate(collection)


@pytest.mark.parametrize("name", ["id", "crs", "CRS"])
def test_collection_rejects_reserved_property_names(simple_description, name):
    collection = simple_description["collections"][0]
    collection["fields"][0]["name"] = name
    with pytest.raises(ValidationError, match=f"property '{name}' is reserved"):
        CollectionDef.model_validate(collection)


def test_any_one_geometry_may_be_named_geometry(simple_description):
    collection = simple_description["collections"][0]
    collection["geometries"][0]["name"] = "geometry"
    assert CollectionDef.model_validate(collection).primary_geometry == "geometry"


# ---------------------------------------------------------------------------
# DatasetDef — pre-code suspects
# ---------------------------------------------------------------------------


def test_dataset_codelists_field_parses():
    ds = DatasetDef.model_validate(
        {
            "name": "x",
            "srid": 4326,
            "codelists": [{"name": "medium", "values": [{"code": "T"}]}],
        }
    )
    assert len(ds.codelists) == 1
    assert ds.codelists[0].name == "medium"
    assert ds.codelists[0].values[0].code == "T"


def test_dataset_without_codelists_still_parses():
    """Suspect: adding a required-looking field could break existing datasets that omit it."""
    ds = DatasetDef.model_validate({"name": "x", "srid": 4326})
    assert ds.codelists == []


# ---------------------------------------------------------------------------
# Post-code suspects (found by reading the implementation)
# ---------------------------------------------------------------------------


def test_object_field_with_codelist_also_set_raises():
    with pytest.raises(ValidationError):
        FieldDef.model_validate(
            {
                "name": "f",
                "type": "object",
                "codelist": "y",
                "fields": [{"name": "sub", "type": "string"}],
            }
        )


def test_collection_empty_server_managed_is_valid(simple_description):
    collection = simple_description["collections"][1]
    coll = CollectionDef.model_validate(collection)
    assert (coll.server_managed, coll.id) == ({}, None)


def test_object_field_indexable_true_at_parent_level_is_valid():
    """Post-code suspect: indexable on the parent object field itself (not a sub-field)
    must be accepted by the model (schema builder ignores it — tested later)."""
    fld = FieldDef.model_validate(
        {
            "name": "identifikasjon",
            "type": "object",
            "indexable": True,
            "fields": [{"name": "lokalid", "type": "string", "indexable": True}],
        }
    )
    assert fld.indexable is True
    assert fld.fields[0].indexable is True
