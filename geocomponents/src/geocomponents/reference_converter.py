"""Reference QMS-to-description converter with a separate domain document.

Run ``python -m geocomponents.reference_converter --help`` for the CLI.
The parser uses the first geometry type and ignores QMS metadata outside the
feature, attribute, code-list and object-catalogue entries it reads. Unknown
attribute and geometry types fail. QMS structure is trusted; domain settings
and the resulting description are validated. The dataset name comes from
Objektkatalog.Kortnavn; the full catalogue name is its title.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import (
    CollectionSettings,
    DatasetDef,
    DomainDocument,
)

_SCALAR_TYPES = {
    "String": "string",
    "URI": "string",
    "Integer": "integer",
    "DateTime": "timestamp",
    "Date": "date",
    "Boolean": "boolean",
    "Real": "number",
    "Number": "number",
}
_GEOMETRY_TYPES = {
    "GM_Curve": "MultiLineString",
    "GM_Point": "MultiPoint",
    "GM_Surface": "MultiPolygon",
    "GM_MultiCurve": "MultiLineString",
    "GM_MultiPoint": "MultiPoint",
    "GM_MultiSurface": "MultiPolygon",
}


@dataclass(frozen=True)
class ParsedSchema:
    """Source-independent collection and code-list descriptions, before domain settings."""

    name: str
    collections: list[dict]
    codelists: list[dict]
    title: str
    description: str


def parse_qms_field(
    raw: dict,
    dat_by_uuid: dict[str, dict],
    codelists: dict[str, dict],
    where: str,
) -> dict:
    name = raw["Name"]
    where = f"{where} / field {name!r}"
    kind = raw["Type"]
    field: dict = {"name": name}
    if raw.get("MultiplicityMin", 0) >= 1:
        field["required"] = True

    if kind == "Struct":
        field["type"] = "object"
        field["fields"] = [
            parse_qms_field(child, dat_by_uuid, codelists, where)
            for child in raw["AttributeTypes"]
        ]
    elif kind == "CodeList":
        dat = dat_by_uuid[raw["UUID"]]
        codelist_name = dat["TypeName"]
        entries = [{"code": value["Value"]} for value in dat["CodeList"]]
        codelist = {"name": codelist_name, "values": entries}
        previous = codelists.setdefault(codelist_name, codelist)
        if previous != codelist:
            raise ValueError(f"{where}: conflicting code lists named {codelist_name!r}")
        field["codelist"] = codelist_name
    elif kind in _SCALAR_TYPES:
        field["type"] = _SCALAR_TYPES[kind]
    else:
        raise ValueError(f"{where}: unsupported QMS attribute type {kind!r}")
    return field


def parse_qms_json(data: dict) -> ParsedSchema:
    """Translate QMS-specific input into description fields, without domain rules."""
    dat_by_uuid = {dat["UUID"]: dat for dat in data["DefaultAttributeTypes"]}
    codelists: dict[str, dict] = {}
    collections = []
    for feature in data["FeatureTypes"]:
        name = feature["Name"]
        where = f"feature {name!r}"
        geometry_type = feature["GeometryTypes"][0]["Type"]
        if geometry_type not in _GEOMETRY_TYPES:
            raise ValueError(
                f"{where}: unsupported QMS geometry type {geometry_type!r}"
            )
        collections.append(
            {
                "name": name,
                "title": name,
                "description": feature.get("Description", ""),
                "geometry": {"type": _GEOMETRY_TYPES[geometry_type]},
                "fields": [
                    parse_qms_field(attr, dat_by_uuid, codelists, where)
                    for attr in feature.get("AttributeTypes", [])
                ],
            }
        )

    catalogue = data["Objektkatalog"]
    title = catalogue["ObjektkatalogFullstendigNavn"]
    version = catalogue.get("Versjon", "")
    return ParsedSchema(
        name=catalogue["Kortnavn"],
        collections=collections,
        codelists=list(codelists.values()),
        title=title,
        description=f"{title} {version}" if version else title,
    )


def build_dataset_description(schema: ParsedSchema, domain: DomainDocument) -> dict:
    general_settings = domain.general
    collection_names = {collection["name"] for collection in schema.collections}
    unknown = set(domain.collections) - collection_names
    if unknown:
        raise ValueError(f"domain references unknown collection(s) {sorted(unknown)}")
    collections = []
    for collection in schema.collections:
        name = collection["name"]
        collection_settings = domain.collections.get(name, CollectionSettings())
        combined = {
            **collection,
            "geometry": {
                **collection["geometry"],
                "has_z": general_settings.has_z,
            },
        }
        outward = (
            general_settings.outward_identifier
            or collection_settings.outward_identifier
        )
        if outward is not None:
            combined["outward_identifier"] = outward
        managed = {
            **general_settings.server_managed,
            **collection_settings.server_managed,
        }
        if managed:
            combined["server_managed"] = managed
        collections.append(combined)
    return {
        "name": schema.name,
        "srid": general_settings.srid,
        "title": schema.title,
        "description": schema.description,
        "collections": collections,
        "codelists": schema.codelists,
    }


def convert_qms_reference(qms_json: dict, domain: dict) -> str:
    """Convert QMS + domain into validated YAML, preserving legal UML names."""
    schema = parse_qms_json(qms_json)
    settings = DomainDocument.model_validate(domain)
    description = build_dataset_description(schema, settings)
    dataset = DatasetDef.model_validate(description)
    resolve_dataset(dataset)  # checks server_managed paths exist
    return yaml.safe_dump(
        description, allow_unicode=True, sort_keys=False, default_flow_style=False
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uml", type=Path, required=True)
    parser.add_argument("--domain", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    qms_json = json.loads(args.uml.read_text(encoding="utf-8"))
    domain = yaml.safe_load(args.domain.read_text(encoding="utf-8"))
    result = convert_qms_reference(qms_json, domain)
    args.output.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
