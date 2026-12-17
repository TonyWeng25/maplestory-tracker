# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""SQLite storage: schema, upserts and analysis views."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "maplestory.db"

SCHEMA = """
PRAGMA foreign_keys = ON;

-- One row per tracked character (identity + latest known world/class)
CREATE TABLE IF NOT EXISTS characters (
    name        TEXT PRIMARY KEY,
    region      TEXT NOT NULL,
    world_id    INTEGER,
    world_name  TEXT,
    job         TEXT,
    img_url     TEXT,
    first_seen  TEXT,
    last_seen   TEXT
);

-- One row per character per day (re-running the same day replaces the row)
CREATE TABLE IF NOT EXISTS snapshots (
    character            TEXT NOT NULL REFERENCES characters(name),
    snapshot_date        TEXT NOT NULL,          -- YYYY-MM-DD (UTC)
    fetched_at           TEXT NOT NULL,          -- ISO timestamp UTC
    level                INTEGER,
    exp                  INTEGER,                -- EXP inside the current level
    exp_pct              REAL,                   -- % of the current level
    total_exp            INTEGER,                -- lifetime EXP (computed from the EXP table)
    job                  TEXT,
    world_id             INTEGER,
    rank_overall         INTEGER,                -- region, all worlds
    rank_overall_change  INTEGER,
    rank_world           INTEGER,
    rank_world_change    INTEGER,
    rank_job             INTEGER,                -- region, same class
    rank_job_change      INTEGER,
    rank_job_world       INTEGER,                -- same class, same world (EU) / world type (NA)
    rank_job_world_change INTEGER,
    exp_week             INTEGER,                -- EXP gained this ranking week (Nexon)
    rank_week            INTEGER,
    exp_month            INTEGER,                -- EXP gained this ranking month (Nexon)
    rank_month           INTEGER,
    legion_level         INTEGER,
    raid_power           INTEGER,
    rank_legion          INTEGER,
    legion_from          TEXT,                   -- Legion is account-wide and Nexon only ranks one character
                                                 -- per account: name of the character it was read from
    achievement_score    INTEGER,
    achievement_tier     INTEGER,
    rank_achievement     INTEGER,
    fame                 INTEGER,
    rank_fame            INTEGER,
    PRIMARY KEY (character, snapshot_date)
);

-- Leaderboard neighbours: the 2 characters above and below each tracked character,
-- on each of its 4 leaderboards, captured every day
CREATE TABLE IF NOT EXISTS rank_neighbors (
    snapshot_date  TEXT NOT NULL,
    character      TEXT NOT NULL,
    board          TEXT NOT NULL,          -- overall | world | job | job_world
    rank           INTEGER NOT NULL,
    name           TEXT,
    level          INTEGER,
    exp            INTEGER,
    total_exp      INTEGER,
    job            TEXT,
    world_id       INTEGER,
    PRIMARY KEY (snapshot_date, character, board, rank)
);

-- Data no public source exposes: entered by hand (CLI, notebook or GitHub form)
CREATE TABLE IF NOT EXISTS weekly_manual (
    character    TEXT NOT NULL REFERENCES characters(name),
    week_start   TEXT NOT NULL,                  -- Thursday of the week (GMS weekly reset), YYYY-MM-DD
    culvert      INTEGER,
    note         TEXT,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (character, week_start)
);

-- Project 1 — class benchmark: the ~100 characters ranked around each tracked character
-- in its class leaderboard, captured every day
CREATE TABLE IF NOT EXISTS class_peers (
    snapshot_date  TEXT NOT NULL,
    region         TEXT NOT NULL,
    job            TEXT NOT NULL,
    name           TEXT NOT NULL,
    rank_job       INTEGER,
    level          INTEGER,
    exp            INTEGER,
    total_exp      INTEGER,
    world_id       INTEGER,
    PRIMARY KEY (snapshot_date, region, job, name)
);

-- Project 3 — GMS demographics: how many characters reach each level threshold,
-- per class (scope='job') and per world (scope='world'), captured weekly
CREATE TABLE IF NOT EXISTS demographics (
    snapshot_date  TEXT NOT NULL,
    region         TEXT NOT NULL,
    scope          TEXT NOT NULL,          -- 'job' | 'world'
    key            TEXT NOT NULL,          -- class name or world name
    total          INTEGER,                -- every ranked character, any level
    ge_260         INTEGER,
    ge_270         INTEGER,
    ge_280         INTEGER,
    ge_285         INTEGER,                -- added Dec 2026 (NULL in older snapshots)
    ge_290         INTEGER,
    ge_295         INTEGER,                -- added Dec 2026 (NULL in older snapshots)
    ge_300         INTEGER,
    PRIMARY KEY (snapshot_date, region, scope, key)
);

-- Project 4 — who leaves the leaderboards: every Lv 290+ character of each world, once a week.
-- A name present one week and absent the next has left the rankings (deleted, banned or renamed).
CREATE TABLE IF NOT EXISTS roster (
    snapshot_date  TEXT NOT NULL,          -- Thursday of the GMS week (like demographics)
    region         TEXT NOT NULL,
    world_id       INTEGER NOT NULL,
    name           TEXT NOT NULL,
    job            TEXT,
    level          INTEGER,
    total_exp      INTEGER,
    PRIMARY KEY (snapshot_date, region, name)
);
CREATE TABLE IF NOT EXISTS roster_runs (     -- one row per world fully listed for a week
    snapshot_date  TEXT NOT NULL,
    region         TEXT NOT NULL,
    world_id       INTEGER NOT NULL,
    min_level      INTEGER NOT NULL,
    expected       INTEGER,                -- Lv 290+ count of the world that week (demographics)
    stored         INTEGER,
    measured_on    TEXT,                   -- day the list was read
    PRIMARY KEY (snapshot_date, region, world_id)
);

-- Daily EXP gain of every peer seen on two consecutive captures (matched by name + class)
CREATE VIEW IF NOT EXISTS v_peer_gains AS
SELECT
    p.snapshot_date, p.region, p.job, p.name, p.level, p.rank_job,
    p.total_exp - LAG(p.total_exp) OVER w                                    AS exp_gained,
    julianday(p.snapshot_date) - julianday(LAG(p.snapshot_date) OVER w)      AS days_elapsed,
    (p.total_exp - LAG(p.total_exp) OVER w)
        / NULLIF(julianday(p.snapshot_date) - julianday(LAG(p.snapshot_date) OVER w), 0) AS exp_per_day
FROM class_peers p
WINDOW w AS (PARTITION BY p.region, p.job, p.name ORDER BY p.snapshot_date);

-- Daily view: EXP gained since the previous snapshot, normalised per day
CREATE VIEW IF NOT EXISTS v_progress AS
SELECT
    s.*,
    s.level + COALESCE(s.exp_pct, 0) / 100.0                     AS level_decimal,
    LAG(s.snapshot_date) OVER w                                  AS prev_date,
    s.total_exp - LAG(s.total_exp) OVER w                        AS exp_gained,
    julianday(s.snapshot_date) - julianday(LAG(s.snapshot_date) OVER w) AS days_elapsed,
    (s.total_exp - LAG(s.total_exp) OVER w)
        / NULLIF(julianday(s.snapshot_date) - julianday(LAG(s.snapshot_date) OVER w), 0)
                                                                 AS exp_per_day,
    s.level - LAG(s.level) OVER w                                AS levels_gained
FROM snapshots s
WINDOW w AS (PARTITION BY s.character ORDER BY s.snapshot_date);

-- Latest snapshot per character
CREATE VIEW IF NOT EXISTS v_latest AS
SELECT p.* FROM v_progress p
JOIN (SELECT character, MAX(snapshot_date) d FROM snapshots GROUP BY character) m
  ON m.character = p.character AND m.d = p.snapshot_date;

-- Level-up events (first day each level was observed)
CREATE VIEW IF NOT EXISTS v_level_ups AS
SELECT character, level, MIN(snapshot_date) AS reached_on
FROM snapshots GROUP BY character, level;
"""

