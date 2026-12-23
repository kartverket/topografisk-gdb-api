from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from fixtures.description_cache import resolved_dataset
from fixtures.schema_examples import schema_example_description
from pydantic import ValidationError

from geocomponents.descriptions.loader import (
    DescriptionError,
    load_dataset,
    load_resolved_datasets,
    resolve_dataset,
)
from geocomponents.descriptions.models import (
    DatasetDef,
    FieldDef,
    RelationshipDef,
    ResolvedField,
    ResolvedGeometry,
)
from geocomponents.schema.build import build_schema_plan

DESCRIPTIONS = Path(__file__).resolve().parents[2] / "models" / "example-descriptions"
TOPOLOGY_FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "topology_fixture.yaml"
)


@dataclass(frozen=True)
class CollectionNameCase:
    id: str
    collection_name: str
    error_fragment: str | None


COLLECTION_NAME_CASES = [
    CollectionNameCase("association-is-reserved", "association", "association"),
    CollectionNameCase(
        "association-role-is-reserved",
        "association_role",
        "association_role",
    ),
    CollectionNameCase("schema-rule-is-reserved", "schema_rule", "schema_rule"),
    CollectionNameCase("association-kind-is-allowed", "association_kind", None),
]


@dataclass(frozen=True)
class DerivedResolveCase:
    id: str
    raw: dict
    collection_name: str
    expected: (
        tuple[str, str, tuple[tuple[tuple[str, str, str | None], ...], ...]] | None
    )


@dataclass(frozen=True)
class DerivedRejectCase:
    id: str
    raw: dict
    error_fragment: str


@dataclass(frozen=True)
class BoundsResolveCase:
    id: str
    raw: dict
    collection_name: str
    expected: int | None


@dataclass(frozen=True)
class BoundsRejectCase:
    id: str
    raw: dict
    error_fragment: str
    error_type: type[Exception]


@dataclass(frozen=True)
class ExtraKeyRejectCase:
    id: str
    raw: dict
    error_fragment: str


def _topology_fixture_raw() -> dict:
    return yaml.safe_load(TOPOLOGY_FIXTURE.read_text(encoding="utf-8"))


def _role(name: str, *, when: str | None = None) -> dict:
    role = {"name": name, "geometry": "line"}
    if when is not None:
        role["when"] = when
    return role


def _with_surface_derived(
    one_of: list[list[object]],
    *,
    areas: str | None = "one",
    holes: str | None = "allowed",
) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    surface = next(coll for coll in raw["collections"] if coll["name"] == "surface")
    derived = {"rule": "footprint", "one_of": one_of}
    if areas is not None:
        derived["areas"] = areas
    if holes is not None:
        derived["holes"] = holes
    surface["geometries"][0]["derived"] = derived
    return raw


def _with_border4_when_field(flag_type: str) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    border4 = next(coll for coll in raw["collections"] if coll["name"] == "border4")
    border4["fields"] = [{"name": "is_bounding", "type": flag_type}]
    return raw


def _with_target_geometry(
    collection_name: str,
    *,
    geometry_type: str | None = None,
) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    target = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    if geometry_type is not None:
        target["geometries"][0]["type"] = geometry_type
    return raw


def _with_collection_bounds(collection_name: str, bounds) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    target = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    if bounds is None:
        target.pop("bounds", None)
    else:
        target["bounds"] = bounds
    return raw


def _with_collection_extra_key(collection_name: str, key: str, value) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    target = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    target[key] = value
    return raw


def _with_geometry_extra_key(collection_name: str, key: str, value) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    target = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    target["geometries"][0][key] = value
    return raw


def _with_field_extra_key(
    collection_name: str, field_name: str, key: str, value
) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    target = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    field = next(fld for fld in target["fields"] if fld["name"] == field_name)
    field[key] = value
    return raw


def _with_dataset_extra_key(key: str, value) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    raw[key] = value
    return raw


def _without_derived_shape(collection_name: str) -> dict:
    raw = deepcopy(_topology_fixture_raw())
    collection = next(
        coll for coll in raw["collections"] if coll["name"] == collection_name
    )
    del collection["geometries"][0]["derived"]["areas"]
    del collection["geometries"][0]["derived"]["holes"]
    return raw


