import copy
import re
from collections.abc import Callable

import yaml

from geocomponents.descriptions.models import DomainDef
from geocomponents.descriptions.naming import validate_name

# ---------------------------------------------------------------------------
# Identifier normalisation
# ---------------------------------------------------------------------------
_TRANSLIT = str.maketrans(
    "øæåØÆÅ",
    "oeaOEA",
)


def _safe_id(raw: str) -> str:
    """Lowercase and transliterate Norwegian characters for legacy QMS output.

    Non-ASCII characters that remain after transliteration are replaced with
    underscores. The result is capped at 40 characters.
    """
    s = raw.translate(_TRANSLIT).lower()
    s = re.sub(r"[^a-z0-9_]", "_", s)
    s = s.lstrip("0123456789_") or "x"
    return s[:40]


# ---------------------------------------------------------------------------
# Type mappings
# ---------------------------------------------------------------------------
_QMS_SCALAR_TYPES: dict[str, str] = {
    "String": "string",
    "URI": "string",
    "Integer": "integer",
    "DateTime": "timestamp",
    "Date": "date",
    "Boolean": "boolean",
    "Real": "number",
    "Number": "number",
}

_GM_TO_GEOCOMPONENTS: dict[str, str] = {
    "GM_Curve": "MultiLineString",
    "GM_Point": "MultiPoint",
    "GM_Surface": "MultiPolygon",
    "GM_MultiCurve": "MultiLineString",
    "GM_MultiPoint": "MultiPoint",
    "GM_MultiSurface": "MultiPolygon",
}


# ---------------------------------------------------------------------------
# QMS conversion helpers
# ---------------------------------------------------------------------------


def _build_dat_lookup(data: dict) -> dict[str, dict]:
    """UUID → DAT entry map for fast lookup."""
    return {entry["UUID"]: entry for entry in data.get("DefaultAttributeTypes", [])}


def _convert_attr(
    attr: dict,
    dat_by_uuid: dict[str, dict],
    codelists: dict[str, dict],  # name → codelist dict; mutated
    normalizer: Callable[[str], str],
    validator: Callable[[str], str],
) -> dict | None:
    """Convert one QMS AttributeType entry to a geocomponents field dict.

    Returns None when the type is unknown or the attribute should be omitted.
    Codelists discovered are registered into *codelists* (keyed by name, deduped).
    """
    qms_type = attr.get("Type", "")
    name = normalizer(attr["Name"])
    name = validator(name)
    required = attr.get("MultiplicityMin", 0) >= 1

    if qms_type == "CodeList":
        dat = dat_by_uuid.get(attr.get("UUID", ""))
        if dat and dat.get("CodeList"):
            cl_name = normalizer(dat["TypeName"])
            cl_name = validator(cl_name)
            if cl_name not in codelists:
                codelists[cl_name] = {
                    "name": cl_name,
                    "values": [{"code": v["Value"]} for v in dat["CodeList"]],
                }
            fld: dict = {"name": name, "codelist": cl_name}
        else:
            fld = {"name": name, "type": "string"}
        if required:
            fld["required"] = True
        return fld

    if qms_type == "Struct":
        sub_attrs = attr.get("AttributeTypes", [])
        sub_fields = []
        for sub in sub_attrs:
            sf = _convert_attr(sub, dat_by_uuid, codelists, normalizer, validator)
            if sf:
                sub_fields.append(sf)
        fld = {"name": name, "type": "object"}
        if required:
            fld["required"] = True
        fld["fields"] = sub_fields
        return fld

    geocomponents_type = _QMS_SCALAR_TYPES.get(qms_type)
    if geocomponents_type is None:
        return None
    fld = {"name": name, "type": geocomponents_type}
    if required:
        fld["required"] = True
    return fld