SNAPSHOT_COLS = [
    "character", "snapshot_date", "fetched_at", "level", "exp", "exp_pct", "total_exp",
    "job", "world_id", "rank_overall", "rank_overall_change", "rank_world",
    "rank_world_change", "rank_job", "rank_job_change", "rank_job_world", "rank_job_world_change",
    "exp_week", "rank_week",
    "exp_month", "rank_month", "legion_level", "raid_power", "rank_legion", "legion_from",
    "achievement_score", "achievement_tier", "rank_achievement", "fame", "rank_fame",
]


def connect(path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn) -> None:
    """Bring databases created by older versions up to the current schema."""
    snap_cols = {r[1] for r in conn.execute("PRAGMA table_info(snapshots)")}
    for col in ("rank_job_world", "rank_job_world_change"):     # added Dec 2026
        if col not in snap_cols:
            conn.execute(f"ALTER TABLE snapshots ADD COLUMN {col} INTEGER")
    if "legion_from" not in snap_cols:             # shared Legion (Dec 2026)
        conn.execute("ALTER TABLE snapshots ADD COLUMN legion_from TEXT")
        conn.commit()
    demo_cols = {r[1] for r in conn.execute("PRAGMA table_info(demographics)")}
    for col in ("ge_285", "ge_295"):               # Lv 285 and 295 brackets added (Dec 2026)
        if col not in demo_cols:
            conn.execute(f"ALTER TABLE demographics ADD COLUMN {col} INTEGER")
            conn.commit()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(weekly_manual)")}
    if "flag_race" in cols:                        # Flag Race tracking removed (Dec 2026)
        conn.execute("ALTER TABLE weekly_manual DROP COLUMN flag_race")
        conn.commit()
    if cols:
        _thursday_weeks(conn)                      # weeks start on Thursday (Dec 2026)
    _data_fixes(conn)


FIXES_DIR = Path(__file__).with_name("fixes")
FIXES_APPLIED: list[str] = []   # fixes that changed data in this process (the caller then re-exports)


