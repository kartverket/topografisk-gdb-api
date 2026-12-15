# Architecture

geocomponents has two entry points that meet in the database.
`apply-schema` turns dataset descriptions into tables and SQL functions.
`serve` turns the same descriptions into OGC APIs that call those functions.

```mermaid
flowchart LR
  YAML["Dataset descriptions<br/>(YAML)"]

  subgraph apply["apply-schema"]
    LOAD1["descriptions/<br/>load and resolve"]
    PLAN["schema/<br/>schema plan"]
  end

  subgraph db["PostGIS"]
    TABLES[("Dataset tables")]
    FUNCS["ogc.feature_*<br/>ogc.transaction<br/>ogc.schema"]
  end

  subgraph serve["serve"]
    LOAD2["descriptions/<br/>load and resolve"]
    GW["gateway/<br/>/datasets, /healthz"]
    PYG["api/ PygeoapiProvider<br/>one OGC API per dataset"]
    DBF["api/ DbFunctionProvider"]
  end

  CLIENT["Clients"]

  YAML --> LOAD1 --> PLAN -->|"DDL and functions"| db
  YAML --> LOAD2 --> GW --> PYG --> DBF
  PYG -->|"logical schemas at startup"| FUNCS
  DBF -->|"feature reads and writes"| FUNCS
  FUNCS --> TABLES
  CLIENT --> GW
```

The database is the boundary between the two sides.
The API never names a table; it calls a fixed set of `ogc.*` functions with dataset and collection identifiers, and the generated functions route to the right table.
This keeps write validation in one place, so every client gets the same rules regardless of how it reaches the data.

The descriptions still matter to `serve`: they decide which datasets and collections are mounted and how they are configured.
The advertised schemas, however, come from `ogc.schema`, so they describe what the database currently enforces.
See [From descriptions to database and API](./from-descriptions-to-api.md) for how each component contributes and what happens when a description changes.
