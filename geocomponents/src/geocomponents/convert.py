"""Convert a QMS JSON export and domain YAML into a dataset description."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from geocomponents.descriptions.factory import (
    ParsedUML,
    UMLCollection,
    UMLGeometry,
    build_dataset_description,
)
from geocomponents.descriptions.models import (
    CodeList,
    CodeListValue,
    DomainDef,
    FieldDef,
    GeometryType,
    RelationshipDef,
)

_SCALAR_TYPES = {
    "String": "string",
    "URI": "string",
    "Integer": "integer",
    "DateTime": "timestamp",
    "Date": "date",
    "Bool": "boolean",
    "Boolean": "boolean",
    "Real": "number",
    "Number": "number",
}
_GEOMETRY_TYPES: dict[str, GeometryType] = {
    "GM_Curve": "LineString",
    "GM_Point": "Point",
    "GM_Surface": "Polygon",
    "GM_MultiCurve": "MultiLineString",
    "GM_MultiPoint": "MultiPoint",
    "GM_MultiSurface": "MultiPolygon",
}


def _parse_attribute(
    raw_attr: dict,
    codelists_by_uuid: dict[str, CodeList],
    used_codelists: dict[str, CodeList],
    where: str,
) -> FieldDef:
    name = raw_attr["Name"]
    where = f"{where} / field {name!r}"
    kind = raw_attr["Type"]
    field: dict = {"name": name}
    if raw_attr.get("MultiplicityMin", 0) >= 1:
        field["required"] = True

    if kind == "Struct":
        field["type"] = "object"
        field["fields"] = [
            _parse_attribute(child, codelists_by_uuid, used_codelists, where)
            for child in raw_attr["AttributeTypes"]
        ]
    elif kind == "CodeList":
        codelist = codelists_by_uuid[raw_attr["UUID"]]
        previous = used_codelists.setdefault(codelist.name, codelist)
        if previous != codelist:
            raise ValueError(f"{where}: conflicting code lists named {codelist.name!r}")
        field["codelist"] = codelist.name
    elif kind in _SCALAR_TYPES:
        field["type"] = _SCALAR_TYPES[kind]
    else:
        raise ValueError(f"{where}: unsupported QMS attribute type {kind!r}")
    return FieldDef.model_validate(field)


def parse_qms_json(qms_json: dict) -> ParsedUML:
    """Translate a trusted QMS export into parsed UML data."""
    codelists_by_uuid = {
        att["UUID"]: CodeList(
            name=att["TypeName"],
            values=[CodeListValue(code=value["Value"]) for value in att["CodeList"]],
        )
        for att in qms_json["DefaultAttributeTypes"]
        if "CodeList" in att
    }
    used_codelists: dict[str, CodeList] = {}
    collections = []
    for feature in qms_json["FeatureTypes"]:
        name = feature["Name"]
        where = f"feature {name!r}"
        geometries = []
        for geometry in feature["GeometryTypes"]:
            kind = geometry["Type"]
            if kind not in _GEOMETRY_TYPES:
                raise ValueError(
                    f"{where} / geometry {geometry['Name']!r}: "
                    f"unsupported QMS geometry type {kind!r}"
                )
            geometries.append(
                UMLGeometry(
                    name=geometry["Name"],
                    type=_GEOMETRY_TYPES[kind],
                    required=geometry["MultiplicityMin"] >= 1,
                )
            )
        relationships = []
        for role in feature.get("Roles", []):
            if role["Navigable"] != "Navigable":
                raise ValueError(
                    f"{where} / role {role['Name']!r}: unexpected navigability "
                    f"{role['Navigable']!r}"
                )
            relationships.append(
                RelationshipDef(
                    property=role["Name"],
                    target=role["TargetType"],
                    description=role.get("Description"),
                )
            )
        collections.append(
            UMLCollection(
                name=name,
                title=name,
                description=feature.get("Description", ""),
                geometries=geometries,
                fields=[
                    _parse_attribute(attr, codelists_by_uuid, used_codelists, where)
                    for attr in feature["AttributeTypes"]
                ],
                relationships=relationships,
            )
        )

    catalogue = qms_json["Objektkatalog"]
    title = catalogue["ObjektkatalogFullstendigNavn"]
    version = catalogue.get("Versjon")
    return ParsedUML(
        name=catalogue["Kortnavn"],
        title=title,
        description=f"{title} {version}" if version else title,
        collections=collections,
        codelists=list(used_codelists.values()),
    )


def convert_qms(qms_json: dict, domain: dict) -> str:
    """Convert QMS and domain data to validated dataset-description YAML."""
    schema = parse_qms_json(qms_json)
    settings = DomainDef.model_validate(domain)
    dataset = build_dataset_description(schema, settings)
    return yaml.safe_dump(
        dataset.model_dump(exclude_unset=True, exclude_none=True),
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )


def _cli_main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uml", required=True, type=Path, help="QMS JSON input file")
    parser.add_argument(
        "--domain", required=True, type=Path, help="Domain YAML input file"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="Dataset YAML output file"
    )
    args = parser.parse_args()

    qms_json = json.loads(args.uml.read_text(encoding="utf-8"))
    domain = yaml.safe_load(args.domain.read_text(encoding="utf-8"))
    result = convert_qms(qms_json, domain)
    args.output.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    _cli_main()
