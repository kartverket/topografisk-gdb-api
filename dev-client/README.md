# Dev client

A small browser client for trying out the geocomponents API by hand. It has no build step and no dependencies to install: one HTML page, a few ES modules, [Leaflet](https://leafletjs.com) from a CDN, and a tiny Python proxy.

This is the only human-written paragraph, the app is vibecoded for a quick implementation.

```bash
cd geocomponents && docker compose up --build   # the API on :8000
python3 dev-client/server.py                    # open http://localhost:8080
python3 dev-client/server.py 8001 8080          # other API port / client port
```

Choose a dataset and then a collection (or process) at the top of the left panel. The client learns everything from the API: datasets from `/datasets`, collections and processes by following links, forms from each collection's `/schema`, and buttons from the methods the server allows. Click any feature on the map for a popup with its collection and id; *Show info* opens it in the panel, and *Copy* copies the id. A link field has a *Pick* button: click a feature of the linked collection to add its id. What it does, and the rule behind it, is in [SPEC.md](SPEC.md).

## Files

| File | Purpose |
| --- | --- |
| `js/app.js` | The panel and its modes: choose, browse, create, edit, run a process, show responses. |
| `js/api.js` | All calls to the API: discovery, schema, allowed methods, reading and writing. |
| `js/form.js` | Builds a form from a JSON schema and reads it back as properties or a merge patch. |
| `js/map.js` | The map layers per collection, and the editor for drawing and reshaping geometries. |
| `js/ogc.js` | What the standards define: link relations, Part 5 roles and geometry formats, GeoJSON structure. |
| `server.py` | Serves the client and forwards `/api/*` to the API. |

## Why a proxy and not just `http.server`

An unhandled exception in a mounted pygeoapi app gives a 500 **without CORS headers**: the CORS middleware is skipped when the exception bubbles all the way out. The browser then blocks the whole response, and the client only sees "NetworkError", never the status code.

With the proxy everything is same-origin, so errors show up as they are.
