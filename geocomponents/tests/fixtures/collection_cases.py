"""Description-driven cases for the contract suites.

Shared inputs come from the simple and topology fixture datasets.
"""

from __future__ import annotations

from dataclasses import dataclass

from fixtures.description_cache import resolved_datasets

from geocomponents.descriptions.models import ResolvedCollection, ResolvedDataset

DATASETS: tuple[ResolvedDataset, ...] = resolved_datasets()

# Names in the simple fixture: a plain collection and one with an id path.
SIMPLE_DATASET = "EksempelDatasett"
PLAIN = "NårwegiænØbject"
WITH_ID = "with_id"


@dataclass(frozen=True)
class CollectionCase:
    id: str
    dataset: str
    collection: ResolvedCollection


COLLECTION_CASES: list[CollectionCase] = [
    CollectionCase(
        id=(f"{dataset.name.replace('_', '-')}-{collection.name.replace('_', '-')}"),
        dataset=dataset.name,
        collection=collection,
    )
    for dataset in DATASETS
    for collection in dataset.collections
]

SIMPLE_CASES: list[CollectionCase] = [
    case for case in COLLECTION_CASES if case.collection.supports_crud
]
TOPOLOGY_CASES: list[CollectionCase] = [
    case for case in COLLECTION_CASES if not case.collection.supports_crud
]
