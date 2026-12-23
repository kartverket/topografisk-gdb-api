# topografisk-gdb-api

OGC APIs for topographic geodata, built on
[geocomponents](geocomponents/README.md): datasets are described in YAML, and
both the PostGIS schema and the per-dataset
[OGC API — Features](https://ogcapi.ogc.org/features/) services are generated
from those descriptions.

The project is under development.

### Repository layout

- [`models/`](models/) — UML exports, example domain files, and example dataset descriptions for local development.
- [`geocomponents/`](geocomponents/) — the engine. Start with its
  [creating your first dataset](geocomponents/docs/tutorials/first-dataset.md) for learning how you can describe a dataset locally; see [Deploying geocomponents to SKIP](geocomponents/docs/how-to-guides/deploy.md) for deployment.
- [`nibio/`](nibio/) — a NIBIO AR5 database dump with PostGIS topology functions. Not currently used; kept for review during a later topology integration.

### Development

See [Get started developing](geocomponents/docs/how-to-guides/get-started-developing.md) to set up dependencies, commit hooks and tests.

## Attributions

* Diátaxis agent skill by Keith Patton ([GitHub link](https://github.com/keithpatton/diataxis-agent-skill/tree/main)).