DERIVED_RESOLVE_CASES = [
    DerivedResolveCase(
        "areas-one-and-holes-allowed-resolve",
        _with_surface_derived(
            [[_role("boundedByOuter"), _role("boundedByShared")]],
            areas="one",
            holes="allowed",
        ),
        "surface",
        (
            "one",
            "allowed",
            (
                (
                    ("boundedByOuter", "border1", None),
                    ("boundedByShared", "border2", None),
                ),
            ),
        ),
    ),
    DerivedResolveCase(
        "areas-many-and-holes-forbidden-resolve",
        _with_surface_derived(
            [[_role("boundedByOuter"), _role("boundedByShared")]],
            areas="many",
            holes="forbidden",
        ),
        "surface",
        (
            "many",
            "forbidden",
            (
                (
                    ("boundedByOuter", "border1", None),
                    ("boundedByShared", "border2", None),
                ),
            ),
        ),
    ),
    DerivedResolveCase(
        "fixture-surface-explicit-areas-and-holes-resolve",
        _topology_fixture_raw(),
        "surface",
        (
            "one",
            "allowed",
            (
                (
                    ("boundedByOuter", "border1", None),
                    ("boundedByShared", "border2", None),
                ),
                (("boundedByConditional", "border4", "is_bounding"),),
            ),
        ),
    ),
    DerivedResolveCase(
        "fixture-surface2-explicit-areas-and-holes-resolve",
        _topology_fixture_raw(),
        "surface2",
        ("many", "forbidden", ((("boundedByOuter", "border1", None),),)),
    ),
]


DERIVED_REJECT_CASES = [
    DerivedRejectCase(
        "omitted-areas-and-holes-on-required-surface-are-rejected",
        _without_derived_shape("surface"),
        "areas",
    ),
    DerivedRejectCase(
        "omitted-areas-and-holes-on-optional-surface-are-rejected",
        _without_derived_shape("surface2"),
        "areas",
    ),
    DerivedRejectCase(
        "undeclared-property-is-rejected",
        _with_surface_derived([[_role("boundedByGhost"), _role("boundedByShared")]]),
        "boundedByGhost",
    ),
    DerivedRejectCase(
        "unknown-when-field-is-rejected",
        _with_surface_derived(
            [
                [
                    _role("boundedByConditional", when="missing_flag"),
                    _role("boundedByShared"),
                ]
            ]
        ),
        "missing_flag",
    ),
    DerivedRejectCase(
        "non-boolean-when-field-is-rejected",
        _with_border4_when_field("string"),
        "is_bounding",
    ),
    DerivedRejectCase(
        "non-line-target-geometry-is-rejected",
        _with_target_geometry("border1", geometry_type="Point"),
        "Point",
    ),
]


BOUNDS_RESOLVE_CASES = [
    BoundsResolveCase(
        "bounds-one-reaches-plan",
        _topology_fixture_raw(),
        "border1",
        1,
    ),
    BoundsResolveCase(
        "bounds-two-reaches-plan",
        _topology_fixture_raw(),
        "border2",
        2,
    ),
    BoundsResolveCase(
        "missing-bounds-records-no-rule",
        _topology_fixture_raw(),
        "NotatÅ",
        None,
    ),
    BoundsResolveCase(
        "targeted-only-by-non-boundary-is-accepted",
        _with_collection_bounds("NotatÅ", 1),
        "NotatÅ",
        1,
    ),
]


BOUNDS_REJECT_CASES = [
    BoundsRejectCase(
        "negative-bounds-is-rejected",
        _with_collection_bounds("border1", -1),
        "-1",
        ValidationError,
    ),
    BoundsRejectCase(
        "string-bounds-is-rejected",
        _with_collection_bounds("border1", "two"),
        "two",
        ValidationError,
    ),
    BoundsRejectCase(
        "zero-bounds-is-rejected",
        _with_collection_bounds("border1", 0),
        "0",
        ValidationError,
    ),
    BoundsRejectCase(
        "untargeted-collection-bounds-is-rejected",
        _with_collection_bounds("surface", 1),
        "surface",
        DescriptionError,
    ),
    BoundsRejectCase(
        "non-line-collection-bounds-is-rejected",
        _with_target_geometry("border1", geometry_type="MultiPolygon"),
        "MultiPolygon",
        DescriptionError,
    ),
]


