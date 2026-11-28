"""争用失败测（voteseal-14）：时锁取消互斥。

两路抢同一条时锁取消：败方只能拿到争用拒绝（409）且零正式改，
禁止无锁双成（两个 2xx 各写一遍）。
争用说明与甲乙取舍分段：本文件只验互斥，不涉及联拒口径本身。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from _tl_cancel_helpers import (
    ROOT,
    audit_cancel_count,
    cancel_locks_left,
    login,
    make_queued_pair,
    states,
    use_db,
)

DB_FILE = ROOT / "data" / "test_tl_can_race.db"
use_db(DB_FILE)

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    use_db(DB_FILE)
    import db as dbmod

    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _concurrent_cancel(client, headers: dict, qid: int, workers: int = 2):
    barrier = threading.Barrier(workers)
    results: list[int] = []
    results_lock = threading.Lock()

    def worker():
        barrier.wait()
        r = client.post(f"/api/timelock/{qid}/cancel", headers=headers)
        with results_lock:
            results.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_parallel_cancel_only_one_wins_loser_zero_official_change(client):
    h = login(client, "guardian", "guardian123")
    pair = make_queued_pair(client, h, seq=20)

    codes = _concurrent_cancel(client, h, pair["qid"], workers=2)
    assert sorted(codes) == [200, 409], f"无锁双成或全败：{codes}"

    q_status, p_status = states(pair)
    # 胜方双写生效；败方零正式改，状态唯一确定
    assert q_status == "cancelled"
    assert p_status == "cancelled"
    # 成功取消审计恰好一条，败方不得留成功痕迹
    assert audit_cancel_count(pair["tcode"]) == 1
    # 锁必须在 finally 释放，不残留
    assert cancel_locks_left() == 0


def test_second_serial_cancel_after_win_is_rejected_not_double_applied(client):
    """胜者落账后，败方串行重试仍被状态闸拒绝，正式态保持单份。"""
    h = login(client, "admin", "admin123")
    pair = make_queued_pair(client, h, seq=21)

    first = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert first.status_code == 200
    second = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=h)
    assert second.status_code == 409

    q_status, p_status = states(pair)
    assert q_status == "cancelled"
    assert p_status == "cancelled"
    assert audit_cancel_count(pair["tcode"]) == 1
    assert cancel_locks_left() == 0
