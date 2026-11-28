"""voteseal-14 取消时锁回写提案案：三份红测共用夹具。

只服务本枪（取消时锁回写提案），不含入队双写、执行回执、同址双票任何叙事。
夹具经 TestClient 走正式登录路径取会话；库内构造仅用于复现
「时锁 cancelled 而提案仍 queued」的双态分裂现场。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402


def use_db(path: Path) -> None:
    if path.exists():
        path.unlink()
    dbmod.DB_PATH = path


def login(client, username: str, password: str) -> dict:
    r = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def make_queued_pair(client, h: dict, seq: int) -> dict:
    """构造一对账实相符的排队现场：时锁 queued 且提案 queued。"""
    now = time.time()
    tcode = f"TL-R-{seq}-{int(now * 1000) % 100000:05d}"
    pcode = f"PROP-R-{seq}-{int(now * 1000) % 100000:05d}"
    with dbmod.connect() as conn:
        cur = conn.execute(
            "INSERT INTO proposals(code,council_id,snapshot_id,title,body,"
            "calldata_digest,status,author,created_at,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (pcode, 1, 1, "回写案排队提案", "x", "cd_red", "queued",
             "admin", now, "voteseal-14 fixture"),
        )
        pid = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO timelock_queue(code,proposal_id,council_id,status,"
            "eta_at,queued_at,note) VALUES(?,?,?,?,?,?,?)",
            (tcode, pid, 1, "queued", now + 3600, now, "voteseal-14 fixture"),
        )
        qid = cur.lastrowid
        conn.commit()
    return {"qid": qid, "pid": pid, "tcode": tcode, "pcode": pcode}


def make_split_pair(client, h: dict, seq: int) -> dict:
    """复现链起笔：时锁正式 cancelled、提案正式仍 queued 的双态分裂。

    模拟题面事故现场（取消时锁漏回写提案），供报表假绿与联拒断言使用。
    """
    pair = make_queued_pair(client, h, seq)
    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE timelock_queue SET status='cancelled' WHERE id=?",
            (pair["qid"],),
        )
        conn.commit()
    return pair


def states(pair: dict) -> tuple[str, str]:
    with dbmod.connect() as conn:
        q = conn.execute(
            "SELECT status FROM timelock_queue WHERE id=?", (pair["qid"],)
        ).fetchone()["status"]
        p = conn.execute(
            "SELECT status FROM proposals WHERE id=?", (pair["pid"],)
        ).fetchone()["status"]
    return q, p


def drift_rows() -> list[dict]:
    with dbmod.connect() as conn:
        rows = conn.execute(
            "SELECT q.id AS queue_id, q.code AS timelock_code, q.status AS queue_status, "
            "q.proposal_id AS proposal_id, p.status AS proposal_status "
            "FROM timelock_queue q JOIN proposals p ON p.id=q.proposal_id "
            "WHERE q.status IN ('queued','ready') AND p.status!='queued' "
            "OR q.status IN ('cancelled','executed','vetoed') AND p.status='queued' "
            "ORDER BY q.id"
        ).fetchall()
        return [dict(r) for r in rows]


def cancel_locks_left() -> int:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM resource_locks "
            "WHERE resource_key LIKE 'timelock-cancel:%'"
        ).fetchone()["c"]


def audit_cancel_count(tcode: str) -> int:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM audit_logs WHERE action='timelock.cancel' AND target=?",
            (tcode,),
        ).fetchone()["c"]