EXTRA_KEY_REJECT_CASES = [
    ExtraKeyRejectCase(
        "dataset-extra-key-is-rejected",
        _with_dataset_extra_key("nonsense_key", "hi"),
        "nonsense_key",
    ),
    ExtraKeyRejectCase(
        "collection-extra-key-is-rejected",
        _with_collection_extra_key("border1", "nonsense_key", "hi"),
        "nonsense_key",
    ),
    ExtraKeyRejectCase(
        "geometry-extra-key-is-rejected",
        _with_geometry_extra_key("border1", "bounds", 1),
        "bounds",
    ),
    ExtraKeyRejectCase(
        "field-extra-key-is-rejected",
        _with_field_extra_key("border1", "label", "nonsense_key", True),
        "nonsense_key",
    ),
]


def _derived_shape(
    coll,
) -> tuple[str, str, tuple[tuple[tuple[str, str, str | None], ...], ...]] | None:
    derived = coll.geometry(coll.primary_geometry).derived
    if derived is None:
        return None
    return (
        derived.areas.value,
        derived.holes.value,
        tuple(
            tuple((role.property, role.target, role.when_field) for role in alternative)
            for alternative in derived.one_of
        ),
    )


@pytest.mark.parametrize("case", BOUNDS_RESOLVE_CASES, ids=lambda case: case.id)
def test_collection_bounds_resolve_and_reach_plan(case):
    resolved = resolve_dataset(DatasetDef.model_validate(case.raw))
    coll = next(c for c in resolved.collections if c.name == case.collection_name)
    assert coll.bounds == case.expected

    plan = build_schema_plan(resolved)
    plan_coll = next(
        c for c in plan.collections if c.collection_name == case.collection_name
    )
    assert plan_coll.bounds == case.expected


@pytest.mark.parametrize("case", BOUNDS_REJECT_CASES, ids=lambda case: case.id)
def test_collection_bounds_reject_invalid_shape_or_resolution(case):
    with pytest.raises(case.error_type, match=case.error_fragment):
        dataset = DatasetDef.model_validate(case.raw)
        resolve_dataset(dataset)


@pytest.mark.parametrize("case", EXTRA_KEY_REJECT_CASES, ids=lambda case: case.id)
def test_unknown_description_keys_are_rejected(case):
    with pytest.raises(ValidationError, match=case.error_fragment):
        DatasetDef.model_validate(case.raw)


def test_string_length_and_codelist_resolve_to_sql_types(simple_description):
    description = schema_example_description(simple_description)
    with_id = resolve_dataset(DatasetDef.model_validate(description)).collections[0]
    by_name = {f.name: f for f in with_id.fields}
    assert (
        by_name["label"].sql_type,
        by_name["status"].sql_type,  # codelist -> text
        by_name["status"].codelist,
    ) == ("varchar(4)", "text", "status")


def test_relationship_resolves_to_target_collection():
    surface2 = next(
        c for c in resolved_dataset("topology").collections if c.name == "surface2"
    )
    assert [(r.property, r.target) for r in surface2.relationships] == [
        ("boundedByOuter", "border1")
    ]


def test_relationship_to_unknown_collection_raises(simple_description):
    simple_description["collections"][0]["relationships"] = [
        {"property": "r", "target": "ghost"}
    ]
    with pytest.raises(DescriptionError, match="unknown collection 'ghost'"):
        resolve_dataset(DatasetDef.model_validate(simple_description))


@pytest.mark.parametrize("geometry_type", ["LineString", "Point"])
def test_footprint_derived_geometry_requires_multipolygon(geometry_type):
    raw = _topology_fixture_raw()
    raw["collections"][0]["geometries"][0]["type"] = geometry_type
    with pytest.raises(ValidationError, match="MultiPolygon"):
        DatasetDef.model_validate(raw)


@pytest.mark.parametrize("case", DERIVED_RESOLVE_CASES, ids=lambda case: case.id)
def test_collection_derived_resolves(case):
    resolved = resolve_dataset(DatasetDef.model_validate(case.raw))
    coll = next(c for c in resolved.collections if c.name == case.collection_name)
    assert _derived_shape(coll) == case.expected


@pytest.mark.parametrize("case", DERIVED_REJECT_CASES, ids=lambda case: case.id)
def test_collection_derived_rejects_invalid_resolution(case):
    expectation = (
        pytest.raises(ValidationError, match=case.error_fragment)
        if case.error_fragment in {"areas", "holes"}
        else pytest.raises(DescriptionError, match=case.error_fragment)
    )
    with expectation:
        dataset = DatasetDef.model_validate(case.raw)
        resolve_dataset(dataset)


