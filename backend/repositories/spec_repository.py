"""汽车之家目录、页面及在售配置。事务由调用者控制。"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from sqlite3 import Connection, Row

from ..core.database import inserted_id


def seed_version(conn: Connection) -> int:
    conn.execute("INSERT OR IGNORE INTO ah_meta(id,synced,seeded) VALUES(1,'',0)")
    return conn.execute("SELECT seeded FROM ah_meta").fetchone()[0]


def finish_seed(conn: Connection, failures: Iterable[dict]) -> None:
    conn.executemany(
        "UPDATE ah_catalog SET checked=:checked,problem=:problem "
        "WHERE sid=:sid AND checked IS NULL",
        failures,
    )
    conn.execute("UPDATE ah_meta SET seeded=2")


def upsert_catalog(conn: Connection, records: Iterable, synced: str) -> None:
    conn.executemany(
        """INSERT INTO ah_catalog(sid,name,brand,maker,price) VALUES(?,?,?,?,?)
        ON CONFLICT(sid) DO UPDATE SET name=excluded.name,brand=excluded.brand,
        maker=excluded.maker,price=excluded.price""",
        records,
    )
    conn.execute("UPDATE ah_meta SET synced=?", (synced,))


def ensure_catalog_entry(conn: Connection, sid: str, name: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO ah_catalog(sid,name,brand,maker,price) VALUES(?,?,'','','')",
        (sid, name),
    )


def mark_checked(conn: Connection, sid: str, ts: str, problem: str | None = None) -> None:
    conn.execute("UPDATE ah_catalog SET checked=?,problem=? WHERE sid=?", (ts, problem, sid))


def last_sync(conn: Connection) -> str:
    return conn.execute("SELECT synced FROM ah_meta").fetchone()[0]


def catalog_entries(conn: Connection) -> Iterable[Row]:
    return conn.execute("SELECT sid,name,price,checked FROM ah_catalog")


def search_catalog(conn: Connection, query: str) -> list[dict]:
    expr = "%" + query.strip()[:60] + "%"
    rows = conn.execute(
        """SELECT sid,name,brand,maker,price FROM ah_catalog
        WHERE name LIKE ? OR sid=? OR brand LIKE ?
        ORDER BY (sid=?) DESC,(name=?) DESC,(price!='') DESC,sid DESC LIMIT 40""",
        (expr, query, expr, query, query),
    )
    return [dict(row) for row in rows]


def active_count(conn: Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM ah_active").fetchone()[0]


def catalog_stats(conn: Connection) -> dict:
    total, priced = conn.execute(
        "SELECT COUNT(*),SUM(price LIKE '%万%') FROM ah_catalog"
    ).fetchone()
    errors = conn.execute(
        "SELECT sid,name,problem,checked FROM ah_catalog "
        "WHERE problem IS NOT NULL ORDER BY checked DESC LIMIT 12"
    )
    return {
        "catalog": total,
        "priced": priced,
        "active": active_count(conn),
        "last_catalog": last_sync(conn),
        "errors": [dict(row) for row in errors],
    }


def matching_specs(conn: Connection, code: str, identity: str) -> list[Row]:
    return conn.execute(
        "SELECT * FROM ah_active WHERE specid=? OR identity=?", (code, identity)
    ).fetchall()


def save_spec(conn: Connection, code: str, sid: str, identity: str, record: str, ref: int) -> None:
    conn.execute(
        """INSERT INTO ah_active(specid,sid,identity,record,ref) VALUES(?,?,?,?,?)
        ON CONFLICT(specid) DO UPDATE SET record=excluded.record,ref=excluded.ref""",
        (code, sid, identity, record, ref),
    )


def latest_page(conn: Connection, sid: str) -> Row | None:
    return conn.execute(
        "SELECT ts,fingerprint,status FROM ah_pages WHERE sid=? ORDER BY id DESC LIMIT 1",
        (sid,),
    ).fetchone()


def page_by_id(conn: Connection, idx: int) -> Row | None:
    return conn.execute("SELECT * FROM ah_pages WHERE id=?", (idx,)).fetchone()


def pages_for_task(conn: Connection, task_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id,sid,name,ts,status,n,note,task_id FROM ah_pages WHERE task_id=? ORDER BY id DESC",
        (task_id,),
    )
    return [dict(row) for row in rows]


def add_page(conn: Connection, values: tuple, actor: str, task_id: int | None = None) -> int:
    cursor = conn.execute(
        """INSERT INTO ah_pages(sid,name,ts,n,added,matched,issue,fingerprint,body,actor,status,task_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (*values, actor, "校验中", task_id),
    )
    return inserted_id(cursor)


def review_page(
    conn: Connection,
    idx: int,
    status: str,
    added: int,
    issue: int,
    matched: int,
    reviewed: str,
    note: str,
) -> None:
    conn.execute(
        "UPDATE ah_pages SET status=?,added=?,issue=?,matched=?,reviewer='系统自动校验',"
        "reviewed=?,note=? WHERE id=?",
        (status, added, issue, matched, reviewed, note, idx),
    )


def pending_pages(conn: Connection) -> list[Row]:
    return conn.execute(
        "SELECT id,body FROM ah_pages WHERE status='待审核' "
        "AND id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid)"
    ).fetchall()


def latest_pages(conn: Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT p.id,p.sid,p.name,p.ts,p.n,p.added,p.matched,p.issue,
        p.actor,p.task_id,p.status,p.reviewer,p.reviewed,p.note,c.checked,c.problem FROM ah_pages p
        LEFT JOIN ah_catalog c ON c.sid=p.sid
        WHERE p.id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid) ORDER BY p.id DESC"""
    )
    return [dict(row) for row in rows]


def iter_latest_bodies(conn: Connection) -> Iterator[dict]:
    for row in conn.execute(
        "SELECT body FROM ah_pages WHERE id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid) "
        "ORDER BY id"
    ):
        yield json.loads(row[0])
