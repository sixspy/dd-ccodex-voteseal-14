#!/usr/bin/env python3
"""打压测：race_tl_cancel（voteseal-14 时锁取消互斥）。

每轮新建一个排队现场（时锁 queued + 提案 queued），多线程同发取消，
断言：恰有一路 200，其余全部 409；最终时锁与提案同源 cancelled；
取消互斥锁零残留；成功取消审计恰一条。
败方零正式改、只留争用。
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402

RACE_DB = ROOT / "data" / "race_tl_cancel.db"
if RACE_DB.exists():
    RACE_DB.unlink()
dbmod.DB_PATH = RACE_DB

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from _tl_cancel_helpers import (  # noqa: E402
    audit_cancel_count,
    cancel_locks_left,
    login,
    make_queued_pair,
    states,
)


def one_round(client, headers: dict, seq: int, workers: int) -> None:
    pair = make_queued_pair(client, headers, seq=1000 + seq)
    barrier = threading.Barrier(workers)
    codes: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        r = client.post(f"/api/timelock/{pair['qid']}/cancel", headers=headers)
        with lock:
            codes.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = (time.time() - t0) * 1000

    wins = sorted(c for c in codes if c == 200)
    loses = sorted(c for c in codes if c == 409)
    assert len(wins) == 1, f"第{seq}轮 胜方不唯一：{sorted(codes)}"
    assert len(loses) == workers - 1, f"第{seq}轮 败方应全为409：{sorted(codes)}"

    q_status, p_status = states(pair)
    assert (q_status, p_status) == ("cancelled", "cancelled"), (
        f"第{seq}轮 双态不一致：时锁={q_status} 提案={p_status}"
    )
    assert audit_cancel_count(pair["tcode"]) == 1, f"第{seq}轮 成功审计非一条"
    assert cancel_locks_left() == 0, f"第{seq}轮 互斥锁残留"
    print(
        f"round {seq:03d}: workers={workers} codes={sorted(codes)} "
        f"tl={q_status} prop={p_status} {elapsed:.1f}ms OK"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="race_tl_cancel 打压测")
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    dbmod.init_db()
    with TestClient(app) as client:
        headers = login(client, "guardian", "guardian123")
        for seq in range(args.rounds):
            one_round(client, headers, seq, args.workers)

    # 终局总核销：库内不得残留本脚本制造的双态分裂
    with dbmod.connect() as conn:
        drift = conn.execute(
            "SELECT COUNT(*) c FROM timelock_queue q JOIN proposals p ON p.id=q.proposal_id "
            "WHERE (q.status IN ('cancelled','executed','vetoed') AND p.status='queued') "
            "OR (q.status IN ('queued','ready') AND p.status!='queued')"
        ).fetchone()["c"]
    assert drift == 0, f"终局账实分裂 {drift} 条"
    print(f"race_tl_cancel: {args.rounds} rounds x {args.workers} workers, zero drift, PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
