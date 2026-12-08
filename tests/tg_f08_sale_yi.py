"""tg_f08 · 乙写法（yi）：误标只夹进影子扣留匣，解除试样后才原子升正。

主链路同一条：TG-2026-1204-02 试片章红圈还在时，调度条试图标可售。

乙口径（与甲口径互不混用）：
- 误标记录只写入 ``shadow_bins(kind='trial_sale_hold')``，``promoted=0``；
- 可售栏升正前批次始终保持试样：``trial_flag=1``、状态不得翻成 qc_pass
  （锁死“淋釉批次把试片章藏成量产假绿”）；
- 解除试样（``release_trial_yi``）必须先见色差质检章回齐；
- 升正（``promote_shadow_yi``）把 ``shadow_bins.promoted=1``、
  ``glaze_runs.sale_flag=1/sale_tag``、``sale_tags`` 正式行放在同一事务；
  未解除试样前升正必须失败且不留半成品。

“假绿”分属三层，本文件逐层锁：淋釉线服务（本模块写路径）、
淋釉批次（formatters/batch_marker 行真相）、色差质检服务（qc_stamp_ready）。
"""
from __future__ import annotations

import pytest

from backend.mes import qc_delta, shadow_hold, trial_sale
from backend.mes.trial_sale import (
    SALE_WORD,
    SHADOW_KIND,
    TRIAL_STAMP_RED,
    TrialSaleBlocked,
)

SEED_RUN = "TG-2026-1204-02"


def _run(env, run_no: str = SEED_RUN) -> dict:
    return trial_sale.get_run_by_no(env.conn, run_no)


def _give_tg02_qc_stamp(conn) -> None:
    """为 TG-2026-1204-02 补上色差样回传 + 双戳（质检章回齐）。"""
    run = _run_at(conn)
    qc_delta.register_sample(conn, "DE-TG-02", int(run["id"]), 0.92)
    qc_delta.mark_returned(conn, "DE-TG-02")
    qc_delta.stamp_row(conn, int(run["id"]), True, True)
    assert qc_delta.qc_stamp_ready(conn, int(run["id"])) is True


def _run_at(conn, run_no: str = SEED_RUN) -> dict:
    return trial_sale.get_run_by_no(conn, run_no)


# ---------------------------------------------------------------------------
# 1. 失败测乙：误标只进影子匣，批次保持试样，不得假绿
# ---------------------------------------------------------------------------

def test_yi_hold_only_tucks_record_into_shadow_box(env):
    conn = env.conn
    res = trial_sale.hold_trial_mislabel_yi(
        conn, SEED_RUN, actor="glaze01", channel="dispatch", reason="调度条误标可售"
    )
    assert res["outcome"] == "held_shadow"
    assert res["promoted"] == 0
    assert isinstance(res["bin_id"], int)

    bins = shadow_hold.list_bins(conn, kind=SHADOW_KIND)
    assert len(bins) == 1
    bin_row = bins[0]
    assert bin_row["promoted"] == 0
    payload = bin_row["payload_obj"]
    assert payload["run_no"] == SEED_RUN
    assert payload["attempted_label"] == SALE_WORD
    assert payload["actor"] == "glaze01"
    assert payload["channel"] == "dispatch"

    # 淋釉批次行真相：红圈还在、状态仍是淋釉中、出售栏空
    run = _run(env)
    assert run["trial_flag"] == 1
    assert int(run.get("trial_released") or 0) == 0
    assert run["status"] == "spraying"          # 不许偷翻 qc_pass 假绿
    assert int(run["sale_flag"]) == 0
    assert not run.get("sale_tag")
    assert not run.get("sale_mode")

    # 没有任何正式可售行（乙的升正还没发生）
    assert conn.execute("SELECT COUNT(*) FROM sale_tags").fetchone()[0] == 0

    # 批次展示层（淋釉批次页/格式化）必须仍认试样红圈
    marker = trial_sale.batch_marker(conn, run)
    assert marker["batch_kind"] == "试样"
    assert marker["trial_stamp"] == TRIAL_STAMP_RED
    assert marker["trial_stamp_present"] is True
    assert marker["sale_visible"] is False
    assert marker["dispatch_strip"] == "试样"