@pytest.mark.parametrize("case", COLLECTION_NAME_CASES, ids=lambda case: case.id)
def test_collection_name_reserves_generated_table_names(case, simple_description):
    simple_description["collections"][1]["name"] = case.collection_name
    dataset = DatasetDef.model_validate(simple_description)
    expectation = (
        pytest.raises(DescriptionError, match=case.error_fragment)
        if case.error_fragment is not None
        else nullcontext()
    )
    with expectation:
        resolve_dataset(dataset)


def test_example_descriptions_still_resolve():
    datasets = load_resolved_datasets(DESCRIPTIONS)
    assert datasets


def test_topology_fixture_resolves_with_bounds_and_strict_models():
    dataset = DatasetDef.model_validate(_topology_fixture_raw())
    resolved = resolve_dataset(dataset)
    assert [coll.name for coll in resolved.collections] == [
        "surface",
        "surface2",
        "border1",
        "border2",
        "NotatÅ",
        "border4",
    ]


def test_feature_model_and_processes_resolve(simple_description):
    simple_description["processes"] = ["hello"]
    simple = resolve_dataset(DatasetDef.model_validate(simple_description))
    note = next(
        c for c in resolved_dataset("topology").collections if c.name == "NotatÅ"
    )
    assert (
        simple.processes,
        simple.collections[0].feature_model,
        simple.collections[0].supports_crud,
        note.feature_model,
        note.supports_crud,
    ) == (("hello",), "simple", True, "topology", False)


def test_unknown_process_raises_clear_error():
    dataset = DatasetDef.model_validate(
        {"name": "x", "srid": 4326, "processes": ["nope"]}
    )
    with pytest.raises(DescriptionError, match="unknown process"):
        resolve_dataset(dataset)


# --------------------------------------------------------------------------
# Names in dataset descriptions
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_name",
    [
        "my-dataset",  # hyphen
        "My Dataset",  # spaces
        "éclair",  # letters outside the supported Norwegian set
        "1dataset",  # leading digit
        "",  # empty
        "a" * 41,  # over 40 bytes
        "æ" * 21,  # 42 UTF-8 bytes
    ],
)
def test_dataset_name_rejects_invalid_sql_identifiers(bad_name):
    """Bad names surface as a ValidationError at parse time rather than a
    cryptic PG syntax failure deep in the DDL apply."""
    with pytest.raises(ValidationError):
        DatasetDef.model_validate({"name": bad_name})


def test_relationship_target_rejects_invalid_sql_identifier():
    """Relationship targets flow into SQL as table references. Rejecting at
    parse time names the field ('target') in the error, versus the resolver's
    less-specific 'unknown collection X'."""
    with pytest.raises(ValidationError):
        RelationshipDef.model_validate({"property": "r", "target": "my-dataset"})


@pytest.mark.parametrize(
    "good_name",
    [
        "a",
        "_x",
        "dataset",
        "arealressurs_grense",
        "ArealressursGrense",
        "datafangstmetodeHøyde",
        "ÆØÅ",
        "æ" * 20,  # 40 UTF-8 bytes
        "a" * 40,
    ],
)
def test_legal_name_preserves_original_spelling(good_name):
    ds = DatasetDef.model_validate({"name": good_name, "srid": 4326})
    assert ds.name == good_name


def test_legal_name_propagates_through_nested_models(simple_description):
    """A bad nested ``FieldDef`` name is caught at the outer parse."""
    simple_description["collections"][1]["fields"][0]["name"] = "bad-field"
    with pytest.raises(ValidationError, match="bad-field"):
        DatasetDef.model_validate(simple_description)


def test_legal_name_surfaces_via_file_loader(tmp_path):
    """The constraint must fire via the file-loading path, not just via direct
    ``model_validate``. ``load_dataset`` wraps ``ValidationError`` as
    ``DescriptionError``."""
    p = tmp_path / "d.yaml"
    p.write_text("name: my-dataset\ncollections: []\n", encoding="utf-8")
    with pytest.raises(DescriptionError):
        load_dataset(p)


def test_fields_differing_only_in_case_are_rejected(simple_description):
    fields = simple_description["collections"][1]["fields"]
    fields.append({"name": "FELTø", "type": "string"})
    with pytest.raises(ValidationError, match="conflict"):
        DatasetDef.model_validate(simple_description)


def test_nested_fields_differing_only_in_case_are_rejected(simple_description):
    fields = simple_description["collections"][1]["fields"][1]["fields"]
    fields.append({"name": "VERDIå", "type": "integer"})
    with pytest.raises(ValidationError, match="conflict"):
        DatasetDef.model_validate(simple_description)


