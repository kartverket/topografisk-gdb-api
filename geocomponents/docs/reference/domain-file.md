# Domain file for dataset enrichment

| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `general` | mapping | Required | Settings applied to every dataset collection. |
| `collections` | mapping of collection names to settings | Optional; no collection-specific settings | Settings for individual dataset collections. Each name must exist in the dataset. |

## `general`


| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `srid` | integer | Required | Dataset spatial reference identifier. |
| `has_z` | boolean | Required | Whether a collection has a z dimension. |
| `outward_identifier` | field path | Optional; no identifier | The path to the identifier of the items in a collection, applied to every collection in the dataset. |
| `server_managed` | mapping of field paths to tokens | Optional; empty mapping | Server-managed fields applied to every collection in the dataset. |

## `collections`

Collections which exist in the dataset. Each collection can have the following attributes:

| Key | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `outward_identifier` | field path | Optional; uses `general.outward_identifier` if present | Sets the outward identifier for this collection. |
| `server_managed` | mapping of field paths to tokens | Optional; empty mapping | Adds server-managed fields for this collection. |

The same `server_managed` field path cannot appear in both `general` and a collection. Paths within either mapping must also be distinct ignoring case. Collection names must be distinct ignoring case.

## Field paths and tokens

Field paths use a top-level UML attribute name (`oppdateringsdato`) or a dot-separated nested attribute (`identifikasjon.lokalId`). They must name attributes in each collection to which they apply; `general` paths therefore must exist in every generated collection. Each path component follows the [field naming rules](./dataset-and-collection-names.md). Attribute spelling is case-sensitive.

For more information on server-managed fields, see [Server-managed fields](./server-managed-fields.md).

## Example

This domain file declares global geometry settings and server-managed timestamps, and an identifier for one dataset feature type:

```yaml
general:
  srid: 25833
  has_z: true
  server_managed:
    metadata.oppdatert: timestamp_iso
collections:
  linjeobjekt:
    outward_identifier: identifikasjon.id
    server_managed:
      metadata.versjon: timestamp_iso
```

The dataset must contain `linjeobjekt` and the referenced attributes. The global `metadata.oppdatert` path must exist in every feature type in that dataset.
