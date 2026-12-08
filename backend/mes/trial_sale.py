"""tileglaze-08 切口 #08：试样砖被调度标成可售批次。

种子锚点：``TG-2026-1204-02``（``trial_flag=1``，砖角试片章红圈，
停在喷釉位 SP-01、挂窑车 K-11）。调度条不得把它标成可售。

两种正确性写法，口径严格分开、不得混用：

* **甲（jia，事务核验）**：``mark_sale_jia`` 把“可售改标 + 试样标记核验”
  放进同一个 ``BEGIN IMMEDIATE`` 事务；事务内仍是试样（或质检章未回齐）
  就整笔回滚并抛 :class:`TrialSaleBlocked`，正式可售行 ``sale_tags`` 不增。
  甲路径不触碰影子匣。

* **乙（yi，影子扣留 + 原子升正）**：``hold_trial_mislabel_yi`` 把误标记录
  只夹进 ``shadow_bins(kind='trial_sale_hold')``，批次出售栏保持空、试片章
  不动（杜绝把试片章藏成量产假绿）；质检章回齐后 ``release_trial_yi`` 正规
  解除试样；``promote_shadow_yi`` 在同一事务内把匣子置 promoted、出售栏置正、
  写正式可售行。

并发：``concurrent_sale_race`` 与 HTTP 写路径都经
:mod:`backend.mes.mutex_lane` 按 ``run_no`` 互斥，叠加 SQLite
``BEGIN IMMEDIATE`` 事务，调度与质检同时改标也不会两边写成可售。

三层假绿分别在各自层拦截，不靠单点开关救齐：
淋釉线服务（本模块写路径）→ 淋釉批次（:func:`batch_marker` / formatters）
→ 色差质检服务（:func:`qc_delta.qc_stamp_ready` / review / return）。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

from backend.mes import mutex_lane, qc_delta

SALE_WORD = "可售批次"
TRIAL_STAMP_TEXT = "试片章"
TRIAL_STAMP_RED = "试片章·红圈"
SHADOW_KIND = "trial_sale_hold"
LANE_PREFIX = "trial-sale:"


class TrialSaleBlocked(Exception):
    """试样/质检/窑车闸口拒绝出售标记；``code`` 供 API 与测试锁定。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        **extra: Any,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.extra = extra


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def lane_name(run_no: str) -> str:
    return f"{LANE_PREFIX}{run_no}"


def get_run_by_no(conn: sqlite3.Connection, run_no: str) -> dict[str, Any]:
    cur = conn.execute("SELECT * FROM glaze_runs WHERE run_no=?", (run_no,))
    row = cur.fetchone()
    if not row:
        raise KeyError(f"批次{run_no}不存在")
    return dict(row)


def trial_stamp_present(run: dict[str, Any]) -> bool:
    """砖角试片章红圈是否还在：``trial_flag=1`` 且未走乙路径正规解除。"""
    return bool(run.get("trial_flag")) and not int(run.get("trial_released") or 0)


# ---------------------------------------------------------------------------
# 淋釉批次层：行真相 → 页面/只读席看到的标记（调度条不得盖住试片章）
# ---------------------------------------------------------------------------

