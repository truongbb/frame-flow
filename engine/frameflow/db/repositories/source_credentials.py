from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    CredentialStatus,
    Platform,
)

T = TypeVar("T")
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.credentials import SourceCredential
from frameflow.errors import NotFound


def upsert_source_credential(tx: Transaction, credential: SourceCredential) -> SourceCredential:
    return (
        update(tx, "source_credentials", credential, key="platform")
        if get_source_credential(tx.conn, credential.platform)
        else insert(tx, "source_credentials", credential)
    )


def get_source_credential(conn: Connection, platform: Platform) -> SourceCredential | None:
    return get(conn, "source_credentials", SourceCredential, "platform", platform)


def list_source_credentials(conn: Connection) -> list[SourceCredential]:
    return select(conn, "source_credentials", SourceCredential)


def delete_source_credential(tx: Transaction, platform: Platform) -> SourceCredential | None:
    c = get_source_credential(tx.conn, platform)
    tx.conn.execute("DELETE FROM source_credentials WHERE platform=?", (platform,))
    return c


def record_credential_result(
    tx: Transaction, platform: Platform, *, success: bool, failure_code: str | None = None
) -> SourceCredential:
    c = get_source_credential(tx.conn, platform)
    if c is None:
        raise NotFound("Source credential not found")
    return update(
        tx,
        "source_credentials",
        c.model_copy(
            update={
                "status": CredentialStatus.working if success else CredentialStatus.failing,
                "last_success_at": tx.now_iso if success else c.last_success_at,
                "last_failure_at": None if success else tx.now_iso,
                "last_failure_code": None if success else failure_code,
            }
        ),
        key="platform",
    )
