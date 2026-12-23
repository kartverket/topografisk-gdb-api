"""Description-driven cases for the contract suites.

Shared inputs come from the simple fixture dataset.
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
