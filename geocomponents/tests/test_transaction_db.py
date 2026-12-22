"""DB-backed non-contract tests for ``ogc.transaction`` error boundaries."""

from __future__ import annotations

import json
from uuid import uuid4

import psycopg
import pytest
from fixtures.collection_cases import PLAIN, SIMPLE_DATASET
from fixtures.features import GEOM
from psycopg import sql

_FEATURE = {"type": "Feature", "geometry": GEOM["LineString"], "properties": {}}


def _transaction(cur, dataset, document):
    cur.execute(
        "select ogc.transaction(%s,%s)",
        (dataset, json.dumps(document)),
    )
    return cur.fetchone()[0]


def test_transaction_class_42_deployment_error_propagates_as_psycopg_error(conn):
    create = sql.Identifier(SIMPLE_DATASET, f"_{PLAIN}_create")
    broken = sql.Identifier(SIMPLE_DATASET, f"_{PLAIN}_create_broken")
    rename = "alter function {}(jsonb, integer) rename to {}"

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(rename).format(create, sql.Identifier(f"_{PLAIN}_create_broken"))
        )
        try:
            with pytest.raises(psycopg.Error) as excinfo:
                _transaction(
                    cur,
                    SIMPLE_DATASET,
                    {
                        "semantic": "atomic",
                        "transaction": [
                            {
                                "action": "insert",
                                "collection": PLAIN,
                                "feature": {**_FEATURE, "id": str(uuid4())},
                            }
                        ],
                    },
                )
            assert excinfo.value.sqlstate is not None
            assert excinfo.value.sqlstate.startswith("42")
        finally:
            cur.execute(
                sql.SQL(rename).format(broken, sql.Identifier(f"_{PLAIN}_create"))
            )


def test_every_ogc_function_has_a_sql_comment(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            select
                p.proname,
                pg_get_function_identity_arguments(p.oid),
                obj_description(p.oid, 'pg_proc')
            from pg_proc p
            join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'ogc'
            order by p.proname, pg_get_function_identity_arguments(p.oid)
            """
        )
        missing = [
            f"{name}({args})"
            for name, args, description in cur.fetchall()
            if description is None
        ]

    assert missing == []
