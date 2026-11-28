"""失败测甲（voteseal-14 甲路径）：取消时锁必须同事务回写提案离队。

复现链起笔现场：时锁正式 cancelled、提案正式仍 queued（双态分裂）。
口径：取消回写若不能让提案离开 queued，则整笔拒写——
时锁正式状态零改（仍 queued/ready），不留 cancelled 假态。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from _tl_cancel_helpers import (
    ROOT,
    audit_cancel_count,
    login,
    make_queued_pair,
    make_split_pair,
    states,
    use_db,
)

DB_FILE = ROOT / "data" / "test_tl_can_write.db"
use_db(DB_FILE)

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    use_db(DB_FILE)
    import db as dbmod

    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def test_cancel_split_proposal_still_queued_must_reject_with_zero_official_change(client):
    """分裂现场（时锁 cancelled / 提案仍 queued）：取消必须联拒。

    用排队条目 + 提案被旁路改成 passed 复现「回写影响 0 行」：
    旧实现会把时锁置 cancelled 而提案不动，造成双态分裂；
    甲路径要求 409 联拒，时锁与提案正式状态双双零改。
    """
    h = login(client, "guardian", "guardian123")
    pair = make_queued_pair(client, h, seq=1)
    # 旁路让提案离开 queued，使取消事务内的离队回写命中 0 行
    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE proposals SET status='passed' WHERE id=?", (pair["pid"],)
        )
        conn.commit()

    r = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert r.status_code == 409, r.text

    q_status, p_status = states(pair)
    # 时锁正式状态零改：不得留下 cancelled 假态
    assert q_status == "queued", f"时锁被非法改色：{q_status}"
    # 提案正式状态零改
    assert p_status == "passed", f"提案被越权回写：{p_status}"
    # 拒写不得记成功取消审计
    assert audit_cancel_count(pair["tcode"]) == 0


def test_split_scene_cancel_keeps_timelock_official_state_untouched(client):
    """直接以事故现场（时锁 cancelled/提案 queued）再发起取消：

    assert_queue_status 先行拦下（已非 queued/ready），同样不得产生任何正式改。
    """
    h = login(client, "guardian", "guardian123")
    pair = make_split_pair(client, h, seq=2)

    r = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert r.status_code == 409, r.text

    q_status, p_status = states(pair)
    assert q_status == "cancelled"  # 事故现场原貌，接口不得再动
    assert p_status == "queued"  # 回写案要求修复后由正常取消路径清掉，而非脏改


def test_healthy_cancel_writes_both_tables_and_proposal_leaves_queue(client):
    """账实相符的排队现场：取消须锁内双写，时锁与提案同源离开排队。"""
    h = login(client, "admin", "admin123")
    pair = make_queued_pair(client, h, seq=3)
    before = {
        s["status"]: s["count"]
        for s in client.get("/api/reports/funnel", headers=h).json()["stages"]
    }

    r = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert r.status_code == 200, r.text

    q_status, p_status = states(pair)
    assert q_status == "cancelled"
    assert p_status == "cancelled"
    assert audit_cancel_count(pair["tcode"]) == 1

    # 漏斗同步反映离队：queued 少 1、cancelled 多 1，不得继续显示待执行（假绿）
    after = {
        s["status"]: s["count"]
        for s in client.get("/api/reports/funnel", headers=h).json()["stages"]
    }
    assert after["queued"] == before["queued"] - 1
    assert after["cancelled"] == before["cancelled"] + 1
    detail = client.get(f"/api/proposals/{pair['pid']}", headers=h).json()
    assert detail["status"] == "cancelled"
