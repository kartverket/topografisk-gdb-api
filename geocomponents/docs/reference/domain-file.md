# Domain files for UML models

A domain file supplies dataset settings that cannot be read from a UML model.
The converter combines it with UML feature types, attributes, geometries, code
lists, and navigable roles, then validates the resulting dataset description.
Repository examples are in `models/example-domain/`.

| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `general` | mapping | Required | Settings applied to every collection. |
| `collections` | mapping from UML collection name to settings | Optional; empty | Collection specific settings. |

Unknown keys and collection names are rejected. Collection names must be distinct
ignoring case, and must match the UML spelling exactly.

## `general`

| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `srid` | integer | Required | Dataset coordinate reference system. |
| `has_z` | boolean | Required | Z dimension for every geometry in every collection. |
| `id` | field path | Optional; no path | [Feature ID field](./collection-descriptions.md) in every collection. |
| `server_managed` | mapping of field paths to tokens | Optional; empty | [Server-managed fields](./server-managed-fields.md) in every collection. |

## `collections`

| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `primary_geometry` | UML geometry name | Required for collections with several geometries; otherwise defaults to the only geometry | Geometry presented as GeoJSON `geometry`. |
| `id` | field path | Optional; no path | Feature ID field for this collection; cannot also be declared under `general`. |
| `server_managed` | mapping of field paths to tokens | Optional; empty | Additional server-managed fields for this collection. |

Field paths use exact UML names, including case, and dot-separated components for
nested fields such as `identifikasjon.lokalId`. Each component follows the
[field naming rules](./dataset-and-collection-names.md). A `general` path must
exist in every collection; a collection path must exist in its collection.
Server-managed paths cannot repeat, ignoring case, within a setting or across
`general` and the same collection.

## Example

```yaml
general:
  srid: 5973
  has_z: true
  id: identifikasjon.lokalId
  server_managed:
    identifikasjon.versjonId: timestamp_iso
    oppdateringsdato: timestamp_iso
collections:
  BygningTiltak:
    primary_geometry: område
  SamferdselTiltak:
    primary_geometry: område
  AndreTiltak:
    primary_geometry: område
```
