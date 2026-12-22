"""Black-box DB contract for ``ogc.transaction``.

These tests call ONLY the public ``ogc.*`` database functions with OGC
identifiers ``(dataset, collection)`` and observe state through
``ogc.feature_item``. They pin the atomic transaction contract rather than any
table layout or generated internal function names.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
import pytest
from fixtures.collection_cases import (
    COLLECTION_CASES,
    PLAIN,
    SIMPLE_DATASET,
    CollectionCase,
)
from fixtures.features import sample_feature
from fixtures.transaction_cases import (
    MALFORMED_DOCUMENT_CASES,
    REJECTION_CASES,
    RejectionCase,
)


@dataclass(frozen=True)
class _MixedSetup:
    before: dict[UUID, dict]
    document: dict
    failing_item: dict
    insert_id: UUID
    update_id: UUID
    replace_id: UUID
    delete_id: UUID
    rejected_id: UUID


def _malformed_geometry(coll):
    primary = coll.geometry(coll.primary_geometry)
    return {"type": primary.geometry_type, "coordinates": "nonsense"}


def _collection(datasets, dataset_name, collection_name):
    for dataset in datasets:
        if dataset.name != dataset_name:
            continue
        for collection in dataset.collections:
            if collection.name == collection_name:
                return collection
    raise AssertionError(f"missing collection {dataset_name}.{collection_name}")


def _item(cur, ds, coll, fid):
    cur.execute("select ogc.feature_item(%s,%s,%s)", (ds, coll, fid))
    return cur.fetchone()[0]


def _create(cur, ds, coll, feature):
    cur.execute(
        "select ogc.feature_create(%s,%s,%s)",
        (ds, coll, json.dumps(feature)),
    )
    return cur.fetchone()[0]


def _delete(cur, ds, coll, fid):
    cur.execute("select ogc.feature_delete(%s,%s,%s)", (ds, coll, fid))
    return cur.fetchone()[0]


def _transaction(cur, dataset, document):
    cur.execute(
        "select ogc.transaction(%s,%s)",
        (dataset, json.dumps(document)),
    )
    return cur.fetchone()[0]


def _remove_feature(cur, dataset_name, coll, fid):
    if coll.supports_crud:
        assert _delete(cur, dataset_name, coll.name, fid) is True
        return

    report = _transaction(
        cur,
        dataset_name,
        {
            "semantic": "atomic",
            "transaction": [
                {
                    "action": "delete",
                    "collection": coll.name,
                    "id": str(fid),
                }
            ],
        },
    )
    assert report["committed"] is True


def _assert_report_shell(report, *, committed, item_count):
    assert set(report) == {
        "committed",
        "phase",
        "reason",
        "sqlstate",
        "items",
        "structure",
        "geometry",
    }
    assert report["committed"] is committed
    assert report["phase"] == "items"
    assert report["reason"] is None
    assert report["sqlstate"] is None
    assert report["structure"] == []
    assert report["geometry"] == []
    assert len(report["items"]) == item_count


def _assert_item_keys(item):
    assert set(item) == {
        "index",
        "action",
        "collection",
        "id",
        "status",
        "sqlstate",
        "reason",
    }


def _assert_committed_item(item, expected):
    _assert_item_keys(item)
    assert item["index"] == expected["index"]
    assert item["action"] == expected["action"]
    assert item["collection"] == expected["collection"]
    assert item["id"] == str(expected["id"])
    assert item["status"] == expected["status"]
    assert item["sqlstate"] is None
    assert item["reason"] is None


def _assert_rejected_item(item, expected):
    _assert_item_keys(item)
    assert item["index"] == expected["index"]
    assert item["action"] == expected["action"]
    assert item["collection"] == expected["collection"]
    assert item["id"] == (str(expected["id"]) if expected["id"] is not None else None)
    assert item["status"] == "rejected"
    assert item["sqlstate"] == expected["sqlstate"]
    assert isinstance(item["reason"], str)
    assert item["reason"]


def _assert_document_level_rejection(report):
    assert set(report) == {
        "committed",
        "phase",
        "reason",
        "sqlstate",
        "items",
        "structure",
        "geometry",
    }
    assert report["committed"] is False
    assert report["phase"] == "document"
    assert report["sqlstate"] == "P0001"
    assert report["items"] == []
    assert report["structure"] == []
    assert report["geometry"] == []
    assert isinstance(report["reason"], str)
    assert report["reason"]


def _successful_insert_items(coll, count):
    inserted_ids = [uuid4() for _ in range(count)]
    items = [
        {
            "action": "insert",
            "collection": coll.name,
            "feature": sample_feature(
                coll,
                fid=fid,
                properties={
                    "feltØ": f"will-rollback-{index}",
                    "egenskaper": {"verdiÅ": 140 + index},
                },
            ),
        }
        for index, fid in enumerate(inserted_ids, start=1)
    ]
    return inserted_ids, items


def _assert_rejection_case_item(item, case: RejectionCase):
    expected = case.expected
    _assert_item_keys(item)
    assert item["index"] == expected.index
    assert item["action"] == expected.action
    assert item["collection"] == expected.collection
    if expected.id_is_null:
        assert item["id"] is None
    else:
        expected_id = case.failing_item.get("id")
        if expected_id is None:
            expected_id = case.failing_item["feature"]["id"]
        assert item["id"] == expected_id
    assert item["status"] == "rejected"
    assert item["sqlstate"] == expected.sqlstate
    assert isinstance(item["reason"], str)
    assert item["reason"]


def _mixed_setup(cur, datasets):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    update_id = _create(
        cur,
        SIMPLE_DATASET,
        PLAIN,
        sample_feature(
            coll, properties={"feltØ": "before-update", "egenskaper": {"verdiÅ": 10}}
        ),
    )
    replace_id = _create(
        cur,
        SIMPLE_DATASET,
        PLAIN,
        sample_feature(
            coll,
            properties={"feltØ": "before-replace", "egenskaper": {"verdiÅ": 20}},
        ),
    )
    delete_id = _create(
        cur,
        SIMPLE_DATASET,
        PLAIN,
        sample_feature(
            coll, properties={"feltØ": "before-delete", "egenskaper": {"verdiÅ": 30}}
        ),
    )
    before = {
        update_id: _item(cur, SIMPLE_DATASET, PLAIN, update_id),
        replace_id: _item(cur, SIMPLE_DATASET, PLAIN, replace_id),
        delete_id: _item(cur, SIMPLE_DATASET, PLAIN, delete_id),
    }
    insert_id = uuid4()
    rejected_id = uuid4()
    document = {
        "semantic": "atomic",
        "transaction": [
            {
                "action": "insert",
                "collection": PLAIN,
                "feature": sample_feature(
                    coll,
                    fid=insert_id,
                    properties={"feltØ": "inserted", "egenskaper": {"verdiÅ": 40}},
                ),
            },
            {
                "action": "update",
                "collection": PLAIN,
                "id": str(update_id),
                "feature": {"properties": {"feltØ": "after-update"}},
            },
            {
                "action": "replace",
                "collection": PLAIN,
                "id": str(replace_id),
                "feature": sample_feature(
                    coll,
                    properties={
                        "feltØ": "after-replace",
                        "egenskaper": {"verdiÅ": 50},
                    },
                ),
            },
            {
                "action": "delete",
                "collection": PLAIN,
                "id": str(delete_id),
            },
        ],
    }
    failing_item = {
        "action": "insert",
        "collection": PLAIN,
        "feature": sample_feature(
            coll,
            fid=rejected_id,
            geometry=_malformed_geometry(coll),
            properties={"feltØ": "bad-geometry", "egenskaper": {"verdiÅ": 60}},
        ),
    }
    return _MixedSetup(
        before=before,
        document=document,
        failing_item=failing_item,
        insert_id=insert_id,
        update_id=update_id,
        replace_id=replace_id,
        delete_id=delete_id,
        rejected_id=rejected_id,
    )


def test_transaction_mixed_verbs_failure_rolls_back_and_report_matches_state(
    datasets, conn
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur:
        setup = _mixed_setup(cur, datasets)

        report = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                **setup.document,
                "transaction": [*setup.document["transaction"], setup.failing_item],
            },
        )

        _assert_report_shell(report, committed=False, item_count=1)
        _assert_rejected_item(
            report["items"][0],
            {
                "index": 4,
                "action": "insert",
                "collection": PLAIN,
                "id": setup.rejected_id,
                "sqlstate": "XX000",
            },
        )

        assert _item(cur, SIMPLE_DATASET, PLAIN, setup.insert_id) is None
        for fid, original in setup.before.items():
            assert _item(cur, SIMPLE_DATASET, PLAIN, fid) == original
        for fid in (setup.update_id, setup.replace_id, setup.delete_id):
            _remove_feature(cur, SIMPLE_DATASET, coll, fid)


def test_transaction_mixed_verbs_success_commits_and_report_matches_state(
    datasets, conn
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur:
        setup = _mixed_setup(cur, datasets)

        report = _transaction(cur, SIMPLE_DATASET, setup.document)

        _assert_report_shell(report, committed=True, item_count=4)
        _assert_committed_item(
            report["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": PLAIN,
                "id": setup.insert_id,
                "status": "created",
            },
        )
        _assert_committed_item(
            report["items"][1],
            {
                "index": 1,
                "action": "update",
                "collection": PLAIN,
                "id": setup.update_id,
                "status": "updated",
            },
        )
        _assert_committed_item(
            report["items"][2],
            {
                "index": 2,
                "action": "replace",
                "collection": PLAIN,
                "id": setup.replace_id,
                "status": "updated",
            },
        )
        _assert_committed_item(
            report["items"][3],
            {
                "index": 3,
                "action": "delete",
                "collection": PLAIN,
                "id": setup.delete_id,
                "status": "deleted",
            },
        )

        inserted = _item(cur, SIMPLE_DATASET, PLAIN, setup.insert_id)
        assert inserted is not None
        assert inserted["id"] == str(setup.insert_id)
        assert inserted["properties"]["feltØ"] == "inserted"

        updated = _item(cur, SIMPLE_DATASET, PLAIN, setup.update_id)
        assert updated is not None
        assert updated["properties"]["feltØ"] == "after-update"

        replaced = _item(cur, SIMPLE_DATASET, PLAIN, setup.replace_id)
        assert replaced is not None
        assert replaced["properties"]["feltØ"] == "after-replace"
        assert replaced["properties"]["egenskaper"] == {"verdiÅ": 50}

        assert _item(cur, SIMPLE_DATASET, PLAIN, setup.delete_id) is None
        for fid in (setup.insert_id, setup.update_id, setup.replace_id):
            _remove_feature(cur, SIMPLE_DATASET, coll, fid)


def test_transaction_failure_rollback_stays_inside_savepoint_scope(
    datasets, conn_non_autocommit
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn_non_autocommit.cursor() as cur:
        witness_id = _create(
            cur,
            SIMPLE_DATASET,
            PLAIN,
            sample_feature(
                coll, properties={"feltØ": "outer-write", "egenskaper": {"verdiÅ": 70}}
            ),
        )

        report = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": PLAIN,
                        "feature": sample_feature(
                            coll,
                            fid=uuid4(),
                            geometry=_malformed_geometry(coll),
                            properties={
                                "feltØ": "bad-geometry",
                                "egenskaper": {"verdiÅ": 80},
                            },
                        ),
                    }
                ],
            },
        )

        _assert_report_shell(report, committed=False, item_count=1)
        _assert_rejected_item(
            report["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": PLAIN,
                "id": report["items"][0]["id"],
                "sqlstate": "XX000",
            },
        )
        assert _item(cur, SIMPLE_DATASET, PLAIN, witness_id) is not None


def test_transaction_failure_leaves_connection_usable_for_next_success(
    datasets, conn_non_autocommit
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    good_id = uuid4()

    with conn_non_autocommit.cursor() as cur:
        failed = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": PLAIN,
                        "feature": sample_feature(
                            coll,
                            fid=uuid4(),
                            geometry=_malformed_geometry(coll),
                            properties={
                                "feltØ": "bad-geometry",
                                "egenskaper": {"verdiÅ": 90},
                            },
                        ),
                    }
                ],
            },
        )
        _assert_report_shell(failed, committed=False, item_count=1)
        _assert_rejected_item(
            failed["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": PLAIN,
                "id": failed["items"][0]["id"],
                "sqlstate": "XX000",
            },
        )

        succeeded = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": PLAIN,
                        "feature": sample_feature(
                            coll,
                            fid=good_id,
                            properties={
                                "feltØ": "good-after-failure",
                                "egenskaper": {"verdiÅ": 100},
                            },
                        ),
                    }
                ],
            },
        )

        _assert_report_shell(succeeded, committed=True, item_count=1)
        _assert_committed_item(
            succeeded["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": PLAIN,
                "id": good_id,
                "status": "created",
            },
        )
        assert _item(cur, SIMPLE_DATASET, PLAIN, good_id) is not None


def test_transaction_items_see_earlier_document_effects_before_commit(datasets, conn):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)
    shared_id = uuid4()

    with conn.cursor() as cur:
        report = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": PLAIN,
                        "feature": sample_feature(
                            coll,
                            fid=shared_id,
                            properties={
                                "feltØ": "before-patch",
                                "egenskaper": {"verdiÅ": 110},
                            },
                        ),
                    },
                    {
                        "action": "update",
                        "collection": PLAIN,
                        "id": str(shared_id),
                        "feature": {"properties": {"feltØ": "after-patch"}},
                    },
                ],
            },
        )

        _assert_report_shell(report, committed=True, item_count=2)
        _assert_committed_item(
            report["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": PLAIN,
                "id": shared_id,
                "status": "created",
            },
        )
        _assert_committed_item(
            report["items"][1],
            {
                "index": 1,
                "action": "update",
                "collection": PLAIN,
                "id": shared_id,
                "status": "updated",
            },
        )
        got = _item(cur, SIMPLE_DATASET, PLAIN, shared_id)
        assert got is not None
        assert got["properties"]["feltØ"] == "after-patch"
        _remove_feature(cur, SIMPLE_DATASET, coll, shared_id)


def test_transaction_empty_document_commits_with_empty_items_and_no_state_change(
    datasets, conn
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur:
        witness_id = _create(
            cur,
            SIMPLE_DATASET,
            PLAIN,
            sample_feature(
                coll, properties={"feltØ": "witness", "egenskaper": {"verdiÅ": 120}}
            ),
        )
        before = _item(cur, SIMPLE_DATASET, PLAIN, witness_id)

        report = _transaction(
            cur, SIMPLE_DATASET, {"semantic": "atomic", "transaction": []}
        )

        _assert_report_shell(report, committed=True, item_count=0)
        assert report["items"] == []
        assert _item(cur, SIMPLE_DATASET, PLAIN, witness_id) == before
        _remove_feature(cur, SIMPLE_DATASET, coll, witness_id)


# Footprint and bounds rules need related features, so one insert cannot pass them.
_STANDALONE_CASES = [
    case
    for case in COLLECTION_CASES
    if case.collection.bounds is None
    and all(g.derived is None for g in case.collection.geometries)
]


@pytest.mark.parametrize(
    "case", _STANDALONE_CASES, ids=[case.id for case in _STANDALONE_CASES]
)
def test_transaction_reachability_insert_works_for_every_standalone_collection(
    case: CollectionCase, conn
):
    with conn.cursor() as cur:
        coll = case.collection
        fid = uuid4()
        report = _transaction(
            cur,
            case.dataset,
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": coll.name,
                        "feature": sample_feature(coll, fid=fid),
                    }
                ],
            },
        )

        _assert_report_shell(report, committed=True, item_count=1)
        _assert_committed_item(
            report["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": coll.name,
                "id": fid,
                "status": "created",
            },
        )
        got = _item(cur, case.dataset, coll.name, fid)
        assert got is not None
        assert str(got["id"]) == str(fid)
        _remove_feature(cur, case.dataset, coll, fid)


def test_transaction_topology_insert_succeeds_while_feature_create_is_refused(
    datasets, conn
):
    coll = _collection(datasets, "topology", "NotatÅ")
    fid = uuid4()

    with conn.cursor() as cur:
        report = _transaction(
            cur,
            "topology",
            {
                "semantic": "atomic",
                "transaction": [
                    {
                        "action": "insert",
                        "collection": "NotatÅ",
                        "feature": sample_feature(
                            coll,
                            fid=fid,
                        ),
                    }
                ],
            },
        )

        _assert_report_shell(report, committed=True, item_count=1)
        _assert_committed_item(
            report["items"][0],
            {
                "index": 0,
                "action": "insert",
                "collection": "NotatÅ",
                "id": fid,
                "status": "created",
            },
        )
        assert _item(cur, "topology", "NotatÅ", fid) is not None
        _remove_feature(cur, "topology", coll, fid)

        try:
            _create(
                cur,
                "topology",
                "NotatÅ",
                sample_feature(coll),
            )
        except psycopg.Error:
            pass
        else:
            raise AssertionError(
                "ogc.feature_create unexpectedly accepted a topology collection"
            )


@pytest.mark.parametrize(
    "case", REJECTION_CASES, ids=[case.id for case in REJECTION_CASES]
)
def test_transaction_rejected_item_after_success_reports_only_the_failure(
    datasets, conn, case: RejectionCase
):
    coll = _collection(datasets, SIMPLE_DATASET, PLAIN)

    with conn.cursor() as cur:
        inserted_ids, inserted_items = _successful_insert_items(
            coll, case.preceding_ok_items
        )
        report = _transaction(
            cur,
            SIMPLE_DATASET,
            {
                "semantic": "atomic",
                "transaction": [*inserted_items, case.failing_item],
            },
        )

        _assert_report_shell(report, committed=False, item_count=1)
        _assert_rejection_case_item(report["items"][0], case)
        for inserted_id in inserted_ids:
            assert _item(cur, SIMPLE_DATASET, PLAIN, inserted_id) is None


@pytest.mark.parametrize(
    "case",
    MALFORMED_DOCUMENT_CASES,
    ids=[case.id for case in MALFORMED_DOCUMENT_CASES],
)
def test_transaction_malformed_document_is_rejected_before_any_item(conn, case):
    with conn.cursor() as cur:
        report = _transaction(cur, SIMPLE_DATASET, case.document)

        _assert_document_level_rejection(report)
