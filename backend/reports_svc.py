"""治理报表：提案漏斗、时锁水位、算力集中度。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/funnel")
def proposal_funnel(user=Depends(current_user)):
    stages = [
        "draft",
        "published",
        "voting",
        "passed",
        "failed",
        "queued",
        "executed",
        "vetoed",
        "cancelled",
    ]
    with connect() as conn:
        counts = {
            r["status"]: r["c"]
            for r in conn.execute(
                "SELECT status, COUNT(*) c FROM proposals GROUP BY status"
            ).fetchall()
        }
        return {
            "stages": [{"status": s, "count": int(counts.get(s, 0))} for s in stages],
            "total": sum(counts.values()),
        }


@router.get("/cancel-consistency")
def cancel_consistency(user=Depends(current_user)):
    """取消时锁回写提案的跨表账实核销（voteseal-14 假绿落点）。

    双态分裂有两类，都点名时锁号与提案态，供报表页标红，
    禁止只改时锁页角标、让漏斗把分裂取消当成已清假绿：
      1. 时锁已终态（cancelled/executed/vetoed）而提案仍 queued；
      2. 时锁仍在排队（queued/ready）而提案已离队。
    """
    with connect() as conn:
        drifts = rows_to_list(
            conn.execute(
                "SELECT q.id AS queue_id, q.code AS timelock_code, "
                "q.status AS queue_status, q.proposal_id AS proposal_id, "
                "p.code AS proposal_code, p.status AS proposal_status "
                "FROM timelock_queue q JOIN proposals p ON p.id=q.proposal_id "
                "WHERE (q.status IN ('cancelled','executed','vetoed') "
                "       AND p.status='queued') "
                "   OR (q.status IN ('queued','ready') "
                "       AND p.status!='queued') "
                "ORDER BY q.id"
            ).fetchall()
        )
        return {
            "healthy": not drifts,
            "drift_count": len(drifts),
            "drifts": drifts,
        }


@router.get("/timelock-waterline")
def timelock_waterline(user=Depends(current_user)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) c, "
            "MIN(eta_at) min_eta, MAX(eta_at) max_eta "
            "FROM timelock_queue GROUP BY status"
        ).fetchall()
        overdue_ready = conn.execute(
            "SELECT COUNT(*) c FROM timelock_queue "
            "WHERE status='queued' AND eta_at <= strftime('%s','now')"
        ).fetchone()["c"]
        return {
            "by_status": [
                {
                    "status": r["status"],
                    "count": r["c"],
                    "min_eta": r["min_eta"],
                    "max_eta": r["max_eta"],
                }
                for r in rows
            ],
            "queued_past_eta": overdue_ready,
        }


@router.get("/power-concentration")
def power_concentration(user=Depends(current_user)):
    with connect() as conn:
        dels = conn.execute(
            "SELECT address, display_name, voting_power FROM delegates "
            "WHERE status='active' ORDER BY voting_power DESC"
        ).fetchall()
        total = sum(float(d["voting_power"]) for d in dels) or 1.0
        top = []
        cum = 0.0
        for i, d in enumerate(dels[:10], start=1):
            share = float(d["voting_power"]) / total
            cum += share
            top.append(
                {
                    "rank": i,
                    "address": d["address"],
                    "display_name": d["display_name"],
                    "voting_power": d["voting_power"],
                    "share": round(share, 6),
                    "cumulative_share": round(cum, 6),
                }
            )
        herfindahl = sum((float(d["voting_power"]) / total) ** 2 for d in dels)
        return {
            "active_delegates": len(dels),
            "total_power": total,
            "herfindahl": round(herfindahl, 6),
            "top": top,
        }


@router.get("/execution-latency")
def execution_latency(user=Depends(current_user)):
    """从入队到执行的时延分布（仅已执行条目）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT q.code, q.proposal_id, q.queued_at, q.executed_at, "
            "(q.executed_at - q.queued_at) AS latency_secs "
            "FROM timelock_queue q WHERE q.status='executed' AND q.executed_at IS NOT NULL "
            "ORDER BY q.id DESC"
        ).fetchall()
        latencies = [float(r["latency_secs"]) for r in rows if r["latency_secs"] is not None]
        avg = sum(latencies) / len(latencies) if latencies else 0.0
        return {
            "count": len(latencies),
            "avg_latency_secs": avg,
            "max_latency_secs": max(latencies) if latencies else 0.0,
            "min_latency_secs": min(latencies) if latencies else 0.0,
            "items": [
                {
                    "code": r["code"],
                    "proposal_id": r["proposal_id"],
                    "queued_at": r["queued_at"],
                    "executed_at": r["executed_at"],
                    "latency_secs": r["latency_secs"],
                }
                for r in rows
            ],
        }