def batch_marker(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    """把 ``glaze_runs`` 行翻译成调度/质检/页面共用的标记视图。

    出售字样“合法可见”的充要条件：已正式置正（sale_flag）且试片章已撤
    且色差质检章回齐。任何“试片章在却有出售标记”的不一致态都裁决为
    ``return_dispatch``，供只读质检席退回调度条。
    """
    run_id = int(run["id"])
    qc_ready = qc_delta.qc_stamp_ready(conn, run_id)
    stamp = trial_stamp_present(run)
    sale_flag = int(run.get("sale_flag") or 0) == 1
    sale_visible = sale_flag and not stamp and qc_ready
    released = int(run.get("trial_released") or 0) == 1

    if stamp:
        batch_kind = "试样"
        trial_stamp = TRIAL_STAMP_RED
        dispatch_strip = "试样"
    elif released:
        batch_kind = "试样已解除"
        trial_stamp = "试片章已撤除"
        dispatch_strip = SALE_WORD if sale_visible else "试样已解除"
    else:
        batch_kind = "量产"
        trial_stamp = ""
        dispatch_strip = SALE_WORD if sale_visible else ""

    improper = sale_flag and (stamp or not qc_ready)
    return {
        "run_no": run.get("run_no"),
        "batch_kind": batch_kind,
        "trial_stamp": trial_stamp,
        "trial_stamp_present": stamp,
        "qc_stamp_returned": qc_ready,
        "sale_flag": sale_flag,
        "sale_text": SALE_WORD if sale_visible else "",
        "sale_visible": sale_visible,
        "dispatch_strip": dispatch_strip,
        "return_required": improper,
        "verdict": "return_dispatch" if improper else "ok",
        "mode": run.get("sale_mode"),
    }


# ---------------------------------------------------------------------------
# 甲写法：同事务核验 + 改标；仍是试样则整笔失败，正式可售行不增
# ---------------------------------------------------------------------------

def mark_sale_jia(
    conn: sqlite3.Connection,
    run_no: str,
    *,
    actor: str = "dispatcher",
    reason: str = "",
) -> dict[str, Any]:
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        run = get_run_by_no(conn, run_no)

        # 核验 1：试片章红圈还在 → 同事务失败回滚（甲口径核心）
        if trial_stamp_present(run):
            conn.rollback()
            raise TrialSaleBlocked(
                "trial_stamp_present",
                f"{run_no} 砖角试片章红圈还在，甲写法同事务核验失败：仍是试样，不得标可售",
                run_no=run_no,
                actor=actor,
            )

        # 核验 2：质检章未回齐 → 出售字样不得出现
        if not qc_delta.qc_stamp_ready(conn, int(run["id"])):
            conn.rollback()
            raise TrialSaleBlocked(
                "qc_stamp_missing",
                f"{run_no} 色差质检章未回齐，出售字样不得出现",
                run_no=run_no,
                actor=actor,
            )

        existing = conn.execute(
            "SELECT id FROM sale_tags WHERE run_id=? AND status='formal'",
            (run["id"],),
        ).fetchone()
        if existing:
            conn.commit()
            return {
                "outcome": "already_tagged",
                "run_no": run_no,
                "tag_id": existing["id"],
                "sale_text": SALE_WORD,
                "mode": "jia",
                "actor": actor,
            }

        cur = conn.execute(
            """INSERT INTO sale_tags
                   (run_id, run_no, mode, label, status, bin_id, actor, reason, created_at)
               VALUES (?, ?, 'jia', ?, 'formal', NULL, ?, ?, ?)""",
            (run["id"], run_no, SALE_WORD, actor, reason, now),
        )
        tag_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE glaze_runs SET sale_flag=1, sale_tag=?, sale_mode='jia', updated_at=? "
            "WHERE id=?",
            (SALE_WORD, now, run["id"]),
        )
        detail = f"甲写法同事务核验通过并置正可售（{actor}）"
        if reason:
            detail += f"：{reason}"
        conn.execute(
            "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
            (run["id"], "sale_tag_jia", detail, now),
        )
        conn.commit()
    except TrialSaleBlocked:
        raise
    except Exception:
        conn.rollback()
        raise

    return {
        "outcome": "tagged",
        "run_no": run_no,
        "tag_id": tag_id,
        "sale_text": SALE_WORD,
        "mode": "jia",
        "actor": actor,
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# 乙写法第一步：误标只入影子扣留匣，批次保持试样（不做假绿）
# ---------------------------------------------------------------------------

def hold_trial_mislabel_yi(
    conn: sqlite3.Connection,
    run_no: str,
    *,
    actor: str = "dispatcher",
    channel: str = "dispatch",
    attempted_label: str = SALE_WORD,
    reason: str = "",
) -> dict[str, Any]:
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        run = get_run_by_no(conn, run_no)
        payload = {
            "run_no": run_no,
            "run_id": int(run["id"]),
            "actor": actor,
            "channel": channel,
            "attempted_label": attempted_label,
            "reason": reason,
            "at": now,
            "phase": "held",
            "trial_flag": int(run.get("trial_flag") or 0),
        }
        cur = conn.execute(
            "INSERT INTO shadow_bins(kind, payload, promoted) VALUES (?, ?, 0)",
            (SHADOW_KIND, json.dumps(payload, ensure_ascii=False)),
        )
        bin_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
            (
                run["id"],
                "trial_sale_shadow",
                f"乙写法：{channel}:{actor} 误标 {attempted_label} 仅入影子扣留匣#{bin_id}，"
                f"批次保持试样、出售栏留空",
                now,
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "outcome": "held_shadow",
        "bin_id": bin_id,
        "run_no": run_no,
        "promoted": 0,
        "sale_flag": int(run.get("sale_flag") or 0),
        "trial_stamp_present": trial_stamp_present(run),
        "channel": channel,
        "actor": actor,
    }


# ---------------------------------------------------------------------------
# 乙写法前置：质检章回齐后正规解除试样（撤红圈的唯一 sanctioned 路径）
# ---------------------------------------------------------------------------

def release_trial_yi(
    conn: sqlite3.Connection,
    run_no: str,
    *,
    actor: str = "qc",
    reason: str = "",
) -> dict[str, Any]:
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        run = get_run_by_no(conn, run_no)
        if not trial_stamp_present(run):
            conn.commit()
            return {"outcome": "already_released", "run_no": run_no, "actor": actor}

        if not qc_delta.qc_stamp_ready(conn, int(run["id"])):
            conn.rollback()
            raise TrialSaleBlocked(
                "qc_stamp_missing",
                f"{run_no} 色差质检章未回齐，不得解除试样（试片章红圈不得撤）",
                run_no=run_no,
                actor=actor,
            )

        conn.execute(
            "UPDATE glaze_runs SET trial_flag=0, trial_released=1, updated_at=? WHERE id=?",
            (now, run["id"]),
        )
        detail = f"质检章回齐，正规解除试样（{actor}）"
        if reason:
            detail += f"：{reason}"
        conn.execute(
            "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
            (run["id"], "trial_released", detail, now),
        )
        conn.commit()
    except TrialSaleBlocked:
        raise
    except Exception:
        conn.rollback()
        raise

    return {"outcome": "trial_released", "run_no": run_no, "actor": actor}


# ---------------------------------------------------------------------------
# 乙写法第二步：解除试样后，影子记录升正与出售栏置正原子完成
# ---------------------------------------------------------------------------

def promote_shadow_yi(
    conn: sqlite3.Connection,
    bin_id: int | None = None,
    run_no: str | None = None,
    *,
    actor: str = "dispatcher",
) -> dict[str, Any]:
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if bin_id is not None:
            bin_row = conn.execute(
                "SELECT * FROM shadow_bins WHERE id=?", (bin_id,)
            ).fetchone()
        else:
            if not run_no:
                raise ValueError("promote_shadow_yi 需要 bin_id 或 run_no")
            bin_row = conn.execute(
                "SELECT * FROM shadow_bins WHERE kind=? AND payload LIKE ? "
                "ORDER BY id DESC LIMIT 1",
                (SHADOW_KIND, f'%"run_no": "{run_no}"%'),
            ).fetchone()

        if not bin_row:
            conn.rollback()
            raise KeyError(f"影子扣留记录#{bin_id or run_no}不存在")

        bin_dict = dict(bin_row)
        if int(bin_dict.get("promoted") or 0) == 1:
            conn.commit()
            return {
                "outcome": "already_promoted",
                "bin_id": bin_dict["id"],
                "run_no": run_no,
                "actor": actor,
            }

        payload = json.loads(bin_dict.get("payload") or "{}")
        target_no = payload.get("run_no") or run_no
        assert target_no is not None
        run = get_run_by_no(conn, target_no)

        if trial_stamp_present(run):
            conn.rollback()
            raise TrialSaleBlocked(
                "trial_still_present",
                f"{target_no} 试片章红圈尚未解除，影子扣留匣不得升正",
                bin_id=bin_dict["id"],
                run_no=target_no,
                actor=actor,
            )
        if not qc_delta.qc_stamp_ready(conn, int(run["id"])):
            conn.rollback()
            raise TrialSaleBlocked(
                "qc_stamp_missing",
                f"{target_no} 色差质检章未回齐，影子记录不得升正",
                bin_id=bin_dict["id"],
                run_no=target_no,
                actor=actor,
            )

        # 原子升正：匣子置 promoted + 正式可售行 + 出售栏置正，同事务
        conn.execute("UPDATE shadow_bins SET promoted=1 WHERE id=?", (bin_dict["id"],))

        existing = conn.execute(
            "SELECT id FROM sale_tags WHERE run_id=? AND status='formal'",
            (run["id"],),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE glaze_runs SET sale_flag=1, sale_tag=?, sale_mode='yi', updated_at=? "
                "WHERE id=?",
                (SALE_WORD, now, run["id"]),
            )
            conn.commit()
            return {
                "outcome": "already_tagged",
                "bin_id": bin_dict["id"],
                "tag_id": existing["id"],
                "run_no": target_no,
                "sale_text": SALE_WORD,
                "mode": "yi_promote",
                "actor": actor,
            }

        cur = conn.execute(
            """INSERT INTO sale_tags
                   (run_id, run_no, mode, label, status, bin_id, actor, reason, created_at)
               VALUES (?, ?, 'yi_promote', ?, 'formal', ?, ?, 'yi 影子匣原子升正', ?)""",
            (run["id"], target_no, SALE_WORD, bin_dict["id"], actor, now),
        )
        tag_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE glaze_runs SET sale_flag=1, sale_tag=?, sale_mode='yi', updated_at=? "
            "WHERE id=?",
            (SALE_WORD, now, run["id"]),
        )
        conn.execute(
            "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
            (
                run["id"],
                "sale_tag_yi_promote",
                f"乙写法影子匣#{bin_dict['id']} 解除试样后原子升正可售（{actor}）",
                now,
            ),
        )
        conn.commit()
    except TrialSaleBlocked:
        raise
    except Exception:
        conn.rollback()
        raise

    return {
        "outcome": "promoted",
        "bin_id": bin_dict["id"],
        "tag_id": tag_id,
        "run_no": target_no,
        "sale_text": SALE_WORD,
        "mode": "yi_promote",
        "actor": actor,
    }


