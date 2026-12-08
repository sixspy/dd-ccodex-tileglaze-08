"""tg_f08（tileglaze-08 · 试样砖被调度标成可售批次）共享夹具。

每个用例拿到一个独立的临时 SQLite：
- 由 ``fixtures/seed.json`` 播种，因此 TG-2026-1204-02（trial_flag=1，
  停在 SP-01、挂 K-11）与正式批次 TG-2026-1204-01 都在；
- ``backend.bootstrap.db.DB_PATH`` 被 monkeypatch 到临时库，
  服务层与（新开连接的）HTTP 写路径落在同一个临时文件上。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from backend.bootstrap import db as dbmod

    db_path = tmp_path / "tg_f08_trial.db"
    monkeypatch.setattr(dbmod, "DB_PATH", db_path)
    conn = dbmod.bootstrap()
    try:
        yield SimpleNamespace(conn=conn, path=db_path, dbmod=dbmod)
    finally:
        conn.close()


@pytest.fixture()
def tg_client(env):
    """把 app 的全局连接指向临时库的 TestClient（写端点另开连接，同文件）。"""
    import app as appmod

    old_conn = appmod._conn
    appmod._conn = env.conn
    with TestClient(appmod.app) as client:
        yield client
    appmod._conn = old_conn
