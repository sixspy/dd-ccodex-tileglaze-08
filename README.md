# 瓷砖施釉窑台（tileglaze）

- **所属领域**：应用开发  
- **子方向**：全栈开发  
- **栈**：FastAPI + Vue 3（CDN）+ SQLite + 单服务 Docker Compose  
- **端口**：13811

## 架构要点

- **主界面**：MES 数据表（筛选条 + 可排序表 + 行展开明细），绿窑深色主题；**非**看板/向导侧栏/时间轴/KPI 弹窗主导航。
- **后端包**：`backend/mes/`（`glaze_line` / `kiln_cars` / `spray_booth` / `qc_delta` / `reclaim`）+ `backend/bootstrap/`（`db` / `operators`）。
- **MES 风格 API**：`/api/mes/runs?status=&q=&car=`、`/api/mes/runs/{id}`、`/api/mes/cars`、`/api/mes/reclaim`。

## 一键起

```bash
docker compose up -d --build
```

本机开发：

```bash
pip install -r requirements.txt
uvicorn app:app --reload --port 13811
pytest -q
```

默认席位：**glaze01 / glaze01**

## 空桩

见 `CUTS.md` 与 `backend/mes/cut_hooks/`（15 处切口预留）。

## 前端页签

1. **淋釉批次** — MES 主数据表（筛选 / 排序 / 行展开联检闸）
2. **窑车** — 清扫与窑压态
3. **回收釉** — 桶号查询与对齐态
4. **喷釉位** — 喷枪对中与占用

## 前端页签

1. **淋釉批次** — MES 主数据表（筛选 / 排序 / 行展开联检闸）
2. **窑车** — 清扫与窑压态
3. **回收釉** — 桶号查询与对齐态
4. **喷釉位** — 喷枪对中与占用

开发时可另访 `/api/mes/schedule`、`/api/mes/dispatch` 等只读辅助接口。

## tg_f08 · 试样砖被调度标成可售批次（切口 08 / tileglaze-08）

种子批次 **TG-2026-1204-02** 带试片章（`trial_flag=1`，红圈），停在喷釉位
**SP-01**、挂窑车 **K-11**；调度条不得把它标成可售。两种正确性口径分开实现、
测试分开锁定，互不混用：

- **甲写法（事务核验）**：`backend/mes/trial_sale.py::mark_sale_jia` 把
  “可售改标 + 试样核验”放进同一个 `BEGIN IMMEDIATE` 事务；仍是试样（或质检章
  未回齐）即整笔回滚并抛 `TrialSaleBlocked(code=trial_stamp_present|qc_stamp_missing)`，
  正式可售行 `sale_tags` 不增。
- **乙写法（影子扣留 + 原子升正）**：`hold_trial_mislabel_yi` 只把误标记录夹入
  `shadow_bins(kind='trial_sale_hold')`，批次保持试样、不出假绿；质检章回齐后
  `release_trial_yi` 正规解除试样；`promote_shadow_yi` 在同一事务内完成
  匣子 `promoted=1` + 出售栏置正 + `sale_tags` 正式行。
- **争用**：`mutex_lane.lane_exclusive` 按 `run_no` 串行 + SQLite
  `BEGIN IMMEDIATE` 双保险；调度与质检并发双写不会两边都成可售。
- **三层假绿各有闸**：淋釉线服务（`trial_sale` 写路径）、淋釉批次
  （`batch_marker` / 列表 `marker` / 前端试片章·出售栏列）、色差质检服务
  （`qc_delta.qc_stamp_ready` / `review_dispatch_strip` /
  `return_dispatch_strip`）。窑车 `kiln_cars.load_run_guarded` 拦住 K-11
  靠近窑口把试样装车；回收釉 `reclaim.register_product_reclaim` 拦住试样釉
  当成品回收；SP-01 喷枪对中保持不动。只读质检席 `view01/view01` 可核对、
  可 `POST /api/mes/qc/dispatch-return` 退回调度条，但写出售标记返回 403。

红灯复现（先见红才改）：

```bash
python -m pytest tests/tg_f08_trial_jia.py tests/tg_f08_sale_yi.py tests/tg_f08_flag_race.py
# 实现前：3 个文件收集期 ImportError（backend.mes.trial_sale 不存在）= 红
```

绿灯与并发脚本：

```bash
python -m pytest -q                                   # 41 passed（原 16 + f08 25）
python race_tg_f08_trial_sale.py --inproc             # 进程内线程争用自检，退出 0
uvicorn app:app --port 13811                          # 起服务后：
python race_tg_f08_trial_sale.py --base-url http://127.0.0.1:13811
```

新增/接通 API：`POST /api/mes/runs/{run_no}/sale-mark`（body `mode=jia|yi`）、
`POST /api/mes/runs/{run_no}/trial-release`、`POST /api/mes/shadow/{bin_id}/promote`、
`GET /api/mes/qc/review?run_no=`、`POST /api/mes/qc/dispatch-return`、
`POST /api/mes/cars/{car_no}/load`、`POST /api/mes/reclaim/register`；
`/api/mes/runs`、`/api/mes/runs/{id}`、`/api/mes/cars`、`/api/mes/reclaim`
响应附带 `marker` / 当前批次试样标记 / `run_trial`。旧库启动时自动
`ALTER TABLE glaze_runs` 补 `sale_flag/sale_tag/sale_mode/trial_released`
并建 `sale_tags` 表。
