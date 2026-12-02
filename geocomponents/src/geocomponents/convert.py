import yaml

from geocomponents.descriptions.loader import ResolvedDataset, resolve_dataset
from geocomponents.descriptions.models import DatasetDef, DomainDef, ParsedUML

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
# Functions
# ---------------------------------------------------------------------------


def _build_dat_lookup(data: dict) -> dict[str, dict]:
    """UUID → DAT entry map for fast lookup."""
    return {entry["UUID"]: entry for entry in data.get("DefaultAttributeTypes", [])}


def _convert_attr(
    attr: dict,
    dat_by_uuid: dict[str, dict],
    codelists: dict[str, dict],  # name → codelist dict; mutated
) -> dict | None:
    """Convert one QMS AttributeType entry to a geocomponents field dict.

    Returns None when the type is unknown or the attribute should be omitted.
    Codelists discovered are registered into *codelists* (keyed by name, deduped).
    """
    qms_type = attr.get("Type", "")
    name = attr["Name"]
    required = attr.get("MultiplicityMin", 0) >= 1

    if qms_type == "CodeList":
        dat = dat_by_uuid.get(attr.get("UUID", ""))
        if dat and dat.get("CodeList"):
            cl_name = dat["TypeName"]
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
            sf = _convert_attr(sub, dat_by_uuid, codelists)
            if sf:
                sub_fields.append(sf)
        fld = {"name": name, "type": "object"}
        if required:
            fld["required"] = True
        fld["fields"] = sub_fields
        return fld

    geocomponents_type = _QMS_SCALAR_TYPES.get(qms_type)
    if geocomponents_type is None:
        raise ValueError(f"Unknown QMS type: {qms_type}")
    fld = {"name": name, "type": geocomponents_type}
    if required:
        fld["required"] = True
    return fld


def _convert_feature_type(
    ft: dict,
    dat_by_uuid: dict[str, dict],
    codelists: dict[str, dict],
) -> dict:
    """Convert one QMS FeatureType to a geocomponents collection dict."""
    coll_name = ft["Name"]
    description = ft.get("Description", "")

    geo_types = ft.get("GeometryTypes")
    if geo_types is None:
        raise ValueError(f"FeatureType {coll_name} has no GeometryTypes")
    gm_type = geo_types[0]["Type"]
    geom_type = _GM_TO_GEOCOMPONENTS.get(gm_type)

    fields: list[dict] = []
    outward_identifier: str | None = None
    server_managed: dict[str, str] = {}

    for attr in ft.get("AttributeTypes", []):
        fld = _convert_attr(attr, dat_by_uuid, codelists)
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
) -> ParsedUML:
    dat_by_uuid = _build_dat_lookup(data)
    codelists: dict[str, dict] = {}
    collections = []

    for ft in data.get("FeatureTypes", []):
        collections.append(_convert_feature_type(ft, dat_by_uuid, codelists))

    obj_katalog: dict = data.get("Objektkatalog", {})
    title = obj_katalog.get("ObjektkatalogFullstendigNavn") or obj_katalog.get(
        "Kortnavn"
    )
    version = obj_katalog.get("Versjon", "")
    description = f"{title} {version}".strip() if version else title

    return ParsedUML(
        name=obj_katalog.get("Kortnavn"),
        title=title,
        description=description,
        collections=collections,
        codelists=list(codelists.values()),
    )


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


def _find_domain_collections_not_in_uml(uml: ParsedUML, domain: dict) -> list[str]:
    domain_collections = domain.get("collections", {})
    uml_collections = {collection["name"] for collection in uml.collections}
    return [name for name in domain_collections if name not in uml_collections]


def combine_uml_and_domain(uml: dict, domain: dict) -> ResolvedDataset:
    missing_collections = _find_domain_collections_not_in_uml(uml, domain)
    if missing_collections:
        raise ValueError(
            f"Some domain collections do not exist in the UML: {missing_collections}"
        )

    dataset = uml.__dict__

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

    validated_dataset = DatasetDef.model_validate(dataset)
    resolve_dataset(validated_dataset)

    return dataset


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

    args = parser.parse_args()

    domain = yaml.safe_load(args.domain.read_text(encoding="utf-8"))
    _validate_domain(domain)
    uml = parse_qms(yaml.safe_load(args.uml.read_text(encoding="utf-8")))
    dataset = combine_uml_and_domain(uml, domain)
    args.output.write_text(
        yaml.dump(
            dataset, allow_unicode=True, sort_keys=False, default_flow_style=False
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":  # pragma: no cover
    _cli_main()
