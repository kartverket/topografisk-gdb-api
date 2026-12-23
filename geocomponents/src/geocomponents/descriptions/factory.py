"""Combine parsed UML data and domain settings into a dataset."""

from __future__ import annotations

from dataclasses import dataclass

from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import (
    CodeList,
    DatasetDef,
    DomainDef,
    FieldDef,
    GeometryType,
    RelationshipDef,
)


@dataclass(frozen=True)
class UMLGeometry:
    name: str
    type: GeometryType
    required: bool


@dataclass(frozen=True)
class UMLCollection:
    name: str
    title: str
    description: str
    geometries: list[UMLGeometry]
    fields: list[FieldDef]
    relationships: list[RelationshipDef]


@dataclass(frozen=True)
class ParsedUML:
    """UML metadata before coordinate, identifier, and primary-geometry choices."""

    name: str
    title: str
    description: str
    collections: list[UMLCollection]
    codelists: list[CodeList]


def build_dataset_description(uml: ParsedUML, domain: DomainDef) -> DatasetDef:
    """Apply domain settings and resolve the complete dataset description."""
    collection_names = {collection.name for collection in uml.collections}
    unknown = set(domain.collections) - collection_names
    if unknown:
        raise ValueError(f"domain references unknown collection(s) {sorted(unknown)}")

    collections = []
    for collection in uml.collections:
        settings = domain.collections.get(collection.name)
        combined: dict = {
            "name": collection.name,
            "title": collection.title,
            "description": collection.description,
            "geometries": [
                {
                    "name": geometry.name,
                    "type": geometry.type,
                    "required": geometry.required,
                    "has_z": domain.general.has_z,
                }
                for geometry in collection.geometries
            ],
            "fields": [
                field.model_dump(exclude_unset=True) for field in collection.fields
            ],
            "relationships": [
                relationship.model_dump(exclude_unset=True)
                for relationship in collection.relationships
            ],
        }
        if settings is not None and settings.primary_geometry is not None:
            combined["primary_geometry"] = settings.primary_geometry
        identifier = domain.general.id or (
            settings.id if settings is not None else None
        )
        if identifier is not None:
            combined["id"] = identifier
        managed = {
            **domain.general.server_managed,
            **(settings.server_managed if settings is not None else {}),
        }
        if managed:
            combined["server_managed"] = managed
        collections.append(combined)

    dataset = DatasetDef.model_validate(
        {
            "name": uml.name,
            "title": uml.title,
            "description": uml.description,
            "srid": domain.general.srid,
            "collections": collections,
            "codelists": [codelist.model_dump() for codelist in uml.codelists],
        }
    )
    resolve_dataset(dataset)
    return dataset
