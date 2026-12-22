# Public database API

geocomponents creates the `ogc.*` PostgreSQL functions for reading and writing data when applying dataset descriptions.
Call them with the dataset and collection names from those descriptions to read or write GeoJSON features.
Callers do not need to know which tables or generated functions store the features.

## Collection schemas

| Function | Arguments | Operation | Returns |
| --- | --- | --- | --- |
| `ogc.schema` | `dataset text, collection text` | Build a collection's logical schema. | `jsonb` JSON Schema |

The schema is based on the OGC Features Schemas Standard draft and gives a JSON Schema 2020-12 object with `type: object`, `properties`, and `required` when any property is required.

| Schema keyword | Value |
| --- | --- |
| `type`, `format`, `maxLength` | From the applied column type; nested fields use their declared type. |
| `format: geometry-<type>` | Geometry properties, without `type`. |
| `enum` | Codelist values. |
| `x-ogc-role: id` | The field at the collection's [`id` path](./collection-descriptions.md) when it declares one, otherwise `id`. |
| `x-ogc-role: primary-geometry` | The primary geometry; other geometries have no role. |
| `x-ogc-role: reference`, `x-ogc-collectionId` | Items of a relationship property, an array of UUIDs. |
| `readOnly: true` | Properties that write functions do not accept: server-managed fields and derived geometry. |
| `required` | Properties clients must send: not nullable and not filled by the server. Nested objects list their own `required`. |
| `additionalProperties: false` | Declared nested objects. |

Optional properties are left out of `required`; property types never include `null`.

## Read features

| Function | Arguments | Operation | Returns |
| --- | --- | --- | --- |
| `ogc.feature_items` | `dataset text, collection text, bbox float8[] = NULL, lim int = 10, off int = 0, with_matched boolean = true, crs int = NULL` | List features in a collection, optionally filtering by bounding box and paginating with limit and offset. | `jsonb` GeoJSON FeatureCollection |
| `ogc.feature_item` | `dataset text, collection text, fid uuid, crs int = NULL` | Get a feature by its ID. | `jsonb` GeoJSON Feature, or `NULL` if absent |

`bbox` is in the dataset's storage CRS and filters on the primary geometry.
GeoJSON features carry the primary geometry in `geometry` and other geometries in `properties`.
`crs` is the EPSG SRID to return geometries in; `NULL` returns the storage CRS.

## Write features

| Function | Arguments | Operation | Returns |
| --- | --- | --- | --- |
| `ogc.feature_create` | `dataset text, collection text, feature jsonb, content_crs int = NULL` | Add a feature to a collection. | `uuid` of the created feature |
| `ogc.feature_replace` | `dataset text, collection text, fid uuid, feature jsonb, content_crs int = NULL` | Replace a feature's content by ID. | `boolean`: whether the feature was found and replaced |
| `ogc.feature_update` | `dataset text, collection text, fid uuid, feature jsonb, content_crs int = NULL` | Update only fields supplied in the feature. | `boolean`: whether the feature was found and updated |
| `ogc.feature_delete` | `dataset text, collection text, fid uuid` | Remove a feature by ID. | `boolean`: whether the feature was found and deleted |

`content_crs` is the EPSG SRID of the feature's coordinates; `NULL` means the storage CRS.
Geometries are stored in the storage CRS.
Coordinates that cannot be transformed from `content_crs` raise `P0001`.

`feature_create`, `feature_replace`, `feature_update`, and `feature_delete` are single-feature operations for collections with `feature_model: simple` (the default).
OGC API Features Part 4 permits a server to either use or ignore an ID supplied in a POST create body.
`feature_create` either uses a supplied id or generates a UUID if none is supplied.
A user can supply id via GeoJSON `id` or at the collection's `id` path; if both are supplied, they must match.
On replace and update, a value at the id path is optional but must equal fid; the feature ID cannot change.
For HTTP PUT, the resource ID comes from the URL, `feature_replace` receives that ID separately as `fid`.

Direct writes to `feature_model: topology` collections are rejected.

## Transactions

`ogc.transaction(dataset text, document jsonb)` applies changes across multiple features, necessary for topology updates.
See [transactions](./transactions.md) for the current atomic document and report format.