def test_yi_repeated_mislabel_each_held_as_separate_record(env):
    """重复误标留多条影子记录，但批次始终只有一个空出售栏。"""
    conn = env.conn
    b1 = trial_sale.hold_trial_mislabel_yi(conn, SEED_RUN, actor="glaze01")["bin_id"]
    b2 = trial_sale.hold_trial_mislabel_yi(conn, SEED_RUN, actor="kiln01", channel="qc")["bin_id"]
    assert b1 != b2
    assert len(shadow_hold.list_bins(conn, kind=SHADOW_KIND)) == 2
    run = _run(env)
    assert run["trial_flag"] == 1 and run["sale_flag"] == 0
    assert conn.execute("SELECT COUNT(*) FROM sale_tags").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. 质检层闸：质检章未回，解除试样与升正都不允许
# ---------------------------------------------------------------------------

def test_yi_release_blocked_before_qc_stamp(env):
    conn = env.conn
    trial_sale.hold_trial_mislabel_yi(conn, SEED_RUN, actor="glaze01")

    with pytest.raises(TrialSaleBlocked) as exc:
        trial_sale.release_trial_yi(conn, SEED_RUN, actor="view01")
    assert exc.value.code == "qc_stamp_missing"

    run = _run(env)
    assert run["trial_flag"] == 1
    assert int(run.get("trial_released") or 0) == 0


def test_yi_promote_blocked_while_red_stamp_present(env):
    conn = env.conn
    bin_id = trial_sale.hold_trial_mislabel_yi(conn, SEED_RUN, actor="glaze01")["bin_id"]

    with pytest.raises(TrialSaleBlocked) as exc:
        trial_sale.promote_shadow_yi(conn, bin_id=bin_id, actor="glaze01")
    assert exc.value.code == "trial_still_present"

    # 失败不得升正：匣未 promoted、出售栏空、无正式行
    bin_row = conn.execute("SELECT promoted FROM shadow_bins WHERE id=?", (bin_id,)).fetchone()
    assert bin_row[0] == 0
    run = _run(env)
    assert run["sale_flag"] == 0 and not run["sale_tag"]
    assert conn.execute("SELECT COUNT(*) FROM sale_tags").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 3. 乙正向：质检回章 → 正规解除试样 → 原子升正
# ---------------------------------------------------------------------------

def test_yi_release_then_atomic_promote(env):
    conn = env.conn
    bin_id = trial_sale.hold_trial_mislabel_yi(
        conn, SEED_RUN, actor="glaze01", reason="误标待升正"
    )["bin_id"]

    _give_tg02_qc_stamp(conn)

    released = trial_sale.release_trial_yi(conn, SEED_RUN, actor="qc-desk")
    assert released["outcome"] == "trial_released"
    run = _run(env)
    assert run["trial_flag"] == 0
    assert int(run["trial_released"]) == 1

    promoted = trial_sale.promote_shadow_yi(conn, bin_id=bin_id, actor="glaze01")
    assert promoted["outcome"] == "promoted"
    assert promoted["bin_id"] == bin_id

    # 同一事务的三处落库必须同时成立
    bin_row = conn.execute("SELECT promoted FROM shadow_bins WHERE id=?", (bin_id,)).fetchone()
    assert bin_row[0] == 1
    run = _run(env)
    assert run["sale_flag"] == 1
    assert run["sale_tag"] == SALE_WORD
    assert run["sale_mode"] == "yi"

    tags = conn.execute("SELECT * FROM sale_tags WHERE run_no=?", (SEED_RUN,)).fetchall()
    assert len(tags) == 1
    tag = dict(tags[0])
    assert tag["mode"] == "yi_promote"
    assert tag["status"] == "formal"
    assert tag["bin_id"] == bin_id

    marker = trial_sale.batch_marker(conn, run)
    assert marker["trial_stamp_present"] is False
    assert marker["sale_visible"] is True
    assert marker["sale_text"] == SALE_WORD
    assert marker["verdict"] == "ok"

    # 升正幂等：再推一次不产生第二条正式行、不重复改匣
    again = trial_sale.promote_shadow_yi(conn, bin_id=bin_id, actor="glaze01")
    assert again["outcome"] == "already_promoted"
    assert conn.execute("SELECT COUNT(*) FROM sale_tags WHERE run_no=?", (SEED_RUN,)).fetchone()[0] == 1


