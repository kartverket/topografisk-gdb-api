# Get started developing

Run these commands from the repository root.
You need Git, Python 3.12 or newer, and `uv`.
Install Docker with Compose if you plan to run database-backed tests.
The compose file uses the `imresamu/postgis` image because the official `postgis/postgis` image has no ARM64 build.

Install the geocomponents development dependencies and the repository's commit hooks:

```bash
uv sync --project geocomponents --frozen
uv run --project geocomponents pre-commit install
```

The hooks use the configuration at the repository root and run when you commit.
To run them against all tracked files before committing, use:

```bash
uv run --project geocomponents pre-commit run --all-files
```

See [Run tests locally](run-tests-locally.md) for the test commands and database setup.

The root `Makefile` wraps common commands:

```bash
make lock                      # Refresh the geocomponents lockfile
make install                   # Sync geocomponents dependencies from the lockfile
make docker-up                 # Start PostGIS, apply-schema and the API at http://localhost:8000
make docker-down               # Stop the local compose stack
make docker-delete-db-volumes  # Delete the local Postgres volume
make docker-trivy-scan         # Build and scan the image with the CI Trivy filters
make geocomponents-test        # Run the geocomponents tests
```
