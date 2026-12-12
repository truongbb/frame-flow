import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.rows import decode, get, insert, select
from frameflow.domain.tools import ToolInstall
from frameflow.errors import NotFound


def insert_tool_install(tx: Transaction, install: ToolInstall) -> ToolInstall:
    return insert(tx, "tool_installs", install)


def get_active_tool_install(conn: sqlite3.Connection, tool: str) -> ToolInstall | None:
    return decode(
        ToolInstall,
        conn.execute(
            "SELECT * FROM tool_installs WHERE tool=? AND is_active=1", (tool,)
        ).fetchone(),
    )


def list_tool_installs(conn: sqlite3.Connection, tool: str) -> list[ToolInstall]:
    return select(conn, "tool_installs", ToolInstall, "tool=?", (tool,))


def activate_tool_install(tx: Transaction, tool: str, install_id: str) -> ToolInstall:
    install = get(tx.conn, "tool_installs", ToolInstall, "id", install_id)
    if install is None or install.tool != tool:
        raise NotFound("Tool install not found")
    tx.conn.execute("UPDATE tool_installs SET is_active=0 WHERE tool=?", (tool,))
    tx.conn.execute(
        "UPDATE tool_installs SET is_active=1 WHERE id=? AND tool=?", (install_id, tool)
    )
    return install.model_copy(update={"is_active": True})


def get_tool_install(conn: sqlite3.Connection, install_id: str) -> ToolInstall | None:
    return get(conn, "tool_installs", ToolInstall, "id", install_id)