def _convert_feature_type(
    ft: dict,
    dat_by_uuid: dict[str, dict],
    codelists: dict[str, dict],
    normalizer: Callable[[str], str],
    validator: Callable[[str], str],
) -> dict:
    """Convert one QMS FeatureType to a geocomponents collection dict."""
    coll_name = normalizer(ft["Name"])
    coll_name = validator(coll_name)
    description = ft.get("Description", "")

    geo_types = ft.get("GeometryTypes", [])
    gm_type = geo_types[0]["Type"] if geo_types else "GM_Curve"
    geom_type = _GM_TO_GEOCOMPONENTS.get(gm_type, "LineString")

    fields: list[dict] = []
    outward_identifier: str | None = None
    server_managed: dict[str, str] = {}

    for attr in ft.get("AttributeTypes", []):
        fld = _convert_attr(attr, dat_by_uuid, codelists, normalizer, validator)
        if fld:
            fields.append(fld)

    coll: dict = {
        "name": coll_name,
        "title": ft["Name"],
        "description": description,
        "geometry": {"type": geom_type},
    }
    if outward_identifier:
        coll["outward_identifier"] = outward_identifier
    if server_managed:
        coll["server_managed"] = server_managed
    coll["fields"] = fields
    return coll


def parse_qms(
    data: dict,
    dataset_name: str,
    normalizer: Callable[[str], str],
    validator: Callable[[str], str],
) -> dict:
    dat_by_uuid = _build_dat_lookup(data)
    codelists: dict[str, dict] = {}
    collections = []

    for ft in data.get("FeatureTypes", []):
        collections.append(
            _convert_feature_type(ft, dat_by_uuid, codelists, normalizer, validator)
        )

    obj_katalog = data.get("Objektkatalog", {})
    title = obj_katalog.get("ObjektkatalogFullstendigNavn") or dataset_name
    version = obj_katalog.get("Versjon", "")
    description = f"{title} {version}".strip() if version else title

    return {
        "name": dataset_name,
        "title": title,
        "description": description,
        "collections": collections,
        "codelists": list(codelists.values()),
    }


def _validate_domain(domain: dict) -> None:
    validated_model = DomainDef.model_validate(domain)
    if validated_model:
        print("Domain validated successfully.")  # noqa: T201


def _outward_identifier_exists_in_collection(
    collection: dict, outward_identifier: str
) -> bool:
    outward_identifier_array = outward_identifier.split(".")
    for attribute in collection["fields"]:
        if len(outward_identifier_array) > 1:
            if (
                attribute["name"] == outward_identifier_array[0]
                and "fields" in attribute
                and any(
                    sub_attr["name"] == outward_identifier_array[1]
                    for sub_attr in attribute["fields"]
                )
            ):
                return True
        elif (
            len(outward_identifier_array) == 1
            and attribute["name"] == outward_identifier_array[0]
        ):
            return True
    return False


def _server_managed_exists_in_collection(
    collection: dict, server_managed: dict
) -> bool:
    server_managed_list = []
    for key in server_managed:
        server_managed_list.append(key.split("."))

    server_managed_present = [False] * len(server_managed_list)
    for i, key in enumerate(server_managed_list):
        for attribute in collection["fields"]:
            if len(key) > 1:
                if (
                    attribute["name"] == key[0]
                    and "fields" in attribute
                    and any(
                        sub_attr["name"] == key[1] for sub_attr in attribute["fields"]
                    )
                ):
                    server_managed_present[i] = True
                    break
            elif len(key) == 1 and attribute["name"] == key[0]:
                server_managed_present[i] = True
                break

    return all(server_managed_present)


def _find_domain_collections_not_in_uml(uml: dict, domain: dict) -> list[str]:
    domain_collections = domain.get("collections", {})
    uml_collections = {collection["name"] for collection in uml.get("collections", [])}
    return [name for name in domain_collections if name not in uml_collections]