def test_yi_promote_missing_bin_raises_without_writes(env):
    conn = env.conn
    _give_tg02_qc_stamp(conn)
    trial_sale.release_trial_yi(conn, SEED_RUN, actor="qc-desk")
    with pytest.raises(KeyError):
        trial_sale.promote_shadow_yi(conn, bin_id=999999, actor="glaze01")
    run = _run(env)
    assert run["sale_flag"] == 0
    assert conn.execute("SELECT COUNT(*) FROM sale_tags").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 4. 三层假绿锁：裸调度条把试批写成可售时，批次标记 + 质检裁决必须要求退回
#    （只读质检席看见出售字样 → 退回调度条；试片章保留）
# ---------------------------------------------------------------------------

def test_rogue_sale_over_trial_is_flagged_and_returned_by_qc_layer(env):
    conn = env.conn
    # 复现题面缺陷态：绕过所有写路径，旧调度条裸写出售字样
    conn.execute(
        "UPDATE glaze_runs SET sale_flag=1, sale_tag=? WHERE run_no=?",
        (SALE_WORD, SEED_RUN),
    )
    conn.commit()

    run = _run(env)
    marker = trial_sale.batch_marker(conn, run)
    assert marker["trial_stamp_present"] is True
    assert marker["sale_flag"] is True
    assert marker["sale_visible"] is False      # 红圈在，出售不是合法可见
    assert marker["verdict"] == "return_dispatch"
    assert marker["return_required"] is True

    review = qc_delta.review_dispatch_strip(conn, SEED_RUN)
    assert review["verdict"] == "return_dispatch"
    assert any("试片章" in r or "试样" in r for r in review["reasons"])

    ret = qc_delta.return_dispatch_strip(
        conn, SEED_RUN, actor="view01", reason="只读质检席核对：试片章未撤，退回调度条"
    )
    assert ret["cleared"] is True
    assert ret["event_type"] == "dispatch_return"

    run_after = _run(env)
    assert run_after["sale_flag"] == 0
    assert not run_after["sale_tag"]
    assert run_after["trial_flag"] == 1        # 退回只撤出售条，不撤试片章
    assert qc_delta.review_dispatch_strip(conn, SEED_RUN)["verdict"] == "ok"

    evt = conn.execute(
        "SELECT detail FROM run_events WHERE run_id=? AND event_type='dispatch_return' ORDER BY id DESC LIMIT 1",
        (int(run_after["id"]),),
    ).fetchone()
    assert evt is not None and "view01" in evt[0]


# ---------------------------------------------------------------------------
# 5. HTTP 端到端乙流程：operator 误标入匣 → 质检补章（服务层同库）→ 解除 → 升正
# ---------------------------------------------------------------------------

def test_yi_http_end_to_end(tg_client, env):
    token = tg_client.post(
        "/api/login", json={"username": "glaze01", "password": "glaze01"}
    ).json()["token"]
    headers = {"X-Token": token}

    r = tg_client.post(
        f"/api/mes/runs/{SEED_RUN}/sale-mark",
        json={"mode": "yi", "reason": "页面调度条误标"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "held_shadow"
    bin_id = body["bin_id"]

    shadow = tg_client.get("/api/mes/shadow", headers=headers).json()["items"]
    assert any(b["id"] == bin_id and b["kind"] == SHADOW_KIND for b in shadow)

    # 质检章回齐（用同一临时库的服务连接补数据并提交）
    _give_tg02_qc_stamp(env.conn)

    rr = tg_client.post(
        f"/api/mes/runs/{SEED_RUN}/trial-release",
        json={"reason": "色差双戳回齐，解除试样"},
        headers=headers,
    )
    assert rr.status_code == 200, rr.text
    assert rr.json()["outcome"] == "trial_released"

    pr = tg_client.post(f"/api/mes/shadow/{bin_id}/promote", json={}, headers=headers)
    assert pr.status_code == 200, pr.text
    assert pr.json()["outcome"] == "promoted"

    g = tg_client.get(f"/api/mes/runs?q={SEED_RUN}", headers=headers).json()["items"]
    row = next(x for x in g if x["run_no"] == SEED_RUN)
    assert row["marker"]["sale_visible"] is True
    assert row["marker"]["sale_text"] == SALE_WORD
