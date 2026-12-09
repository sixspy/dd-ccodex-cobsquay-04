"""SQLite 连接与迁移。"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB = "data/cobsquay.sqlite"


def db_path() -> str:
    return os.environ.get("COBSQUAY_DB", DEFAULT_DB)


def ensure_data_dir(path: str) -> None:
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)


def connect() -> sqlite3.Connection:
    path = db_path()
    ensure_data_dir(path)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # 高压轮询/并发裁定下，写事务排队等待而不是立刻 database is locked
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS frame_versions (
    id INTEGER PRIMARY KEY,
    magic_hex TEXT UNIQUE NOT NULL,
    label TEXT NOT NULL,
    registered INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS berths (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    lane TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry_feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    hoist_label TEXT NOT NULL,
    raw_hex TEXT NOT NULL,
    payload_preview TEXT NOT NULL,
    stuffed_hex TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sandbox_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER REFERENCES telemetry_feeds(id),
    frame_hex TEXT NOT NULL,
    decode_ok INTEGER NOT NULL,
    slip_error TEXT,
    cobs_error TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS formal_hoist_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES telemetry_feeds(id),
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    hoist_label TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    payload_hex TEXT NOT NULL,
    frame_version_id INTEGER REFERENCES frame_versions(id),
    committed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(berth_id, sequence_no)
);

CREATE TABLE IF NOT EXISTS refuse_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    frame_hex TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS lineperf_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    bps REAL NOT NULL,
    budget_bps REAL NOT NULL,
    stable INTEGER NOT NULL,
    kit_green INTEGER NOT NULL DEFAULT 0,
    sampled_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS hoist_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 刀4 cobsquay-04：填充回绕确认窗案件（唯一 canonical 口径的状态源）。
-- 一个样本一行；state 机：awaiting_arrival(仅内存) -> held ->
-- adjudicated_legal | rejected。window_added 只统计未回绕合法吊具段。
CREATE TABLE IF NOT EXISTS wrap_window_cases (
    case_id TEXT PRIMARY KEY,
    cut_id INTEGER NOT NULL DEFAULT 4,
    sample_id TEXT NOT NULL,
    berth_id INTEGER NOT NULL REFERENCES berths(id),
    lane TEXT NOT NULL,
    policy TEXT NOT NULL,
    reading TEXT NOT NULL,
    claim_value INTEGER,
    claim_signed INTEGER,
    buffer_len INTEGER,
    mismatch INTEGER NOT NULL DEFAULT 1,
    analysis_json TEXT NOT NULL,
    stream_hex TEXT NOT NULL,
    legal_segment_hex TEXT,
    legal_payload_hex TEXT,
    state TEXT NOT NULL DEFAULT 'held',
    window_added INTEGER NOT NULL DEFAULT 0,
    formal_entry_id INTEGER,
    refuse_id INTEGER,
    baseline_formal_count INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'wrap-probe',
    arrived_at TEXT NOT NULL DEFAULT (datetime('now')),
    adjudicated_at TEXT,
    adjudicator TEXT,
    adjudication_note TEXT
);
"""


def _ensure_refuse_draft_columns(conn: sqlite3.Connection) -> None:
    """刀4 乙路径：拒帧廊支持「回绕草稿」状态与案件关联（幂等迁移）。"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(refuse_frames)").fetchall()}
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE refuse_frames ADD COLUMN status TEXT NOT NULL DEFAULT 'closed'"
        )
    if "case_id" not in cols:
        conn.execute("ALTER TABLE refuse_frames ADD COLUMN case_id TEXT")
    if "draft_key" not in cols:
        conn.execute("ALTER TABLE refuse_frames ADD COLUMN draft_key TEXT")
    if "legal_hex" not in cols:
        conn.execute("ALTER TABLE refuse_frames ADD COLUMN legal_hex TEXT")
    # 同一回绕样本的草稿只允许一条；普通 UNIQUE 索引下多个 NULL 互不冲突，
    # 种子/历史行 draft_key 为 NULL 不受影响，UPSERT 可按 draft_key 去重。
    conn.execute("DROP INDEX IF EXISTS ux_refuse_draft_key")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_refuse_draft_key "
        "ON refuse_frames(draft_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_wrap_cases_state ON wrap_window_cases(state)"
    )


def migrate(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    if own:
        conn = connect()
    assert conn is not None
    conn.executescript(SCHEMA)
    _ensure_refuse_draft_columns(conn)
    if own:
        conn.commit()
        conn.close()