def test_same_nested_field_name_is_allowed_in_different_objects(simple_description):
    fields = simple_description["collections"][1]["fields"]
    fields.append(
        {
            "name": "andreEgenskaper",
            "type": "object",
            "fields": [{"name": "verdiÅ", "type": "integer"}],
        }
    )
    assert len(DatasetDef.model_validate(simple_description).collections[1].fields) == 3


def test_collection_and_process_names_share_the_api_namespace(simple_description):
    simple_description["processes"] = ["hello"]
    simple_description["collections"][1]["name"] = "Hello"
    with pytest.raises(ValidationError, match="conflict"):
        DatasetDef.model_validate(simple_description)


def test_collection_names_differing_only_in_case_are_rejected(simple_description):
    simple_description["collections"][0]["name"] = "nårwegiænøbject"
    with pytest.raises(ValidationError, match="conflict"):
        DatasetDef.model_validate(simple_description)


def test_generated_names_are_reserved_ignoring_case(simple_description):
    simple_description["name"] = "OGC"
    with pytest.raises(DescriptionError, match="reserved"):
        resolve_dataset(DatasetDef.model_validate(simple_description))
    simple_description["name"] = "EksempelDatasett"
    simple_description["collections"][1]["name"] = "Association"
    with pytest.raises(DescriptionError, match="reserved"):
        resolve_dataset(DatasetDef.model_validate(simple_description))


def test_dataset_names_are_unique_across_files_ignoring_case(tmp_path):
    (tmp_path / "a.yaml").write_text("name: Example\nsrid: 4326\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("name: example\nsrid: 4326\n", encoding="utf-8")
    with pytest.raises(DescriptionError, match="conflict"):
        load_resolved_datasets(tmp_path)


# --------------------------------------------------------------------------
# Nested object fields
# --------------------------------------------------------------------------


def test_object_field_resolves_to_jsonb_with_sub_fields(simple_dataset):
    assert simple_dataset.collections[1].fields == (
        ResolvedField("feltØ", "text", indexable=True),
        ResolvedField(
            "egenskaper",
            "jsonb",
            sub_fields=(ResolvedField("verdiÅ", "integer", indexable=True),),
        ),
    )


def test_depth2_nesting_resolves_correctly(simple_description):
    simple_description["collections"][1]["fields"][1]["fields"] = [
        {
            "name": "inner",
            "type": "object",
            "fields": [{"name": "leaf", "type": "string"}],
        }
    ]
    dataset = resolve_dataset(DatasetDef.model_validate(simple_description))
    assert dataset.collections[1].fields[1] == ResolvedField(
        "egenskaper",
        "jsonb",
        sub_fields=(
            ResolvedField(
                "inner", "jsonb", sub_fields=(ResolvedField("leaf", "text"),)
            ),
        ),
    )


def test_error_message_contains_full_path_for_nested_bad_type(simple_description):
    """Resolution errors name the full sub-field path."""
    simple_description["collections"][1]["fields"][1]["fields"][0]["type"] = "nope"
    with pytest.raises(DescriptionError, match="egenskaper"):
        resolve_dataset(DatasetDef.model_validate(simple_description))


@pytest.mark.parametrize(
    ("path", "server_managed", "error"),
    [
        ("identification.ghost", {}, "segment 'ghost' not found"),
        ("identification.testid.x", {}, "at most one object deep"),
        ("identification", {}, "must name a string or uuid field"),
        ("label", {}, "must name a string or uuid field"),
        (
            "identification.testid",
            {"identification.testid": "timestamp_iso"},
            "cannot also be server_managed",
        ),
    ],
)
def test_id_path_must_name_a_plain_string_field(
    simple_description, path, server_managed, error
):
    collection = simple_description["collections"][0]
    collection["id"] = path
    collection["server_managed"] = server_managed
    with pytest.raises(DescriptionError, match=error):
        resolve_dataset(DatasetDef.model_validate(simple_description))


def test_server_managed_dot_path_validated_against_fields(simple_description):
    simple_description["collections"][0]["server_managed"] = {
        "does_not_exist.sub": "timestamp_iso"
    }
    with pytest.raises(DescriptionError, match="server_managed"):
        resolve_dataset(DatasetDef.model_validate(simple_description))


def test_id_path_and_server_managed_stored_on_resolved_collection(
    simple_description,
):
    collection = simple_description["collections"][0]
    collection["fields"][1]["fields"].append({"name": "version", "type": "string"})
    collection["server_managed"] = {"identification.version": "timestamp_iso"}
    resolved = resolve_dataset(DatasetDef.model_validate(simple_description))
    coll = resolved.collections[0]
    assert (coll.id_path, coll.server_managed_paths) == (
        ("identification", "testid"),
        {"identification.version": "timestamp_iso"},
    )


# --------------------------------------------------------------------------
# Loader post-code suspects
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# FieldDef: exactly one of type / codelist
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fld",
    [
        {"name": "f", "type": "string", "codelist": "c"},
    ],
)
def test_field_rejects_multiple_type_sources(fld):
    """Reject ambiguous type declarations before resolving fields."""
    with pytest.raises(ValidationError):
        FieldDef.model_validate(fld)


