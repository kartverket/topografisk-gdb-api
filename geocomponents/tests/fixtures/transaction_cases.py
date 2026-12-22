"""Named rejection cases for ogc.transaction contract tests."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from fixtures.collection_cases import COLLECTION_CASES, PLAIN, SIMPLE_DATASET
from fixtures.features import sample_feature

PLAIN_COLLECTION = next(
    case.collection
    for case in COLLECTION_CASES
    if case.dataset == SIMPLE_DATASET and case.collection.name == PLAIN
)


@dataclass(frozen=True)
class RejectedItem:
    index: int
    action: str | None
    collection: str | None
    id_is_null: bool
    sqlstate: str


@dataclass(frozen=True)
class RejectionCase:
    id: str
    preceding_ok_items: int
    failing_item: dict
    expected: RejectedItem


@dataclass(frozen=True)
class MalformedDocumentCase:
    id: str
    document: dict


REJECTION_CASES = [
    RejectionCase(
        "missing-action-key-after-success",
        1,
        {"collection": PLAIN},
        RejectedItem(1, None, PLAIN, True, "P0001"),
    ),
    RejectionCase(
        "null-action-after-success",
        1,
        {"action": None, "collection": PLAIN},
        RejectedItem(1, None, PLAIN, True, "P0001"),
    ),
    RejectionCase(
        "unknown-verb-after-success",
        1,
        {"action": "bogus", "collection": PLAIN},
        RejectedItem(1, "bogus", PLAIN, True, "P0001"),
    ),
    RejectionCase(
        "unknown-collection-after-success",
        1,
        {
            "action": "insert",
            "collection": "bogus-collection",
            "feature": sample_feature(
                PLAIN_COLLECTION,
                fid=uuid4(),
                properties={
                    "feltØ": "unknown-collection",
                    "egenskaper": {"verdiÅ": 150},
                },
            ),
        },
        RejectedItem(1, "insert", "bogus-collection", False, "P0001"),
    ),
    RejectionCase(
        "malformed-geometry-string",
        1,
        {
            "action": "insert",
            "collection": PLAIN,
            "feature": sample_feature(
                PLAIN_COLLECTION,
                geometry="nonsense",
                properties={
                    "feltØ": "bad-geometry-string",
                    "egenskaper": {"verdiÅ": 160},
                },
            ),
        },
        RejectedItem(1, "insert", PLAIN, True, "P0001"),
    ),
    RejectionCase(
        "postgis-rejects-geojson-object",
        1,
        {
            "action": "insert",
            "collection": PLAIN,
            "feature": sample_feature(
                PLAIN_COLLECTION,
                geometry={
                    "type": PLAIN_COLLECTION.geometry(
                        PLAIN_COLLECTION.primary_geometry
                    ).geometry_type,
                    "coordinates": "nonsense",
                },
                properties={"feltØ": "bad-geometry", "egenskaper": {"verdiÅ": 170}},
            ),
        },
        RejectedItem(1, "insert", PLAIN, True, "XX000"),
    ),
    RejectionCase(
        "delete-of-nonexistent-id",
        1,
        {
            "action": "delete",
            "collection": PLAIN,
            "id": str(uuid4()),
        },
        RejectedItem(1, "delete", PLAIN, False, "P0001"),
    ),
]

MALFORMED_DOCUMENT_CASES = [
    MalformedDocumentCase(
        "missing-semantic",
        {"transaction": []},
    ),
    MalformedDocumentCase(
        "wrong-semantic",
        {"semantic": "batch", "transaction": []},
    ),
    MalformedDocumentCase(
        "transaction-not-an-array",
        {"semantic": "atomic", "transaction": {}},
    ),
]
