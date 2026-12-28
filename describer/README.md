# Describer

A small browser tool that turns a UML model into a dataset description and publishes it to a local API, ready to explore in the [dev client](../dev-client/README.md).
The interface is in Norwegian.
What it does, and the rules behind it, is in [SPEC.md](SPEC.md).

```bash
uv run --project geocomponents python describer/server.py   # open http://localhost:8081
```

Run it from the repository root, with Docker running.
The describer starts its own database and API (`localhost:8001`, from [compose.yaml](compose.yaml)) and the dev client (`localhost:8082`); do not run `docker compose up` in this folder yourself.

Drop a QMS JSON export on the page, fill in the two steps, and publish.
Datasets are listed on the start page with links to the dev client and to their files:

| File | Content |
| --- | --- |
| `data/descriptions/<name>.yaml` | The dataset description served by the API. |
| `data/domains/<name>.yaml` | The choices, as a [domain file](../geocomponents/docs/reference/domain-file.md) for `geocomponents.convert`. |

`data/` is ignored by git.
To start over, stop the server, then:

```bash
docker compose -f describer/compose.yaml down --volumes
rm -r describer/data
```

## Files

| File | Purpose |
| --- | --- |
| `index.html`, `style.css`, `app.js` | The start page and the dialog. |
| `server.py` | Reads uploads, publishes datasets, and starts the API and the dev client. |
| `compose.yaml` | The database and API, separate from the geocomponents compose project. |
| `test_server.py` | Tests: `uv run --project geocomponents python -m pytest -q describer`. |