# ---------------------------------------------------------------------------
# 争用编排：调度与质检两个线程/请求同时改同一批次出售标记
# ---------------------------------------------------------------------------

def concurrent_sale_race(
    db_path: str,
    run_no: str,
    participants: list[dict[str, str]],
    *,
    mode: str = "jia",
    connect_timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """在 ``db_path`` 上用真实线程 + 独立连接并发执行出售标记。

    每个参与者一个线程，``Barrier`` 对齐后进入同名互斥车道；车道内开
    独立 SQLite 连接执行写路径，并把裁决写入 ``mutex_marks``。
    """
    import os

    barrier = threading.Barrier(len(participants))
    results: list[dict[str, Any]] = []
    results_lock = threading.Lock()
    lane = lane_name(run_no)

    def worker(participant: dict[str, str]) -> None:
        actor = participant.get("actor", "unknown")
        channel = participant.get("channel", "dispatch")
        rec: dict[str, Any] = {"actor": actor, "channel": channel}
        try:
            barrier.wait(timeout=15)
        except threading.BrokenBarrierError:
            pass

        with mutex_lane.lane_exclusive(lane):
            conn = sqlite3.connect(os.fspath(db_path), timeout=connect_timeout)
            conn.row_factory = sqlite3.Row
            try:
                if mode == "yi":
                    res = hold_trial_mislabel_yi(
                        conn, run_no, actor=actor, channel=channel, reason=f"race:{channel}"
                    )
                else:
                    res = mark_sale_jia(conn, run_no, actor=actor, reason=f"race:{channel}")
                rec.update(ok=True, outcome=res.get("outcome"), detail=res)
                trace_outcome = str(res.get("outcome"))
            except TrialSaleBlocked as exc:
                rec.update(ok=False, code=exc.code, message=exc.message)
                trace_outcome = exc.code
            except Exception as exc:  # 线程内收敛，交断言判定
                rec.update(ok=False, code="unexpected", message=repr(exc))
                trace_outcome = f"unexpected:{exc!r}"
            finally:
                try:
                    mutex_lane.record_lane_trace(
                        conn, lane, f"{channel}:{actor}", trace_outcome
                    )
                except Exception:
                    pass
                conn.close()

        with results_lock:
            results.append(rec)

    threads = [
        threading.Thread(target=worker, args=(p,), name=f"tg-f08-race-{p.get('actor')}")
        for p in participants
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=40)
    return results
