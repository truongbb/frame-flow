from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction

T = TypeVar("T")
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.provider import SpendLimit


def get_spend_limit(conn: Connection, provider: str) -> SpendLimit | None:
    return get(conn, "spend_limits", SpendLimit, "provider", provider)


def put_spend_limit(tx: Transaction, limit: SpendLimit) -> SpendLimit:
    return (
        update(tx, "spend_limits", limit, key="provider")
        if get_spend_limit(tx.conn, limit.provider)
        else insert(tx, "spend_limits", limit)
    )


def list_spend_limits(conn: Connection) -> list[SpendLimit]:
    return select(conn, "spend_limits", SpendLimit)
