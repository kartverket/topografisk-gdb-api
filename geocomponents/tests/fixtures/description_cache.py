"""The fixture datasets every DB-backed suite shares, parsed once."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from geocomponents.descriptions.loader import load_dataset, resolve_dataset
from geocomponents.descriptions.models import ResolvedDataset

FIXTURES_DIR = Path(__file__).resolve().parent
FIXTURE_FILES = ("simple_features.yaml", "topology_fixture.yaml")


@cache
def resolved_datasets() -> tuple[ResolvedDataset, ...]:
    return tuple(
        resolve_dataset(load_dataset(FIXTURES_DIR / name)) for name in FIXTURE_FILES
    )


def resolved_dataset(name: str) -> ResolvedDataset:
    return next(dataset for dataset in resolved_datasets() if dataset.name == name)
