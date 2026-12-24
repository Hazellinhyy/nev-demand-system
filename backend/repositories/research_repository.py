"""研究资产读写。归档写入与任务状态和审计共用调用方的连接。"""

from __future__ import annotations

from sqlite3 import Connection
from ..core.database import db_conn


def approved_books(categories: tuple[str, ...]) -> list[dict]:
    with db_conn() as conn:
        return [
            dict(row)
            for row in conn.execute(
                """SELECT id,stored_name,original_name,sha256 FROM datasets
               WHERE source_type IN (?,?) AND status='已审核通过' ORDER BY id DESC""",
                categories,
            )
        ]


def releases() -> list[dict]:
    with db_conn() as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT id,digest,created,actor,task_id FROM research_releases ORDER BY id DESC"
            )
        ]


def read_release(release_id: int) -> dict | None:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT digest,payload FROM research_releases WHERE id=?", (release_id,)
        ).fetchone()
        return dict(row) if row else None


def archive(
    conn: Connection, digest: str, created: str, actor: str, task_id: int, payload: str
) -> tuple[int, bool]:
    inserted = conn.execute(
        "INSERT OR IGNORE INTO research_releases(digest,created,actor,task_id,payload) VALUES(?,?,?,?,?)",
        (digest, created, actor, task_id, payload),
    ).rowcount
    record = conn.execute(
        "SELECT id,payload FROM research_releases WHERE digest=?", (digest,)
    ).fetchone()
    if record["payload"] != payload:
        raise ValueError("原有补证批次摘要不符，请从备份恢复")
    return record["id"], bool(inserted)


def add_source(
    conn: Connection,
    task_id: int,
    domain: str,
    month: str,
    url: str,
    base_id: int | None,
) -> None:
    conn.execute(
        "INSERT INTO research_sources(task_id,domain,month,url,base_id) VALUES(?,?,?,?,?)",
        (task_id, domain, month, url, base_id),
    )


def read_source(task_id: int) -> dict | None:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM research_sources WHERE task_id=?", (task_id,)
        ).fetchone()
        return dict(row) if row else None
