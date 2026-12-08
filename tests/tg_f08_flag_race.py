"""tg_f08 · 争用失败测：调度与质检同时改 TG-2026-1204-02 的出售标记。

锁死的失败形态：互斥车道服务失效时，两个并发写请求各自通过“试样核验”
（或互相覆盖），两边都把 TG-2026-1204-02 写成可售，产生双写/重复正式行。

正确口径：
- 互斥车道按 ``run_no`` 串行化出售标记写（进程内车道锁 + SQLite
  ``BEGIN IMMEDIATE`` 事务双重互斥）；
- 种子 TG-2026-1204-02 试片章仍在 → 两个并发请求都必须被
  ``trial_stamp_present`` 拦下，最终出售栏空、``sale_tags`` 零行；
- 对已具备资格的正式批，并发双写至多一条正式可售行（第二个幂等
  ``already_tagged``），绝不“两边都写成可售”；
- 窑车 K-11 靠近窑口也不能把试样当可售装进窑；
- 只读质检席（view01）可核对、可退回调度条，但不能写出售标记；
- 根目录并发脚本 ``race_tg_f08_trial_sale.py --inproc`` 必须退出 0。
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from backend.mes import kiln_cars, mutex_lane, trial_sale
from backend.mes.trial_sale import TrialSaleBlocked

SEED_RUN = "TG-2026-1204-02"
FORMAL_RUN = "TG-2026-1204-01"
ROOT = Path(__file__).resolve().parents[1]


def _sale_count(conn, run_no: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM sale_tags WHERE run_no=?", (run_no,)
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 1. 互斥车道本身：临界区不得重叠
# ---------------------------------------------------------------------------

def test_mutex_lane_never_overlaps_critical_section():
    lane = "tg-f08-unit-lane"
    inside = 0
    max_inside = 0
    counter_lock = threading.Lock()

    def worker() -> None:
        nonlocal inside, max_inside
        with mutex_lane.lane_exclusive(lane):
            with counter_lock:
                inside += 1
                max_inside = max(max_inside, inside)
            time.sleep(0.05)  # 放大重叠窗口：无互斥时 max_inside 会 >1
            with counter_lock:
                inside -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert max_inside == 1


# ---------------------------------------------------------------------------
# 2. 种子争用：调度 + 质检同时改 TG-02 —— 两边都必须被试样闸拦住
# ---------------------------------------------------------------------------

def test_concurrent_dispatch_and_qc_on_seed_tg02_both_blocked(env):
    participants = [
        {"actor": "glaze01", "channel": "dispatch"},   # 调度/淋釉线
        {"actor": "kiln01", "channel": "qc"},          # 质检复核通道
    ]
    results = trial_sale.concurrent_sale_race(
        str(env.path), SEED_RUN, participants, mode="jia"
    )

    assert len(results) == 2
    for rec in results:
        assert rec["ok"] is False, rec
        assert rec["code"] == "trial_stamp_present", rec
        assert rec["actor"] in {"glaze01", "kiln01"}

    # 最终态：试片章还在，出售栏空，无正式可售行
    run = trial_sale.get_run_by_no(env.conn, SEED_RUN)
    assert run["trial_flag"] == 1
    assert int(run["sale_flag"] or 0) == 0
    assert not run.get("sale_tag")
    assert _sale_count(env.conn, SEED_RUN) == 0

    # 互斥车道留下争用痕（/api/mes/mutex 可读）
    traces = env.conn.execute(
        "SELECT lock_name, winner, loser FROM mutex_marks WHERE lock_name LIKE ?",
        (f"%{SEED_RUN}%",),
    ).fetchall()
    assert len(traces) >= 2
    assert all(SEED_RUN in r[0] for r in traces)


# ---------------------------------------------------------------------------
# 3. 有资格批次的并发双写：恰好一条正式行，不允许两边都写成可售
# ---------------------------------------------------------------------------

def test_concurrent_race_on_eligible_formal_run_yields_one_row(env):
    participants = [
        {"actor": "glaze01", "channel": "dispatch"},
        {"actor": "kiln01", "channel": "qc"},
    ]
    results = trial_sale.concurrent_sale_race(
        str(env.path), FORMAL_RUN, participants, mode="jia"
    )

    outcomes = sorted(r.get("outcome") or r.get("code") for r in results)
    assert outcomes == ["already_tagged", "tagged"], results
    assert all(r["ok"] for r in results), results

    run = trial_sale.get_run_by_no(env.conn, FORMAL_RUN)
    assert run["sale_flag"] == 1
    assert run["sale_tag"] == "可售批次"
    assert _sale_count(env.conn, FORMAL_RUN) == 1


def test_raw_db_concurrency_check_then_write_is_atomic(env):
    """不走进程车道、两线程直连 SQLite 同时改标：事务核验仍保证一行。"""
    from backend.mes import glaze_line, qc_delta

    run = glaze_line.create_run(
        env.conn,
        run_no="TG-RACE-DB-01",
        car_no="K-12",
        glaze_code="GZ-Race-1",
        status="qc_pass",
        trial_flag=0,
        spray_booth="SP-02",
    )
    qc_delta.register_sample(env.conn, "DE-RACE-01", int(run["id"]), 0.7)
    qc_delta.mark_returned(env.conn, "DE-RACE-01")
    qc_delta.stamp_row(env.conn, int(run["id"]), True, True)

    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def worker(actor: str) -> None:
        barrier.wait(timeout=10)
        conn = sqlite3.connect(str(env.path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            trial_sale.mark_sale_jia(conn, "TG-RACE-DB-01", actor=actor)
        except Exception as exc:  # 记录，不炸线程
            errors.append(exc)
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("glaze01",)),
        threading.Thread(target=worker, args=("kiln01",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == [], errors
    assert _sale_count(env.conn, "TG-RACE-DB-01") == 1


# ---------------------------------------------------------------------------
# 4. 窑车页核对：K-11 靠近窑口也不能把 TG-02 试样装进窑当可售
# ---------------------------------------------------------------------------

def test_k11_at_kiln_mouth_cannot_load_seed_trial_as_sale(env):
    conn = env.conn

    with pytest.raises(TrialSaleBlocked) as exc:
        kiln_cars.load_run_guarded(
            conn, "K-11", SEED_RUN, stage="kiln_mouth", actor="kiln01"
        )
    assert exc.value.code == "trial_cannot_load"

    car = kiln_cars.get_car(conn, "K-11")
    assert car["load_status"] == "idle"
    assert car["last_run_id"] is None

    # 窑车守卫不得顺手改喷釉位对中（五页互不串改）
    assert conn.execute(
        "SELECT gun_centered FROM spray_booths WHERE booth_code='SP-01'"
    ).fetchone()[0] == 1


def test_k11_loading_guard_allows_eligible_run(env):
    car = kiln_cars.load_run_guarded(
        env.conn, "K-08", FORMAL_RUN, stage="load", actor="kiln01"
    )
    assert car["car_no"] == "K-08"
    assert car["load_status"] == "loaded"
    assert car["last_run_id"] == 1


def test_cars_api_reports_k11_current_trial_marker(tg_client):
    token = tg_client.post(
        "/api/login", json={"username": "view01", "password": "view01"}
    ).json()["token"]
    r = tg_client.get("/api/mes/cars", headers={"X-Token": token})
    assert r.status_code == 200
    k11 = next(c for c in r.json()["items"] if c["car_no"] == "K-11")
    assert k11["current_run_no"] == SEED_RUN
    assert k11["current_trial_present"] is True
    assert k11["current_sale_visible"] is False


# ---------------------------------------------------------------------------
# 5. 只读质检席：核对标记 + 退回调度条；写出售标记被 403
# ---------------------------------------------------------------------------

def test_readonly_qc_seat_returns_rogue_dispatch_strip(tg_client, env):
    viewer = tg_client.post(
        "/api/login", json={"username": "view01", "password": "view01"}
    ).json()["token"]
    headers = {"X-Token": viewer}

    # 缺陷复现：旧调度条裸写出售字样到 TG-02
    env.conn.execute(
        "UPDATE glaze_runs SET sale_flag=1, sale_tag='可售批次' WHERE run_no=?",
        (SEED_RUN,),
    )
    env.conn.commit()

    review = tg_client.get(
        f"/api/mes/qc/review?run_no={SEED_RUN}", headers=headers
    )
    assert review.status_code == 200
    assert review.json()["verdict"] == "return_dispatch"

    # 只读席看见出售字样 → 退回调度条（QC 退回动作允许只读席执行）
    ret = tg_client.post(
        "/api/mes/qc/dispatch-return",
        json={"run_no": SEED_RUN, "reason": "试片章红圈还在，退回"},
        headers=headers,
    )
    assert ret.status_code == 200, ret.text
    assert ret.json()["cleared"] is True

    rows = tg_client.get(
        f"/api/mes/runs?q={SEED_RUN}", headers=headers
    ).json()["items"]
    row = next(x for x in rows if x["run_no"] == SEED_RUN)
    assert row["sale_flag"] == 0
    assert not row.get("sale_tag")
    assert row["marker"]["verdict"] == "ok"
    assert row["marker"]["trial_stamp_present"] is True

    # 只读席自己改出售标记仍然被拒
    denied = tg_client.post(
        f"/api/mes/runs/{SEED_RUN}/sale-mark",
        json={"mode": "jia"},
        headers=headers,
    )
    assert denied.status_code == 403


# ---------------------------------------------------------------------------
# 6. 根目录并发双请求脚本的进程内自检必须通过
# ---------------------------------------------------------------------------

def test_race_script_inproc_self_check_exits_zero():
    script = ROOT / "race_tg_f08_trial_sale.py"
    assert script.exists()
    proc = subprocess.run(
        [sys.executable, str(script), "--inproc"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert SEED_RUN in proc.stdout
    assert "安全" in proc.stdout or "SAFE" in proc.stdout.upper()
