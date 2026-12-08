"""SQLite 引导 · 瓷砖施釉窑台。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DB_PATH = DATA / "tileglaze.db"
FIXTURES = ROOT / "fixtures" / "seed.json"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL,
        display_name TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS glaze_runs (
        id INTEGER PRIMARY KEY,
        run_no TEXT UNIQUE NOT NULL,
        car_no TEXT,
        glaze_code TEXT,
        viscosity_cp REAL,
        wet_g REAL,
        reclaim_g REAL,
        status TEXT NOT NULL DEFAULT 'draft',
        trial_flag INTEGER DEFAULT 0,
        spray_booth TEXT,
        kiln_zone TEXT,
        note TEXT,
        created_at TEXT,
        updated_at TEXT,
        sale_flag INTEGER NOT NULL DEFAULT 0,
        sale_tag TEXT,
        sale_mode TEXT,
        trial_released INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS kiln_cars (
        id INTEGER PRIMARY KEY,
        car_no TEXT UNIQUE NOT NULL,
        cleaned INTEGER DEFAULT 0,
        pressure_ok INTEGER DEFAULT 1,
        last_run_id INTEGER,
        load_status TEXT DEFAULT 'idle',
        sweep_note TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS spray_booths (
        id INTEGER PRIMARY KEY,
        booth_code TEXT UNIQUE NOT NULL,
        gun_centered INTEGER DEFAULT 0,
        holder TEXT,
        formal INTEGER DEFAULT 0,
        last_token TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS delta_e_samples (
        id INTEGER PRIMARY KEY,
        sample_no TEXT UNIQUE NOT NULL,
        run_id INTEGER,
        returned INTEGER DEFAULT 0,
        de_value REAL,
        prefill_blocked INTEGER DEFAULT 1,
        stamped INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS recipe_points (
        id INTEGER PRIMARY KEY,
        car_id INTEGER NOT NULL,
        glaze_pt TEXT NOT NULL,
        sealed INTEGER DEFAULT 0,
        line_code TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS reclaim_batches (
        id INTEGER PRIMARY KEY,
        batch_no TEXT UNIQUE NOT NULL,
        run_id INTEGER,
        reclaim_g REAL,
        wet_g REAL,
        aligned INTEGER DEFAULT 0,
        pail_no TEXT,
        line_code TEXT,
        status TEXT DEFAULT 'open'
    )""",
    """CREATE TABLE IF NOT EXISTS align_pairs (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        wet_g REAL,
        reclaim_g REAL,
        aligned INTEGER DEFAULT 0,
        written_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS mutex_marks (
        id INTEGER PRIMARY KEY,
        lock_name TEXT,
        winner TEXT,
        loser TEXT,
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS shadow_bins (
        id INTEGER PRIMARY KEY,
        kind TEXT,
        payload TEXT,
        promoted INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS sale_tags (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL,
        run_no TEXT NOT NULL,
        mode TEXT NOT NULL,
        label TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'formal',
        bin_id INTEGER,
        actor TEXT,
        reason TEXT,
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS stamp_rows (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        viscosity_ok INTEGER DEFAULT 0,
        delta_ok INTEGER DEFAULT 0,
        stamped INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS run_events (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        event_type TEXT,
        detail TEXT,
        created_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_runs_status ON glaze_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_runs_car ON glaze_runs(car_no)",
    "CREATE INDEX IF NOT EXISTS idx_runs_no ON glaze_runs(run_no)",
    "CREATE INDEX IF NOT EXISTS idx_sale_tags_run ON sale_tags(run_no, status)",
]

# tileglaze-08：旧库 glaze_runs 缺少出售栏时的轻量列迁移（CREATE TABLE IF NOT
# EXISTS 不会给已存在的表补列）。
_GLAZE_RUNS_ADDED_COLUMNS = [
    ("sale_flag", "INTEGER NOT NULL DEFAULT 0"),
    ("sale_tag", "TEXT"),
    ("sale_mode", "TEXT"),
    ("trial_released", "INTEGER NOT NULL DEFAULT 0"),
]


def migrate_glaze_runs(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(glaze_runs)")}
    for name, decl in _GLAZE_RUNS_ADDED_COLUMNS:
        if name not in cols:
            conn.execute(f"ALTER TABLE glaze_runs ADD COLUMN {name} {decl}")
    conn.commit()


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def bootstrap() -> sqlite3.Connection:
    conn = connect()
    for sql in SCHEMA:
        conn.execute(sql)
    conn.commit()
    migrate_glaze_runs(conn)
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed(conn)
    return conn


def seed(conn: sqlite3.Connection) -> None:
    raw = json.loads(FIXTURES.read_text(encoding="utf-8"))
    for u in raw.get("users", []):
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password, role, display_name) VALUES (?,?,?,?)",
            (u["username"], u["password"], u["role"], u.get("display_name", u["username"])),
        )
    for row in raw.get("rows", []):
        table = row["table"]
        data = row["data"]
        cols = ",".join(data.keys())
        ph = ",".join("?" for _ in data)
        conn.execute(
            f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({ph})",
            list(data.values()),
        )
    conn.commit()


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    for (name,) in cur.fetchall():
        if name.startswith("sqlite_"):
            continue
        n = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        out[name] = n
    return out
