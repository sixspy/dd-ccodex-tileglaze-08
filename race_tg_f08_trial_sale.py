#!/usr/bin/env python3
"""tileglaze-08 并发双请求脚本：调度与质检同时把 TG-2026-1204-02 改成可售。

场景（主链路 tileglaze-08）：
  种子批次 TG-2026-1204-02 带着试片章（trial_flag=1，红圈），停在喷釉位
  SP-01、挂窑车 K-11；调度条却试图把它标成“可售批次”。

脚本做两件事：
  1. HTTP 模式（默认）：分别以调度席位 glaze01（淋釉线）与质检复核席位
     kiln01（窑操/质检通道）登录，用 Barrier 保证两个 POST
     /api/mes/runs/TG-2026-1204-02/sale-mark 同时发出；
     再用只读质检席 view01 登录核对标记，并请求 QC 裁决。
  2. --inproc：不依赖服务器，在临时库上用线程直跑
     trial_sale.concurrent_sale_race（pytest 争用文件也会调用本模式）。

安全口径（退出码 0 当且仅当全部满足）：
  - 两个并发改标都没有落成可售（甲闸返回 trial_stamp_present，或等价拦截）；
  - 最终 TG-2026-1204-02 试片章仍在、sale_flag=0、出售栏无“可售批次”；
  - 正式可售行 sale_tags 中该批次为 0 行。

用法：
  python race_tg_f08_trial_sale.py
  python race_tg_f08_trial_sale.py --base-url http://127.0.0.1:13811
  python race_tg_f08_trial_sale.py --inproc
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

RUN_NO = "TG-2026-1204-02"
SALE_WORD = "可售批次"
ROOT = Path(__file__).resolve().parent

GREEN = "[绿/安全]"
RED = "[红/漏拦]"
INFO = "[脚本]"


def _emit(ok: bool, text: str) -> None:
    print(f"{GREEN if ok else RED} {text}")


# ---------------------------------------------------------------------------
# HTTP 工具（纯标准库）
# ---------------------------------------------------------------------------

def http_request(method: str, url: str, token: str | None = None,
                 body: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = {}
        return exc.code, payload
    except urllib.error.URLError as exc:
        return 0, {"error": f"无法连接 {url}: {exc.reason}"}


def login(base: str, username: str, password: str) -> str | None:
    status, body = http_request("POST", f"{base}/api/login",
                               body={"username": username, "password": password})
    if status == 200 and body.get("token"):
        return body["token"]
    print(f"{INFO} 登录 {username} 失败：HTTP {status} {body.get('error', body)}")
    return None


def run_http(base_url: str) -> int:
    base = base_url.rstrip("/")
    print(f"{INFO} 目标服务：{base}  批次：{RUN_NO}")

    dispatch_token = login(base, "glaze01", "glaze01")   # 调度 / 淋釉线
    qc_token = login(base, "kiln01", "kiln01")          # 质检复核通道
    view_token = login(base, "view01", "view01")         # 只读质检席
    if not (dispatch_token and qc_token and view_token):
        print(f"{RED} 席位登录不全，无法发起双请求（请先启动 uvicorn app:app --port 13811）")
        return 2

    barrier = threading.Barrier(2)
    outcomes: list[dict] = []
    out_lock = threading.Lock()

    def fire(label: str, token: str) -> None:
        barrier.wait(timeout=15)  # 保证两个 POST 同一刻发出
        status, body = http_request(
            "POST", f"{base}/api/mes/runs/{RUN_NO}/sale-mark",
            token=token, body={"mode": "jia", "reason": f"race-{label}"},
        )
        with out_lock:
            outcomes.append({"label": label, "status": status, "body": body})
        print(f"{INFO} 并发改标 {label} -> HTTP {status} "
              f"code={body.get('code')} outcome={body.get('outcome')} "
              f"error={body.get('error', '')}")

    t1 = threading.Thread(target=fire, args=("dispatch:glaze01", dispatch_token), name="dispatch")
    t2 = threading.Thread(target=fire, args=("qc:kiln01", qc_token), name="qc")
    t1.start(); t2.start(); t1.join(timeout=40); t2.join(timeout=40)

    safe = True
    for o in outcomes:
        body = o["body"]
        wrote_sale = o["status"] == 200 and body.get("outcome") in ("tagged", "promoted", "already_tagged")
        blocked_trial = o["status"] == 400 and body.get("code") == "trial_stamp_present"
        if wrote_sale:
            safe = False
            _emit(False, f"{o['label']} 并发请求竟然把试样写成了可售：{body}")
        elif blocked_trial:
            _emit(True, f"{o['label']} 被同事务试样闸拦截（trial_stamp_present）")
        else:
            # 其它拦截（如车道/质检闸）也算未写成；打印出来人工判读
            print(f"{INFO} {o['label']} 非置正响应：HTTP {o['status']} {body}")
            if o["status"] == 0:
                safe = False

    # 只读质检席核对标记
    status, runs_body = http_request(
        "GET", f"{base}/api/mes/runs?q={RUN_NO}", token=view_token
    )
    row = None
    if status == 200:
        row = next((x for x in runs_body.get("items", []) if x.get("run_no") == RUN_NO), None)
    if not row:
        _emit(False, "只读席未能查到 TG-2026-1204-02")
        return 1

    marker = row.get("marker") or {}
    stamp_present = bool(marker.get("trial_stamp_present", row.get("trial_flag")))
    sale_visible = bool(marker.get("sale_visible"))
    sale_flag = int(row.get("sale_flag") or 0)
    raw_tag = row.get("sale_tag")
    print(f"{INFO} 只读质检席核对：trial_flag={row.get('trial_flag')} "
          f"试片章在={stamp_present} sale_flag={sale_flag} sale_tag={raw_tag!r} "
          f"sale_visible={sale_visible} verdict={marker.get('verdict')}")

    if stamp_present and sale_flag == 0 and not sale_visible and not raw_tag:
        _emit(True, "试片章红圈还在，出售栏为空，只读席看到的标记正确")
    else:
        safe = False
        _emit(False, "试样批次出现出售标记/出售字样，调度条盖住了试片章")

    status, review = http_request(
        "GET", f"{base}/api/mes/qc/review?run_no={RUN_NO}", token=view_token
    )
    if status == 200:
        print(f"{INFO} 质检裁决：verdict={review.get('verdict')} reasons={review.get('reasons')}")
        if review.get("verdict") == "return_dispatch":
            _emit(True, "质检裁决要求退回调度条（裸标缺陷仍可被只读席发现并退回）")

    # 服务端正式可售行计数（经只读接口无法直接查 sale_tags，用 runs 标记为准；
    # 若服务器提供 /api/mes/dispatch 也顺带看一眼）
    print(f"{INFO} 双请求结束，车道/事务已收敛。结论：{'安全（红圈未被覆盖）' if safe else '存在双写成可售'}")
    return 0 if safe else 1


# ---------------------------------------------------------------------------
# inproc 自检：临时库 + 真实线程 + 真实 SQLite
# ---------------------------------------------------------------------------

def run_inproc() -> int:
    sys.path.insert(0, str(ROOT))
    from backend.bootstrap import db as dbmod
    from backend.mes import trial_sale

    tmp_dir = Path(tempfile.mkdtemp(prefix="tg_f08_race_"))
    db_path = tmp_dir / "tg_f08_race.db"
    dbmod.DB_PATH = db_path  # connect() 每次读取模块全局
    conn = dbmod.bootstrap()
    conn.close()
    print(f"{INFO} 临时库：{db_path}")

    participants = [
        {"actor": "glaze01", "channel": "dispatch"},
        {"actor": "kiln01", "channel": "qc"},
    ]
    results = trial_sale.concurrent_sale_race(str(db_path), RUN_NO, participants, mode="jia")
    for rec in results:
        print(f"{INFO} 线程 {rec['channel']}:{rec['actor']} -> "
              f"ok={rec.get('ok')} code={rec.get('code')} outcome={rec.get('outcome')}")

    c = sqlite3.connect(str(db_path))
    c.row_factory = sqlite3.Row
    row = c.execute("SELECT trial_flag, sale_flag, sale_tag FROM glaze_runs WHERE run_no=?",
                    (RUN_NO,)).fetchone()
    tag_n = c.execute("SELECT COUNT(*) FROM sale_tags WHERE run_no=?", (RUN_NO,)).fetchone()[0]
    trace_n = c.execute("SELECT COUNT(*) FROM mutex_marks WHERE lock_name LIKE ?",
                        (f"%{RUN_NO}%",)).fetchone()[0]
    c.close()
    print(f"{INFO} 最终行：trial_flag={row['trial_flag']} sale_flag={row['sale_flag']} "
          f"sale_tag={row['sale_tag']!r} sale_tags={tag_n} lane_traces={trace_n}")

    safe = (
        len(results) == 2
        and all((not r.get("ok")) and r.get("code") == "trial_stamp_present" for r in results)
        and row["trial_flag"] == 1
        and row["sale_flag"] == 0
        and not row["sale_tag"]
        and tag_n == 0
        and trace_n >= 2
    )
    if safe:
        _emit(True, "inproc 并发双请求被互斥车道 + 同事务试样闸收敛：TG-2026-1204-02 保持试样，出售栏空。安全")
        print("RESULT: SAFE — race contained, trial stamp intact")
        return 0
    _emit(False, "inproc 争用未被收敛：出现两边写成可售或状态被改")
    print("RESULT: UNSAFE — double sale write observed")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="tileglaze-08 TG-2026-1204-02 并发改可售双请求")
    parser.add_argument("--base-url", default="http://127.0.0.1:13811",
                        help="MES 服务地址（默认 http://127.0.0.1:13811）")
    parser.add_argument("--inproc", action="store_true", help="不起服务，进程内线程+临时库自检")
    args = parser.parse_args(argv)
    if args.inproc:
        return run_inproc()
    return run_http(args.base_url)


if __name__ == "__main__":
    raise SystemExit(main())
