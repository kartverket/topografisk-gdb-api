# Server-managed fields

Collections can declare field values supplied by the server rather than stored directly from client input.
The supplied fields are declared using paths where nested objects are separated by dots, as shown in the [example](#example).

| Collection key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `server_managed` | map | Field paths mapped to tokens listed below | Optional; empty map | Each path names a field; each token selects a server-supplied value from the table below. |

The supported `server_managed` tokens are:

| Token | Behavior |
| --- | --- |
| `timestamp_iso` | Replaces the client value with the current timestamp on write. |

## Example

```yaml
fields:
  - name: identifikasjon
    type: object
    fields:
      - name: lokalid
        type: string
      - name: versjonid
        type: string
  - name: oppdateringsdato
    type: timestamp
id: identifikasjon.lokalid
server_managed:
  identifikasjon.versjonid: timestamp_iso
  oppdateringsdato: timestamp_iso
```

Here `identifikasjon.versjonid` is a key in the `identifikasjon` object, while `oppdateringsdato` is a top-level scalar field.

The collection key `id` is described in [collection descriptions](./collection-descriptions.md).
For a feature with ID `00000000-0000-0000-0000-00000000000a`, a read response projects the ID into `properties.identifikasjon.lokalid` as well as the top-level GeoJSON `id`.
