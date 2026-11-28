"""失败测乙（voteseal-14 甲路径配套）：治理报表不得对双态分裂报假绿。

复现链起笔现场：时锁正式 cancelled、提案正式仍 queued。
旧实现下漏斗仍把该提案计在 queued（待执行未清），却没有任何账实核销
提示，时锁水位与漏斗互相矛盾却显示全绿。
本测要求报表服务给出跨表核销视图，明确点名漂移的时锁号与提案态，
而不是只改时锁页角标。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from _tl_cancel_helpers import (
    ROOT,
    login,
    make_queued_pair,
    make_split_pair,
    use_db,
)

DB_FILE = ROOT / "data" / "test_tl_can_fake.db"
use_db(DB_FILE)

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    use_db(DB_FILE)
    import db as dbmod

    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def test_split_scene_is_flagged_not_painted_green(client):
    """分裂现场必须被报表核销点名，healthy 不得为真。"""
    h = login(client, "admin", "admin123")
    pair = make_split_pair(client, h, seq=10)

    r = client.get("/api/reports/cancel-consistency", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()

    # 必须有账实健康总闸：分裂时不得假绿
    assert body["healthy"] is False
    assert body["drift_count"] >= 1

    # 点名时锁号与提案离队态（交班双栏：时锁号 + 提案态）
    hit = next(
        (d for d in body["drifts"] if d["queue_id"] == pair["qid"]),
        None,
    )
    assert hit is not None, "漂移条目未被核销视图点名"
    assert hit["timelock_code"] == pair["tcode"]
    assert hit["queue_status"] == "cancelled"
    assert hit["proposal_status"] == "queued"
    assert hit["proposal_id"] == pair["pid"]

    # 漏斗对该提案仍诚实计 queued（数字本身不造假），由核销面板标红而非悄悄清零
    funnel = client.get("/api/reports/funnel", headers=h).json()
    queued = next(s["count"] for s in funnel["stages"] if s["status"] == "queued")
    assert queued >= 1


def test_healthy_cancel_clears_drift_and_funnel_moves_together(client):
    """正常取消（甲路径锁内双写）后：核销视图全绿，漏斗与水位同步离队。"""
    h = login(client, "guardian", "guardian123")
    pair = make_queued_pair(client, h, seq=11)

    r = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert r.status_code == 200, r.text

    body = client.get("/api/reports/cancel-consistency", headers=h).json()
    ours = [d for d in body["drifts"] if d["queue_id"] == pair["qid"]]
    assert ours == []
    # 允许库内其它历史漂移存在时，只要本条目干净即不算假绿；全绿需本条目无漂移
    water = client.get("/api/reports/timelock-waterline", headers=h).json()
    statuses = {row["status"]: row["count"] for row in water["by_status"]}
    assert statuses.get("cancelled", 0) >= 1
    # 本条目已离队：水位中不存在指向该提案的 queued/ready 条目
    queue_rows = client.get("/api/timelock", headers=h).json()
    assert not any(
        row["id"] == pair["qid"] and row["status"] in ("queued", "ready")
        for row in queue_rows
    )

    detail = client.get(f"/api/proposals/{pair['pid']}", headers=h).json()
    assert detail["status"] == "cancelled"