def _data_fixes(conn) -> None:
    """One-off corrections of stored data (tracker/fixes/*.json), each applied once.

    A demographics fix restores the given columns of a week's rows, then keeps Lv 295 between
    Lv 300 and Lv 290 (it may have been counted on another day than the restored columns)."""
    if not FIXES_DIR.is_dir():
        return
    conn.execute("CREATE TABLE IF NOT EXISTS data_fixes (name TEXT PRIMARY KEY, applied_at TEXT)")
    done = {r[0] for r in conn.execute("SELECT name FROM data_fixes")}
    for f in sorted(FIXES_DIR.glob("*.json")):
        if f.stem in done:
            continue
        fix = json.loads(f.read_text(encoding="utf-8"))
        changes = conn.total_changes
        if fix.get("table") == "demographics":
            day = fix["snapshot_date"]
            for r in fix["rows"]:
                cols = [c for c in r if c not in ("region", "scope", "key")]
                conn.execute(
                    f"UPDATE demographics SET {', '.join(f'{c}=?' for c in cols)} "
                    "WHERE snapshot_date=? AND region=? AND scope=? AND key=?",
                    (*(r[c] for c in cols), day, r["region"], r["scope"], r["key"]))
            conn.execute("UPDATE demographics SET ge_295 = MAX(MIN(ge_295, ge_290), ge_300) "
                         "WHERE snapshot_date=? AND ge_295 IS NOT NULL AND ge_290 IS NOT NULL AND ge_300 IS NOT NULL",
                         (day,))
        changed = conn.total_changes > changes      # a database without that week: nothing to publish
        conn.execute("INSERT INTO data_fixes VALUES (?, ?)",
                     (f.stem, datetime.now(timezone.utc).isoformat(timespec="seconds")))
        conn.commit()
        if changed:
            FIXES_APPLIED.append(f.stem)


def week_start(d: date) -> date:
    """Thursday starting the week of `d`: GMS weekly content (Culvert) resets on Thursday 00:00 UTC."""
    return d - timedelta(days=(d.weekday() - 3) % 7)


def _thursday_weeks(conn) -> None:
    """Weeks used to start on Monday (before Dec 2026). A score entered during its Monday week goes to
    the Thursday week of the day it was entered (it was the week in progress); one entered later for a
    past week goes to the Thursday inside that Monday week."""
    rows = conn.execute("SELECT character, week_start, updated_at FROM weekly_manual").fetchall()
    old = [r for r in rows if date.fromisoformat(r[1]).weekday() == 0]
    if not old:
        return
    for character, monday, updated in sorted(old, key=lambda r: r[2] or ""):
        m = date.fromisoformat(monday)
        entered = date.fromisoformat((updated or monday)[:10])
        new = week_start(entered) if m <= entered <= m + timedelta(days=6) else m + timedelta(days=3)
        conn.execute("UPDATE OR REPLACE weekly_manual SET week_start=? WHERE character=? AND week_start=?",
                     (new.isoformat(), character, monday))
    conn.commit()


def upsert_character(conn, name, region, world_id, world_name, job, img_url, day):
    conn.execute(
        """
        INSERT INTO characters (name, region, world_id, world_name, job, img_url, first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            region=excluded.region,
            world_id=COALESCE(excluded.world_id, world_id),
            world_name=COALESCE(excluded.world_name, world_name),
            job=COALESCE(excluded.job, job),
            img_url=COALESCE(excluded.img_url, img_url),
            last_seen=excluded.last_seen
        """,
        (name, region, world_id, world_name, job, img_url, day, day),
    )


def upsert_snapshot(conn, row: dict) -> None:
    cols = ", ".join(SNAPSHOT_COLS)
    marks = ", ".join("?" for _ in SNAPSHOT_COLS)
    conn.execute(
        f"INSERT OR REPLACE INTO snapshots ({cols}) VALUES ({marks})",
        [row.get(c) for c in SNAPSHOT_COLS],
    )


def replace_neighbours(conn, day: str, character: str, rows: list[dict]) -> None:
    """Store today's leaderboard neighbours of a character (replacing a same-day re-run)."""
    conn.execute("DELETE FROM rank_neighbors WHERE snapshot_date=? AND character=?", (day, character))
    conn.executemany(
        "INSERT OR REPLACE INTO rank_neighbors VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(day, character, r["board"], r["rank"], r["name"], r["level"], r["exp"], r["total_exp"],
          r.get("job"), r.get("world_id")) for r in rows],
    )


def upsert_weekly(conn, character, week_start, culvert=None, note=None, now=None):
    """Insert or update a week; fields left as None keep their previous value."""
    conn.execute(
        """
        INSERT INTO weekly_manual (character, week_start, culvert, note, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(character, week_start) DO UPDATE SET
            culvert   = COALESCE(excluded.culvert, culvert),
            note      = COALESCE(excluded.note, note),
            updated_at= excluded.updated_at
        """,
        (character, week_start, culvert, note,
         now or datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