def combine_uml_and_domain(uml: dict, domain: dict) -> str:
    missing_collections = _find_domain_collections_not_in_uml(uml, domain)
    if missing_collections:
        raise ValueError(
            f"Some domain collections do not exist in the UML: {missing_collections}"
        )

    dataset = uml

    dataset["srid"] = domain["general"]["srid"]

    for collection in dataset.get("collections", []):
        collection["geometry"]["has_z"] = domain["general"]["has_z"]

        outward_identifier = (
            domain["general"].get("outward_identifier")
            if domain["general"].get("outward_identifier")
            else domain.get("collections", {})
            .get(collection["name"], {})
            .get("outward_identifier")
        )
        if outward_identifier:
            if not _outward_identifier_exists_in_collection(
                collection, outward_identifier
            ):
                raise ValueError(
                    f"Outward identifier {outward_identifier!r} does not exist in collection {collection['name']!r}"
                )
            collection["outward_identifier"] = outward_identifier

        server_managed = {}
        for key, value in (
            domain.get("collections", {})
            .get(collection["name"], {})
            .get("server_managed", {})
            .items()
        ):
            server_managed[key] = value
        for key, value in domain["general"].get("server_managed", {}).items():
            server_managed[key] = value

        if server_managed != {}:
            if not _server_managed_exists_in_collection(collection, server_managed):
                raise ValueError(
                    f"{server_managed} references a non-existent path in feature {collection['name']}"
                )
            collection["server_managed"] = server_managed

    return yaml.dump(
        dataset, allow_unicode=True, sort_keys=False, default_flow_style=False
    )


def _normalize_identifier(section: dict, normalizer: Callable[[str], str]) -> str:
    identifier_parts = section["outward_identifier"].split(".")
    for i, part in enumerate(identifier_parts):
        identifier_parts[i] = normalizer(part)
    return ".".join(identifier_parts)


def _normalize_server_managed(section: dict, normalizer: Callable[[str], str]) -> dict:
    normalized_server_managed = {}
    for attribute, attribute_type in section["server_managed"].items():
        attribute_parts = attribute.split(".")
        for i, part in enumerate(attribute_parts):
            attribute_parts[i] = normalizer(part)
        normalized_server_managed[".".join(attribute_parts)] = attribute_type
    return normalized_server_managed


def _normalize_domain(domain: dict, normalizer: Callable[[str], str]) -> dict:
    normalized_domain = copy.deepcopy(domain)
    if domain.get("general", {}).get("outward_identifier") is not None:
        normalized_domain["general"]["outward_identifier"] = _normalize_identifier(
            domain["general"], normalizer
        )

    for collection_name, collection in domain.get("collections", {}).items():
        if collection.get("outward_identifier") is not None:
            normalized_domain["collections"][collection_name]["outward_identifier"] = (
                _normalize_identifier(collection, normalizer)
            )

    if domain.get("general", {}).get("server_managed") is not None:
        normalized_server_managed = _normalize_server_managed(
            domain["general"], normalizer
        )
        normalized_domain["general"]["server_managed"] = normalized_server_managed

    for collection_name, collection in domain.get("collections", {}).items():
        if collection.get("server_managed") is not None:
            normalized_server_managed = _normalize_server_managed(
                collection, normalizer
            )
            normalized_domain["collections"][collection_name]["server_managed"] = (
                normalized_server_managed
            )

    for collection_name, _collection in domain.get("collections", {}).items():
        normalized_collection_name = normalizer(collection_name)
        if normalized_collection_name != collection_name:
            normalized_domain["collections"][normalized_collection_name] = (
                normalized_domain["collections"].pop(collection_name)
            )

    return normalized_domain


def _cli_main() -> None:  # pragma: no cover
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(
        description="Convert a QMS JSON schema to a geocomponents dataset YAML."
    )
    parser.add_argument("--uml", required=True, type=Path, help="QMS JSON input file")
    parser.add_argument(
        "--domain", required=True, type=Path, help="Domain YAML input file"
    )
    parser.add_argument("--output", required=True, type=Path, help="YAML output file")
    parser.add_argument(
        "--dataset-name", required=True, help="Dataset identifier (SafeIdentifier)"
    )

    args = parser.parse_args()

    domain = yaml.safe_load(args.domain.read_text(encoding="utf-8"))
    domain = _normalize_domain(domain, _safe_id)
    _validate_domain(domain)
    uml = parse_qms(
        yaml.safe_load(args.uml.read_text(encoding="utf-8")),
        args.dataset_name,
        _safe_id,
        validate_name,
    )
    dataset = combine_uml_and_domain(uml, domain)
    args.output.write_text(dataset, encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    _cli_main()
