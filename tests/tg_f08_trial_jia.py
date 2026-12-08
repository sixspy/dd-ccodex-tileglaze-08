"""tg_f08 · 甲写法（jia）：可售改标与试样标记核验放进同一数据库事务。

主链路：TG-2026-1204-02 砖角还带着试片章（trial_flag=1，红圈），
停在喷釉位 SP-01、挂窑车 K-11，调度条却把它标成可售批次。

甲口径（与乙口径互不混用）：
- 改标与 ``trial_flag`` 核验在同一个 ``BEGIN IMMEDIATE`` 事务内；
- 事务内仍是试样 → 整笔回滚并抛 ``TrialSaleBlocked(code='trial_stamp_present')``；
- 正式可售行 ``sale_tags`` 不增、``glaze_runs.sale_flag`` 保持 0；
- 甲路径不写影子扣留匣（那是乙写法的口径）。

本文件同时锁住题面五个核对点中属于淋釉线侧的两处：
喷釉位 SP-01 喷枪对中不得被本修复改动；试样釉回收不得登记为成品回收。
"""
from __future__ import annotations

import pytest

from backend.mes import glaze_line, qc_delta, reclaim, trial_sale
from backend.mes.trial_sale import SALE_WORD, SHADOW_KIND, TrialSaleBlocked

SEED_RUN = "TG-2026-1204-02"
FORMAL_RUN = "TG-2026-1204-01"
SEED_CAR = "K-11"
SEED_BOOTH = "SP-01"


def _run(env, run_no: str = SEED_RUN) -> dict:
    return trial_sale.get_run_by_no(env.conn, run_no)


# ---------------------------------------------------------------------------
# 0. 先复现种子态：试样仍在，出售栏空着（缺陷是“没有闸”，不是数据已脏）
# ---------------------------------------------------------------------------

def test_seed_reproduction_tg02_carries_trial_stamp_at_sp01(env):
    run = _run(env)
    assert run["run_no"] == SEED_RUN
    assert run["trial_flag"] == 1            # 砖角试片章
    assert run["spray_booth"] == SEED_BOOTH  # 停在喷釉位 SP-01
    assert run["car_no"] == SEED_CAR         # 挂 K-11
    assert run["status"] == "spraying"
    assert int(run.get("sale_flag") or 0) == 0
    assert not run.get("sale_tag")           # 出售栏初始必须空

    marker = trial_sale.batch_marker(env.conn, run)
    assert marker["trial_stamp_present"] is True
    assert "试片章" in marker["trial_stamp"]
    assert marker["sale_visible"] is False
    assert marker["sale_text"] == ""
    assert marker["dispatch_strip"] == "试样"


# ---------------------------------------------------------------------------
# 1. 失败测甲：淋釉线服务把试样批次写成可售 —— 同事务核验必须拦下
# ---------------------------------------------------------------------------

def test_jia_blocks_trial_sale_inside_one_transaction_and_adds_no_formal_row(env):
    conn = env.conn

    with pytest.raises(TrialSaleBlocked) as exc:
        trial_sale.mark_sale_jia(conn, SEED_RUN, actor="glaze01", reason="调度条试标")

    assert exc.value.code == "trial_stamp_present"
    assert exc.value.http_status == 400
    assert SEED_RUN in exc.value.message

    # 出售栏必须空着：调度条不能盖住试样标记
    run = _run(env)
    assert run["sale_flag"] == 0
    assert not run.get("sale_tag")
    assert not run.get("sale_mode")

    # 正式可售行不增
    tag_count = conn.execute(
        "SELECT COUNT(*) FROM sale_tags WHERE run_no=?", (SEED_RUN,)
    ).fetchone()[0]
    assert tag_count == 0

    # 甲口径不得借用乙的影子匣
    shadow_count = conn.execute(
        "SELECT COUNT(*) FROM shadow_bins WHERE kind=?", (SHADOW_KIND,)
    ).fetchone()[0]
    assert shadow_count == 0

    # 回滚后连接仍可正常读写（事务边界干净）
    again = trial_sale.get_run_by_no(conn, SEED_RUN)
    assert again["trial_flag"] == 1


def test_jia_block_leaves_no_half_written_audit_or_tag(env):
    """失败回滚不得留下半笔：无 sale_tags、无 sale_tag_jia 事件。"""
    conn = env.conn
    with pytest.raises(TrialSaleBlocked):
        trial_sale.mark_sale_jia(conn, SEED_RUN, actor="glaze01")

    events = conn.execute(
        "SELECT event_type FROM run_events WHERE run_id=?",
        (int(_run(env)["id"]),),
    ).fetchall()
    assert [r[0] for r in events] == []
    assert conn.execute("SELECT COUNT(*) FROM sale_tags").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. 甲写法正向：非试样且质检章已回的正式批次，同事务落一条正式可售行
# ---------------------------------------------------------------------------

