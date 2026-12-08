"""回收釉与淋釉克重同笔对齐。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_reclaim(conn: sqlite3.Connection, q: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM reclaim_batches WHERE 1=1"
    params: list[Any] = []
    if q:
        sql += " AND (batch_no LIKE ? OR pail_no LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like])
    sql += " ORDER BY id DESC LIMIT 200"
    cur = conn.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


def align_wet_reclaim(
    conn: sqlite3.Connection, run_id: int, wet_g: float, reclaim_g: float
) -> dict[str, Any]:
    conn.execute(
        "INSERT INTO align_pairs(run_id, wet_g, reclaim_g, aligned, written_at) VALUES (?,?,?,1,?)",
        (run_id, wet_g, reclaim_g, _now()),
    )
    conn.execute(
        "UPDATE glaze_runs SET wet_g=?, reclaim_g=?, updated_at=? WHERE id=?",
        (wet_g, reclaim_g, _now(), run_id),
    )
    conn.commit()
    cur = conn.execute(
        "SELECT * FROM align_pairs WHERE run_id=? ORDER BY id DESC LIMIT 1", (run_id,)
    )
    return dict(cur.fetchone())


def open_batch(conn: sqlite3.Connection, batch_no: str, run_id: int, pail_no: str, line_code: str) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO reclaim_batches(batch_no, run_id, pail_no, line_code, status)
        VALUES (?,?,?,?,'open')""",
        (batch_no, run_id, pail_no, line_code),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM reclaim_batches WHERE batch_no=?", (batch_no,))
    return dict(cur.fetchone())


def register_product_reclaim(
    conn: sqlite3.Connection,
    batch_no: str,
    run_id: int,
    pail_no: str,
    line_code: str,
    *,
    reclaim_g: float | None = None,
    wet_g: float | None = None,
    actor: str = "glaze01",
) -> dict[str, Any]:
    """登记回收釉为成品回收（tileglaze-08 回收釉页闸口）。

    带试片章红圈的试样批次，其釉水属于试样釉，**不得**当成成品回收登记；
    拦截时不写 ``reclaim_batches``。
    """
    from backend.mes import trial_sale

    row = conn.execute("SELECT * FROM glaze_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise KeyError(f"批次#{run_id}不存在")
    run = dict(row)
    if trial_sale.trial_stamp_present(run):
        raise trial_sale.TrialSaleBlocked(
            "trial_glaze_reclaim",
            f"{run['run_no']} 是带试片章的试样，其回收釉不得当成成品回收",
            batch_no=batch_no,
            run_id=run_id,
            actor=actor,
        )

    conn.execute(
        """INSERT INTO reclaim_batches
               (batch_no, run_id, reclaim_g, wet_g, aligned, pail_no, line_code, status)
           VALUES (?,?,?,?,0,?,?, 'product_reclaim')""",
        (batch_no, run_id, reclaim_g, wet_g, pail_no, line_code),
    )
    conn.commit()
    cur = conn.execute(
        "SELECT * FROM reclaim_batches WHERE batch_no=?", (batch_no,)
    )
    return dict(cur.fetchone())


def annotate_run_trial(
    conn: sqlite3.Connection, items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """给回收釉行补批次号与“是否试样釉”标记（回收釉页区分试样釉/成品回收）。"""
    cache: dict[int, dict[str, Any] | None] = {}
    annotated: list[dict[str, Any]] = []
    for item in items:
        row = dict(item)
        rid = row.get("run_id")
        if rid is not None:
            if rid not in cache:
                src = conn.execute(
                    "SELECT run_no, trial_flag, trial_released FROM glaze_runs WHERE id=?",
                    (rid,),
                ).fetchone()
                cache[rid] = dict(src) if src else None
            run = cache[rid]
            if run:
                stamp = bool(run["trial_flag"] and not run.get("trial_released"))
                row["run_no"] = run["run_no"]
                row["run_trial"] = 1 if stamp else 0
                row["trial_stamp_present"] = stamp
            else:
                row["run_trial"] = 0
                row["trial_stamp_present"] = False
        else:
            row["run_trial"] = 0
            row["trial_stamp_present"] = False
        annotated.append(row)
    return annotated

def reclaim_hint_0(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #0，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 0, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_1(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #1，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 1, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def pail_hint_2(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #2，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 2, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def wet_hint_3(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #3，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 3, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def reclaim_hint_4(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #4，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 4, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_5(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #5，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 5, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def pail_hint_6(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #6，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 6, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def wet_hint_7(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #7，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 7, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def reclaim_hint_8(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #8，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 8, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_9(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #9，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 9, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def pail_hint_10(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #10，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 10, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def wet_hint_11(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #11，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 11, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def reclaim_hint_12(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #12，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 12, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_13(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #13，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 13, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def pail_hint_14(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #14，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 14, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def wet_hint_15(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #15，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 15, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def reclaim_hint_16(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #16，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 16, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_17(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #17，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 17, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def pail_hint_18(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #18，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 18, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def wet_hint_19(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #19，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 19, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def reclaim_hint_20(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #20，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 20, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def align_hint_21(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """reclaim 领域提示 #21，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "reclaim", "hint": 21, "ctx_keys": list(base.keys()), "domain": "tileglaze"}
