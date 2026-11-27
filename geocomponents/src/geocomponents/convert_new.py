import yaml

from geocomponents.descriptions.models import DomainDef
from geocomponents.descriptions.naming import validate_name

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

# DAT TypeName → scalar server_managed token for top-level fields.
_DAT_SCALAR_SERVER_MANAGED: dict[str, str] = {
    "oppdateringsdato": "timestamp_iso",
}

# DAT TypeName that triggers the FKB outward_identifier / versjonId convention.
_FKB_IDENTIFIKASJON_TYPENAME = "Identifikasjon"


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
) -> dict | None:
    """Convert one QMS AttributeType entry to a geocomponents field dict.

    Returns None when the type is unknown or the attribute should be omitted.
    Codelists discovered are registered into *codelists* (keyed by name, deduped).
    """
    qms_type = attr.get("Type", "")
    name = validate_name(attr["Name"])
    required = attr.get("MultiplicityMin", 0) >= 1

    if qms_type == "CodeList":
        dat = dat_by_uuid.get(attr.get("UUID", ""))
        if dat and dat.get("CodeList"):
            cl_name = validate_name(dat["TypeName"])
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
        return None
    fld = {"name": name, "type": geocomponents_type}
    if required:
        fld["required"] = True
    return fld


def _convert_feature_type(
    ft: dict,
    dat_by_uuid: dict[str, dict],
    srid: int,
    codelists: dict[str, dict],
    has_z: bool,
) -> dict:
    """Convert one QMS FeatureType to a geocomponents collection dict."""
    coll_name = validate_name(ft["Name"])
    description = ft.get("Description", "")

    geo_types = ft.get("GeometryTypes", [])
    gm_type = geo_types[0]["Type"] if geo_types else "GM_Curve"
    geom_type = _GM_TO_GEOCOMPONENTS.get(gm_type, "LineString")

    fields: list[dict] = []
    outward_identifier: str | None = None
    server_managed: dict[str, str] = {}

    for attr in ft.get("AttributeTypes", []):
        qms_type = attr.get("Type", "")
        attr_name = validate_name(attr["Name"])
        dat = dat_by_uuid.get(attr.get("UUID", ""))

        # Top-level scalar fields managed by the server (e.g. oppdateringsdato).
        if dat and dat.get("TypeName") in _DAT_SCALAR_SERVER_MANAGED:
            server_managed[attr_name] = _DAT_SCALAR_SERVER_MANAGED[dat["TypeName"]]
            fld = _convert_attr(attr, dat_by_uuid, codelists)
            if fld:
                fields.append(fld)
            continue

        # FKB Identifikasjon struct → outward_identifier + server_managed versjonid.
        if (
            qms_type == "Struct"
            and dat
            and dat.get("TypeName") == _FKB_IDENTIFIKASJON_TYPENAME
        ):
            outward_identifier = f"{attr_name}.lokalid"
            server_managed[f"{attr_name}.versjonid"] = "timestamp_iso"
            fld = _convert_attr(attr, dat_by_uuid, codelists)
            if fld:
                fields.append(fld)
            continue

        fld = _convert_attr(attr, dat_by_uuid, codelists)
        if fld:
            fields.append(fld)

    coll: dict = {
        "name": coll_name,
        "title": ft["Name"],
        "description": description,
        "geometry": {"type": geom_type, "srid": srid, "has_z": has_z},
    }
    if outward_identifier:
        coll["outward_identifier"] = outward_identifier
    if server_managed:
        coll["server_managed"] = server_managed
    coll["fields"] = fields
    return coll


def parse_qms(data: dict, dataset_name: str, srid: int, has_z: bool) -> str:
    dat_by_uuid = _build_dat_lookup(data)
    codelists: dict[str, dict] = {}
    collections = []

    for ft in data.get("FeatureTypes", []):
        collections.append(
            _convert_feature_type(ft, dat_by_uuid, srid, codelists, has_z)
        )

    obj_katalog = data.get("Objektkatalog", {})
    title = obj_katalog.get("ObjektkatalogFullstendigNavn") or dataset_name
    version = obj_katalog.get("Versjon", "")
    description = f"{title} {version}".strip() if version else title

    dataset: dict = {
        "name": dataset_name,
        "title": title,
        "description": description,
        "collections": collections,
        "codelists": list(codelists.values()),
    }
    return yaml.dump(
        dataset, allow_unicode=True, sort_keys=False, default_flow_style=False
    )


def _validate_domain(domain: dict) -> None:
    validated_model = DomainDef.model_validate(domain)
    if validated_model:
        print("Domain validated successfully.")  # noqa: T201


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
    _validate_domain(domain)
    domainless_dataset = parse_qms(
        yaml.safe_load(args.uml.read_text(encoding="utf-8")),
        args.dataset_name,
        srid=4326,
        has_z=False,
    )
    args.output.write_text(domainless_dataset, encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    _cli_main()
