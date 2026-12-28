"""Serve the dataset describer and publish its datasets (see SPEC.md).

uv run --project geocomponents python describer/server.py
"""

from __future__ import annotations

import importlib.util
import json
import logging
import pathlib
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import yaml

from geocomponents.convert import convert_qms, parse_qms_json
from geocomponents.descriptions.loader import load_dataset
from geocomponents.descriptions.models import DomainDef, FieldDef

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE / "data"
DESCRIPTIONS = DATA / "descriptions"
DOMAINS = DATA / "domains"
COMPOSE = ("docker", "compose", "-f", str(HERE / "compose.yaml"))
PORT, CLIENT_PORT, API_PORT = 8081, 8082, 8001
API = f"http://127.0.0.1:{API_PORT}"
MAX_UPLOAD = 20 * 1024 * 1024
READY_SECONDS = 30
PAGE = {"/", "/index.html", "/app.js", "/style.css"}
LOG = logging.getLogger("describer")


class PublishError(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


def leaf_paths(fields: list[FieldDef], prefix: str = ""):
    """(path, field) for every field, looking at most one object deep."""
    for field in fields:
        if field.type == "object" and not prefix:
            yield from leaf_paths(field.fields, f"{field.name}.")
        else:
            yield f"{prefix}{field.name}", field


def id_paths(fields: list[FieldDef]) -> set[str]:
    return {
        path
        for path, field in leaf_paths(fields)
        if field.type in {"string", "uuid"}
        and not field.codelist
        and not field.max_length
    }


def inspect(qms: dict) -> dict:
    """What the dialog needs from a QMS export: geometries, fields, references."""
    model = parse_qms_json(qms)
    collections = [
        {
            "name": collection.name,
            "geometries": [
                {"name": g.name, "type": g.type, "required": g.required}
                for g in collection.geometries
            ],
            "id_paths": sorted(id_paths(collection.fields)),
            "field_paths": sorted(path for path, _ in leaf_paths(collection.fields)),
            "references": [
                {"property": rel.property, "target": rel.target}
                for rel in collection.relationships
            ],
        }
        for collection in model.collections
    ]

    def shared(key):
        sets = [set(c[key]) for c in collections]
        return sorted(set.intersection(*sets)) if sets else []

    return {
        "name": model.name,
        "title": model.title,
        "collections": collections,
        "id_paths": shared("id_paths"),
        "field_paths": shared("field_paths"),
    }


def saved() -> list[dict]:
    return [
        {"name": dataset.name, "title": dataset.title or dataset.name}
        for dataset in map(load_dataset, sorted(DESCRIPTIONS.glob("*.yaml")))
    ]


def served() -> set[str]:
    try:
        with urllib.request.urlopen(f"{API}/datasets", timeout=2) as response:  # noqa: S310 - API is a fixed http://127.0.0.1 URL
            return {dataset["id"] for dataset in json.load(response)["datasets"]}
    except (OSError, ValueError, KeyError):
        return set()


def compose(*args: str) -> None:
    command = (*COMPOSE, *args)
    try:
        subprocess.run(  # noqa: S603 - fixed docker compose command; the only variable is a validated dataset name
            command, check=True, capture_output=True, text=True, timeout=600
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        detail = (error.stderr or error.stdout or str(error)).strip()[-3000:]
        LOG.error("%s failed:\n%s", " ".join(command), detail)
        raise PublishError(
            HTTPStatus.BAD_GATEWAY, f"Publisering feilet:\n{detail}"
        ) from error


def deploy(new: str | None = None) -> None:
    """Apply every saved description and restart the API; `new` starts from an empty schema."""
    if new:
        compose("up", "-d", "--wait", "db")
        sql = f'drop schema if exists "{new}" cascade'  # a validated dataset name
        compose("exec", "-T", "db", "psql", "-U", "geocomponents", "-c", sql)
    compose("run", "--rm", "migrate")
    compose("up", "-d", "--force-recreate", "api")
    expected = {dataset["name"] for dataset in saved()}
    deadline = time.monotonic() + READY_SECONDS
    while not expected <= served():
        if time.monotonic() > deadline:
            raise PublishError(
                HTTPStatus.BAD_GATEWAY, "API-et svarte ikke med alle datasettene."
            )
        time.sleep(0.5)


def publish(qms: dict, domain: dict) -> dict:
    settings = DomainDef.model_validate(domain)
    description = convert_qms(qms, settings.model_dump(exclude_none=True))
    name = yaml.safe_load(description)["name"]
    if any(d["name"].casefold() == name.casefold() for d in saved()):
        raise PublishError(HTTPStatus.CONFLICT, f"Datasettet {name} finnes allerede.")
    files = {
        DESCRIPTIONS / f"{name}.yaml": description,
        DOMAINS / f"{name}.yaml": yaml.safe_dump(
            settings.model_dump(exclude_none=True, exclude_unset=True),
            allow_unicode=True,
            sort_keys=False,
        ),
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    try:
        deploy(new=name)
    except PublishError:
        for path in files:
            path.unlink(missing_ok=True)
        raise
    return {"name": name}


class Handler(SimpleHTTPRequestHandler):
    publishing = threading.Lock()
    extensions_map: ClassVar[dict[str, str]] = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".yaml": "text/plain; charset=utf-8",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(HERE), **kwargs)

    def do_GET(self):
        if self.path == "/describe/datasets":
            client = f"http://localhost:{CLIENT_PORT}/"
            return self.reply(HTTPStatus.OK, {"datasets": saved(), "client": client})
        if self.path in PAGE or self.path.startswith("/data/"):
            return super().do_GET()
        return self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        actions = {"/describe/inspect": self.inspect, "/describe/publish": self.publish}
        if self.path not in actions:
            return self.send_error(HTTPStatus.NOT_FOUND)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_UPLOAD:
                raise PublishError(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    "Filen er for stor (maks 20 MB).",
                )
            return self.reply(
                HTTPStatus.OK, actions[self.path](json.loads(self.rfile.read(length)))
            )
        except PublishError as error:
            return self.reply(error.status, {"error": str(error)})
        except (ValueError, KeyError, TypeError) as error:
            return self.reply(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})

    def inspect(self, body):
        return inspect(body["qms"])

    def publish(self, body):
        with self.publishing:
            return publish(body["qms"], body["domain"])

    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass


def start_dev_client() -> ThreadingHTTPServer:
    """Run the dev client's own server, forwarding to this describer's API."""
    path = HERE.parent / "dev-client" / "server.py"
    spec = importlib.util.spec_from_file_location("dev_client_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.API = API
    server = ThreadingHTTPServer(("127.0.0.1", CLIENT_PORT), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def ensure_deployed() -> None:
    """Deploy at startup unless the API already lists every saved dataset."""
    expected = {dataset["name"] for dataset in saved()}
    if not expected or expected <= served():
        return
    LOG.info("Publiserer %s …", ", ".join(sorted(expected)))
    try:
        deploy()
    except PublishError as error:
        LOG.error("%s", error)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ensure_deployed()
    start_dev_client()
    LOG.info(
        "Beskriver: http://localhost:%d   utviklingsklient: http://localhost:%d",
        PORT,
        CLIENT_PORT,
    )
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