def test_field_rejects_no_type_source():
    """A field must select its column type somehow."""
    with pytest.raises(ValidationError):
        FieldDef.model_validate({"name": "f"})


# --------------------------------------------------------------------------
# codelist_values flow
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("codes", "expected"),
    [(["ASFALT", "GRUS", "STEIN"], ("ASFALT", "GRUS", "STEIN")), ([], ())],
    ids=["declared-order", "no-values"],
)
def test_codelist_field_resolves_with_declared_values(
    simple_description, codes, expected
):
    simple_description["codelists"] = [
        {"name": "surface", "values": [{"code": code} for code in codes]}
    ]
    simple_description["collections"][0]["fields"].append(
        {"name": "dekke", "codelist": "surface"}
    )
    resolved = resolve_dataset(DatasetDef.model_validate(simple_description))
    assert resolved.collections[0].fields[-1] == ResolvedField(
        "dekke", "text", codelist="surface", codelist_values=expected
    )


# --------------------------------------------------------------------------
# Geometries
# --------------------------------------------------------------------------
SURFACE_AND_POINT = [
    {"name": "area", "type": "MultiPolygon", "has_z": True},
    {"name": "position", "type": "Point", "required": False},
]


def test_collection_without_geometries_is_rejected(simple_description):
    simple_description["collections"][0].pop("geometries")
    with pytest.raises(ValidationError, match="geometries"):
        DatasetDef.model_validate(simple_description)


def test_single_geometry_is_primary_without_declaring_it(simple_dataset):
    collection = simple_dataset.collections[0]
    assert (collection.geometries, collection.primary_geometry) == (
        (ResolvedGeometry("line", "LineString"),),
        "line",
    )


def test_multiple_geometries_resolve_in_declared_order(simple_description):
    collection = simple_description["collections"][0]
    collection["geometries"] = SURFACE_AND_POINT
    collection["primary_geometry"] = "position"
    resolved = resolve_dataset(DatasetDef.model_validate(simple_description))
    assert (
        resolved.collections[0].geometries,
        resolved.collections[0].primary_geometry,
    ) == (
        (
            ResolvedGeometry("area", "MultiPolygon", has_z=True),
            ResolvedGeometry("position", "Point", required=False),
        ),
        "position",
    )


@pytest.mark.parametrize(
    ("primary_geometry", "error"),
    [
        (None, "must name its primary_geometry"),
        ("ghost", "primary_geometry 'ghost' does not exist"),
    ],
)
def test_multiple_geometries_need_a_declared_primary(
    simple_description, primary_geometry, error
):
    collection = simple_description["collections"][0]
    collection["geometries"] = SURFACE_AND_POINT
    collection["primary_geometry"] = primary_geometry
    with pytest.raises(ValidationError, match=error):
        DatasetDef.model_validate(simple_description)


@pytest.mark.parametrize("name", ["label", "LABEL"])
def test_geometry_names_share_the_property_namespace(simple_description, name):
    simple_description["collections"][0]["geometries"].append(
        {"name": name, "type": "Point"}
    )
    simple_description["collections"][0]["primary_geometry"] = "line"
    with pytest.raises(ValidationError, match="conflict"):
        DatasetDef.model_validate(simple_description)


def test_derived_role_must_name_an_existing_target_geometry():
    raw = _topology_fixture_raw()
    raw["collections"][0]["geometries"][0]["derived"]["one_of"] = [
        [{"name": "boundedByOuter", "geometry": "ghost"}]
    ]
    with pytest.raises(DescriptionError, match="unknown geometry 'ghost'"):
        resolve_dataset(DatasetDef.model_validate(raw))
