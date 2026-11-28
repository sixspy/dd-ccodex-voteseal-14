"""时锁队列。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list
from locks import cancel_lock_key, release, try_acquire
from policies import assert_proposal_status, assert_queue_status

router = APIRouter(prefix="/api/timelock", tags=["timelock"])


class QueueIn(BaseModel):
    code: str
    proposal_id: int
    note: str = ""


@router.get("")
def list_queue(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM timelock_queue ORDER BY id DESC").fetchall())


@router.get("/{queue_id}")
def get_queue(queue_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM timelock_queue WHERE id=?", (queue_id,)).fetchone()
        if not row:
            raise HTTPException(404, "时锁条目不存在")
        return row_to_dict(row)


@router.post("/enqueue")
def enqueue(body: QueueIn, user=Depends(require_roles("admin", "delegate"))):
    key = f"timelock-enqueue:{body.proposal_id}"
    with connect() as conn:
        if not try_acquire(conn, key, user["username"], "enqueue"):
            raise HTTPException(409, "入队争用中")
        try:
            prop = conn.execute("SELECT * FROM proposals WHERE id=?", (body.proposal_id,)).fetchone()
            assert_proposal_status(prop, "passed")
            if conn.execute(
                "SELECT 1 FROM timelock_queue WHERE proposal_id=? AND status IN ('queued','ready')",
                (body.proposal_id,),
            ).fetchone():
                raise HTTPException(409, "提案已在时锁队列")
            if conn.execute("SELECT 1 FROM timelock_queue WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "时锁编号已存在")
            council = conn.execute(
                "SELECT * FROM councils WHERE id=?", (prop["council_id"],)
            ).fetchone()
            now = time.time()
            eta = now + council["timelock_secs"]
            cur = conn.execute(
                "INSERT INTO timelock_queue(code,proposal_id,council_id,status,eta_at,queued_at,note) "
                "VALUES(?,?,?,?,?,?,?)",
                (body.code, body.proposal_id, prop["council_id"], "queued", eta, now, body.note),
            )
            conn.execute("UPDATE proposals SET status='queued' WHERE id=?", (body.proposal_id,))
            audit(conn, user["username"], "timelock.enqueue", body.code, f"eta={eta}")
            conn.commit()
            qid = cur.lastrowid
        finally:
            release(conn, key, user["username"])
            conn.commit()
        return get_queue(qid, user)


@router.post("/{queue_id}/mark-ready")
def mark_ready(queue_id: int, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM timelock_queue WHERE id=?", (queue_id,)).fetchone()
        assert_queue_status(row, "queued")
        if time.time() < row["eta_at"]:
            raise HTTPException(409, "时锁未到期")
        conn.execute("UPDATE timelock_queue SET status='ready' WHERE id=?", (queue_id,))
        audit(conn, user["username"], "timelock.ready", row["code"], "到期可执行")
        conn.commit()
        return get_queue(queue_id, user)


@router.post("/{queue_id}/cancel")
def cancel_queue(queue_id: int, user=Depends(require_roles("admin", "guardian"))):
    # 时锁取消互斥：两路抢同一条时锁，败方仅争用拒绝，零正式改。
    key = cancel_lock_key(queue_id)
    with connect() as conn:
        if not try_acquire(conn, key, user["username"], "timelock-cancel"):
            raise HTTPException(409, "时锁取消争用中")
        try:
            row = conn.execute(
                "SELECT * FROM timelock_queue WHERE id=?", (queue_id,)
            ).fetchone()
            assert_queue_status(row, "queued", "ready")
            # 甲路径（联拒式）：取消口与提案离队须锁内双写、同事务核销。
            # 先回写提案离开 queued；影响 0 行说明账实已分裂，
            # 整笔拒写并回滚，时锁正式状态零改，绝不留下 cancelled 假态。
            cur = conn.execute(
                "UPDATE proposals SET status='cancelled' "
                "WHERE id=? AND status='queued'",
                (row["proposal_id"],),
            )
            if cur.rowcount != 1:
                conn.rollback()
                raise HTTPException(
                    409,
                    "提案未处于排队态，取消联拒：时锁正式状态零改",
                )
            conn.execute(
                "UPDATE timelock_queue SET status='cancelled' WHERE id=?",
                (queue_id,),
            )
            audit(
                conn,
                user["username"],
                "timelock.cancel",
                row["code"],
                f"取消时锁并回写提案离队 proposal={row['proposal_id']}",
            )
            conn.commit()
        finally:
            release(conn, key, user["username"])
            conn.commit()
        return get_queue(queue_id, user)
