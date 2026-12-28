import json
import threading
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from describer import server
from geocomponents.descriptions.loader import load_dataset

QMS = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "geocomponents/tests/fixtures/qms_tiltak_stripped.json"
    ).read_text(encoding="utf-8")
)


@pytest.fixture
def domain():
    return {
        "general": {
            "srid": 5973,
            "has_z": True,
            "id": "identifikasjon.lokalId",
            "server_managed": {"oppdateringsdato": "timestamp_iso"},
        },
        "collections": {"BygningTiltak": {"primary_geometry": "område"}},
    }


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DESCRIPTIONS", tmp_path / "descriptions")
    monkeypatch.setattr(server, "DOMAINS", tmp_path / "domains")
    return tmp_path


@pytest.fixture
def commands(monkeypatch):
    """Docker compose calls, recorded instead of run."""
    calls = []
    monkeypatch.setattr(server, "compose", lambda *args: calls.append(args))
    return calls


def test_inspect_reads_choices_and_suggestions():
    model = server.inspect(QMS)
    building = model["collections"][0]
    assert [(g["name"], g["required"]) for g in building["geometries"]] == [
        ("område", False),
        ("posisjon", False),
    ]
    assert building["references"] == [
        {"property": "beskriverTakform", "target": "BygningKnekklinje"}
    ]
    assert model["id_paths"] == ["identifikasjon.lokalId", "identifikasjon.versjonId"]
    assert "oppdateringsdato" in model["field_paths"]
    assert "oppdateringsdato" in building["field_paths"]


def test_publish_writes_both_files_and_starts_new_schema_empty(
    data, commands, monkeypatch, domain
):
    monkeypatch.setattr(server, "served", lambda: {"FKBTiltak"})
    assert server.publish(QMS, domain) == {"name": "FKBTiltak"}

    dataset = load_dataset(server.DESCRIPTIONS / "FKBTiltak.yaml")
    assert dataset.collections[0].primary_geometry == "område"
    assert dataset.collections[0].relationships[0].property == "beskriverTakform"
    saved_domain = yaml.safe_load((server.DOMAINS / "FKBTiltak.yaml").read_text())
    assert saved_domain["general"] == domain["general"]
    assert commands[1][-1] == 'drop schema if exists "FKBTiltak" cascade'
    assert [call[:2] for call in commands[2:]] == [("run", "--rm"), ("up", "-d")]


def test_publish_refuses_existing_name_without_deploying(
    data, commands, monkeypatch, domain
):
    monkeypatch.setattr(server, "served", lambda: {"FKBTiltak"})
    server.publish(QMS, domain)
    commands.clear()
    with pytest.raises(server.PublishError, match="finnes allerede"):
        server.publish(QMS, domain)
    assert commands == []


def test_invalid_choices_write_nothing(data, commands, domain):
    domain["collections"] = {}
    with pytest.raises(ValueError, match="primary_geometry"):
        server.publish(QMS, domain)
    assert not server.DESCRIPTIONS.exists()
    assert commands == []


def test_failed_deploy_removes_the_new_files(data, monkeypatch, domain):
    def fail(*args):
        if args[0] == "run":
            raise server.PublishError(HTTPStatus.BAD_GATEWAY, "Publisering feilet")

    monkeypatch.setattr(server, "compose", fail)
    with pytest.raises(server.PublishError, match="Publisering feilet"):
        server.publish(QMS, domain)
    assert list(server.DESCRIPTIONS.iterdir()) == []
    assert list(server.DOMAINS.iterdir()) == []


def test_startup_deploys_only_when_a_dataset_is_missing(
    data, commands, monkeypatch, domain
):
    monkeypatch.setattr(server, "served", lambda: {"FKBTiltak"})
    server.publish(QMS, domain)
    commands.clear()
    server.ensure_deployed()
    assert commands == []

    answers = iter([set(), set(), {"FKBTiltak"}])
    monkeypatch.setattr(server, "served", lambda: next(answers))
    monkeypatch.setattr(server.time, "sleep", lambda _seconds: None)
    server.ensure_deployed()
    assert [call[0] for call in commands] == ["run", "up"]


def test_serves_page_and_data_only(data):
    (server.DESCRIPTIONS).mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/describe/datasets") as response:
            assert json.load(response) == {
                "datasets": [],
                "client": f"http://localhost:{server.CLIENT_PORT}/",
            }
        with urllib.request.urlopen(f"{base}/") as response:
            assert b"Datasettbeskriver" in response.read()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"{base}/server.py")
        assert error.value.code == HTTPStatus.NOT_FOUND
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()