def test_jia_formal_qc_ready_run_commits_exactly_one_formal_row(env):
    conn = env.conn
    formal = _run(env, FORMAL_RUN)
    assert formal["trial_flag"] == 0
    # 种子正式批：DE-TG-01 已回 + stamp_rows 双戳 stamped=1
    assert qc_delta.qc_stamp_ready(conn, int(formal["id"])) is True

    res = trial_sale.mark_sale_jia(conn, FORMAL_RUN, actor="glaze01")
    assert res["outcome"] == "tagged"
    assert res["mode"] == "jia"

    run = _run(env, FORMAL_RUN)
    assert run["sale_flag"] == 1
    assert run["sale_tag"] == SALE_WORD
    assert run["sale_mode"] == "jia"

    rows = conn.execute(
        "SELECT * FROM sale_tags WHERE run_no=?", (FORMAL_RUN,)
    ).fetchall()
    assert len(rows) == 1
    assert dict(rows[0])["mode"] == "jia"
    assert dict(rows[0])["status"] == "formal"

    marker = trial_sale.batch_marker(conn, run)
    assert marker["sale_visible"] is True
    assert marker["sale_text"] == SALE_WORD

    # 重复改标幂等：正式可售行不重复增加（争用/双请求的基础）
    second = trial_sale.mark_sale_jia(conn, FORMAL_RUN, actor="glaze01")
    assert second["outcome"] == "already_tagged"
    assert conn.execute(
        "SELECT COUNT(*) FROM sale_tags WHERE run_no=?", (FORMAL_RUN,)
    ).fetchone()[0] == 1


def test_jia_also_requires_qc_stamp_before_sale_word(env):
    """质检章未回之前，出售字样不得出现（色差质检层闸口在同一事务内）。"""
    run = glaze_line.create_run(
        env.conn,
        run_no="TG-TEST-NOQC-01",
        car_no="K-09",
        glaze_code="GZ-Test-1",
        status="qc_pass",
        trial_flag=0,
        spray_booth="SP-02",
    )

    with pytest.raises(TrialSaleBlocked) as exc:
        trial_sale.mark_sale_jia(env.conn, run["run_no"], actor="glaze01")
    assert exc.value.code == "qc_stamp_missing"

    row = env.conn.execute(
        "SELECT sale_flag FROM glaze_runs WHERE id=?", (run["id"],)
    ).fetchone()
    assert row[0] == 0
    assert env.conn.execute(
        "SELECT COUNT(*) FROM sale_tags WHERE run_id=?", (run["id"],)
    ).fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 3. 五页核对点 · 喷釉位：本修复不得改 SP-01 喷枪对中
# ---------------------------------------------------------------------------

def test_sp01_gun_centering_remains_untouched_by_f08(env):
    conn = env.conn
    before = dict(
        conn.execute(
            "SELECT gun_centered, holder FROM spray_booths WHERE booth_code='SP-01'"
        ).fetchone()
    )
    assert before["gun_centered"] == 1  # 种子：喷枪已对中，占用 glaze01

    with pytest.raises(TrialSaleBlocked):
        trial_sale.mark_sale_jia(conn, SEED_RUN, actor="glaze01")

    after = dict(
        conn.execute(
            "SELECT gun_centered, holder FROM spray_booths WHERE booth_code='SP-01'"
        ).fetchone()
    )
    assert after == before
    assert after["gun_centered"] == 1


# ---------------------------------------------------------------------------
# 4. 五页核对点 · 回收釉：试样釉不得当成成品釉回收登记
# ---------------------------------------------------------------------------

def test_trial_glaze_reclaim_is_rejected_as_product_reclaim(env):
    conn = env.conn
    run2 = _run(env)

    with pytest.raises(TrialSaleBlocked) as exc:
        reclaim.register_product_reclaim(
            conn,
            batch_no="RC-TRIAL-02",
            run_id=int(run2["id"]),
            pail_no="PAIL-T-02",
            line_code="L1",
            reclaim_g=40.0,
            wet_g=1150.0,
            actor="glaze01",
        )
    assert exc.value.code == "trial_glaze_reclaim"

    assert conn.execute(
        "SELECT COUNT(*) FROM reclaim_batches WHERE batch_no='RC-TRIAL-02'"
    ).fetchone()[0] == 0

    items = reclaim.list_reclaim(conn)
    annotated = reclaim.annotate_run_trial(conn, items)
    rc01 = next(r for r in annotated if r["batch_no"] == "RC-TG-01")
    assert rc01["run_trial"] == 0  # 正式批 TG-...-01 的回收釉照常
    assert not any(r["batch_no"] == "RC-TRIAL-02" for r in annotated)


# ---------------------------------------------------------------------------
# 5. HTTP 口径：甲端点对试样返回 400 业务码；只读席不能写出售标记
# ---------------------------------------------------------------------------

def test_jia_http_endpoint_and_readonly_seat(tg_client):
    operator = tg_client.post(
        "/api/login", json={"username": "glaze01", "password": "glaze01"}
    ).json()["token"]
    viewer = tg_client.post(
        "/api/login", json={"username": "view01", "password": "view01"}
    ).json()["token"]

    r = tg_client.post(
        f"/api/mes/runs/{SEED_RUN}/sale-mark",
        json={"mode": "jia"},
        headers={"X-Token": operator},
    )
    assert r.status_code == 400
    body = r.json()
    assert body["ok"] is False
    assert body["code"] == "trial_stamp_present"

    # 只读质检席：核对可以，写入出售标记一律 403
    rv = tg_client.post(
        f"/api/mes/runs/{SEED_RUN}/sale-mark",
        json={"mode": "jia"},
        headers={"X-Token": viewer},
    )
    assert rv.status_code == 403

    # 只读席核对淋釉批次页数据：试片章在、出售栏空
    g = tg_client.get(
        f"/api/mes/runs?q={SEED_RUN}", headers={"X-Token": viewer}
    )
    assert g.status_code == 200
    row = next(x for x in g.json()["items"] if x["run_no"] == SEED_RUN)
    assert row["trial_flag"] == 1
    assert row["marker"]["trial_stamp_present"] is True
    assert row["marker"]["sale_visible"] is False
    assert row["marker"]["sale_text"] == ""
