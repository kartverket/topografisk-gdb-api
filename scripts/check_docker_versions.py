"""Fail when shared container image version anchors drift.

The local compose stack started by `make docker-up` is the primary developer
entrypoint, so CI should use the same PostGIS image version. We also keep the
Python builder and runtime images aligned in the geocomponents Dockerfile.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_text(relative_path: str) -> str:
    return (ROOT / relative_path).read_text()


def extract(pattern: str, relative_path: str, label: str) -> str:
    match = re.search(pattern, read_text(relative_path), re.MULTILINE)
    if not match:
        sys.exit(f"could not find {label} in {relative_path}")
    return match.group(1)


failures: list[str] = []

compose_postgis = extract(
    r"image:\s*imresamu/postgis:([^\s]+)",
    "geocomponents/docker-compose.yml",
    "compose PostGIS image",
)
ci_postgis = extract(
    r"services:\s*\n\s*db:\s*\n\s*image:\s*imresamu/postgis:([^\s]+)",
    ".github/workflows/ci.yml",
    "CI PostGIS image",
)
if compose_postgis != ci_postgis:
    failures.append(
        "PostGIS mismatch: "
        f"geocomponents/docker-compose.yml={compose_postgis}, "
        f".github/workflows/ci.yml={ci_postgis}"
    )

dockerfile = "geocomponents/Dockerfile"
builder_python = extract(
    r"FROM\s+python:([^\s]+)\s+AS\s+builder", dockerfile, "Python builder image"
)
runtime_python = extract(
    r"FROM\s+python:([^\s]+)\s+AS\s+runtime", dockerfile, "Python runtime image"
)
if builder_python != runtime_python:
    failures.append(
        f"{dockerfile}: python builder {builder_python} != runtime {runtime_python}"
    )

if failures:
    sys.exit("container image version drift:\n- " + "\n- ".join(failures))
