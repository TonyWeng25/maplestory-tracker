# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Run with: python -m pytest -q"""

import json

import pytest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tracker import collector, db, levels

FIXTURE = Path(__file__).parent / "fixtures" / "saffronyx_2026-12-04.json"
ROOT = Path(__file__).parent.parent
PUBLISHED = [*sorted((ROOT / "docs" / "data").glob("*")), *sorted((ROOT / "data").rglob("*.*"))]


@pytest.fixture(autouse=True)
def real_files_stay_untouched(tmp_path, monkeypatch):
    """Tests write their exports in a temporary folder; one that changes a real data file fails."""
    from tracker import export
    monkeypatch.setattr(export, "DASHBOARD_JSON", tmp_path / "out" / "dashboard.json")
    monkeypatch.setattr(export, "INSIGHTS_JSON", tmp_path / "out" / "insights.json")
    monkeypatch.setattr(export, "EXPORT_DIR", tmp_path / "out" / "export")
    before = {p: p.read_bytes() for p in PUBLISHED}
    yield
    changed = [p.name for p, b in before.items() if not p.exists() or p.read_bytes() != b]
    assert not changed, f"real files changed by a test: {changed}"


def test_exp_table_complete():
    assert sorted(levels.exp_to_next()) == list(range(1, 300))
    assert levels.cumulative_at_level()[300] < 2**53  # stays exact in JavaScript


def test_total_exp_roundtrip():
    for lvl, exp in [(1, 0), (200, 1_000_000), (294, 239_672_638_617_841), (299, 5)]:
        assert levels.level_from_total(levels.total_exp(lvl, exp)) == (lvl, exp)


def test_exp_pct():
    assert levels.exp_pct(294, 239_672_638_617_841) == 55.622
    assert levels.exp_pct(300, 0) is None


def test_build_snapshot_from_real_api_payload():
    raw = json.loads(FIXTURE.read_text())["responses"]["Saffronyx"]
    s = collector.build_snapshot("Saffronyx", raw, datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert (s["level"], s["job"], s["world_id"]) == (294, "Night Lord", 46)
    assert (s["rank_overall"], s["rank_world"], s["rank_job"]) == (390, 266, 38)
    assert s["exp_week"] == 34_922_340_178_679
    assert (s["legion_level"], s["raid_power"]) == (10_055, 989_684_332)
    assert (s["achievement_score"], s["fame"]) == (26_150, 222)


def test_missing_secondary_board_is_tolerated():
    raw = json.loads(FIXTURE.read_text())["responses"]["Saffronyx"]
    raw["legion"] = None
    s = collector.build_snapshot("Saffronyx", raw, datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert s["legion_level"] is None and s["level"] == 294


def test_progress_view_computes_daily_gain(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.upsert_character(conn, "A", "eu", 46, "Solis", "Hero", None, "2026-01-01")
    for d, total in [("2026-01-01", 1_000), ("2026-01-03", 5_000)]:
        db.upsert_snapshot(conn, {"character": "A", "snapshot_date": d, "fetched_at": d,
                                  "level": 200, "exp": 0, "total_exp": total})
    rows = conn.execute("SELECT exp_gained, exp_per_day FROM v_progress ORDER BY snapshot_date").fetchall()
    assert rows[1]["exp_gained"] == 4_000 and rows[1]["exp_per_day"] == 2_000


def test_collect_end_to_end_with_mocked_api(tmp_path, monkeypatch):
    """Full collect() path: HTTP layer mocked with the real payloads, DB checked."""
    from tracker import nexon
    raw = json.loads(FIXTURE.read_text())["responses"]["Saffronyx"]
    board_of = {"world": "world", "job": "job", "legion": "legion", "achievement": "achievement", "fame": "fame"}

    class Resp:
        status_code = 200
        def __init__(self, row): self._row = row
        def json(self): return {"totalCount": 1, "ranks": [self._row]}

    def fake_get(self, url, params=None, timeout=None):
        board = url.rsplit("/", 1)[-1]
        key = {"legendary": "overall", "weekly": "weekly", "monthly": "monthly"}[params["id"]] \
            if board == "overall" else board_of[board]
        return Resp(raw[key])

    monkeypatch.setattr(nexon.requests.Session, "get", fake_get)
    monkeypatch.setattr(nexon.time, "sleep", lambda s: None)   # no pacing in tests
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"characters": [{"name": "saffronyx", "region": "eu"}]}))
    snaps = collector.collect(tmp_path / "t.db", cfg)
    assert len(snaps) == 1 and snaps[0]["character"] == "Saffronyx"
    conn = db.connect(tmp_path / "t.db")
    row = conn.execute("SELECT * FROM v_latest").fetchone()
    assert (row["level"], row["rank_job"], row["legion_level"], row["fame"]) == (294, 38, 10_055, 222)


def test_demographics_count_matches_brute_force():
    """Interpolation + bisection search returns the exact count with few requests."""
    import random
    from tracker import insights

    random.seed(3)
    totals = sorted((levels.cumulative_at_level()[200] + int(random.paretovariate(0.35) * 1e11)
                     for _ in range(23_456)), reverse=True)
    totals = [min(t, levels.cumulative_at_level()[300]) for t in totals]
    rows = []
    for i, t in enumerate(totals, 1):
        lvl, exp = levels.level_from_total(t)
        rows.append({"rank": i, "level": lvl, "exp": exp, "characterName": f"c{i}"})

    class FakeClient:
        calls = 0
        def slice(self, board, start, **kw):
            FakeClient.calls += 1
            return len(rows), rows[start - 1:start - 1 + 10]

    board = insights._Board(FakeClient(), "job")
    got = insights.threshold_counts(board)
    for t in insights.THRESHOLDS:
        assert got[f"ge_{t}"] == sum(r["level"] >= t for r in rows), t
    assert got["total"] == len(rows)
    assert FakeClient.calls < 40          # pure bisection would need ~60 for 5 thresholds
    cold = FakeClient.calls

    # Warm start from last week's counts (a few % lower): same exact answer, far fewer requests
    FakeClient.calls = 0
    last_week = {k: int(v * 0.97) for k, v in got.items()}
    again = insights.threshold_counts(insights._Board(FakeClient(), "job"), last_week)
    assert again == got
    assert FakeClient.calls < cold * 0.75, (FakeClient.calls, cold)


def test_demographics_search_exact_on_awkward_boards():
    """Empty, tiny and saturated boards, with good, bad and absurd guesses."""
    import random
    from tracker import insights

    rnd = random.Random(7)
    cum = levels.cumulative_at_level()
    for total in (0, 1, 9, 10, 11, 57, 3000):
        for _ in range(15):
            lv = sorted(((rnd.choice([150, 259, 260, 270, 285, 290, 299, 300]), rnd.randint(0, 10**9))
                         for _ in range(total)), key=lambda x: -levels.total_exp(*x))
            rows = [{"rank": i + 1, "level": a, "exp": e} for i, (a, e) in enumerate(lv)]
            truth = {f"ge_{t}": sum(levels.total_exp(r["level"], r["exp"]) >= cum[t] for r in rows)
                     for t in insights.THRESHOLDS}

            class C:
                def slice(self, board, start, **kw):
                    return len(rows), rows[start - 1:start + 9]

            for guess in (None, truth, {k: rnd.randint(0, total + 40) for k in truth}):
                got = insights.threshold_counts(insights._Board(C(), "job"), guess)
                assert {k: got[k] for k in truth} == truth, (total, guess)


def test_demographics_time_budget_then_resume(tmp_path):
    """A pass that runs out of time stops between boards; the next pass only does what is left."""
    import time
    from tracker import insights

    rows = [{"rank": i, "level": 300 - i // 50, "exp": 0} for i in range(1, 2001)]

    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, board, start, **kw):
            C.calls += 1
            return len(rows), rows[start - 1:start + 9]

    conn = db.connect(tmp_path / "t.db")
    jobs = ["Hero", "Paladin", "Bishop"]
    r = insights.collect_demographics(C(), conn, day="2026-12-10", jobs=jobs, deadline=time.monotonic() - 1)
    assert r == {"stored": 0, "failed": 0, "left": 5, "done": 0}       # 3 classes + 2 EU worlds
    r = insights.collect_demographics(C(), conn, day="2026-12-10", jobs=jobs[:2])
    assert r["stored"] == 4 and r["left"] == 0
    r = insights.collect_demographics(C(), conn, day="2026-12-10", jobs=jobs)
    assert r == {"stored": 1, "failed": 0, "left": 0, "done": 4}       # resumed: only Bishop was missing
    # Next week starts from these counts
    prev = insights._previous_counts(conn, "eu", "2026-12-17")
    assert prev[("job", "Bishop")]["ge_290"] == 549


def test_client_slows_down_when_refused(monkeypatch):
    from tracker import nexon

    answers = iter([403, 403, 200] + [200] * 60)

    class Resp:
        def __init__(self, code): self.status_code, self.text = code, ""
        def json(self): return {"totalCount": 0, "ranks": []}

    monkeypatch.setattr(nexon.requests.Session, "get", lambda *a, **k: Resp(next(answers)))
    monkeypatch.setattr(nexon.time, "sleep", lambda s: None)
    c = nexon.NexonClient(delay=1.0, backoff=0)
    c.slice("job", 1, id="Hero")
    assert (c.calls, c.refused, c.delay) == (3, 2, 2.25)    # 1 s -> 1.5 s -> 2.25 s between calls
    for _ in range(25):
        c.slice("job", 1, id="Hero")
    assert c.delay == 1.5                                   # 25 clean calls: back towards 1 s
    for _ in range(25):
        c.slice("job", 1, id="Hero")
    assert c.delay == 1.0


def test_old_database_drops_flag_race_and_keeps_culvert(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE characters (name TEXT PRIMARY KEY, region TEXT NOT NULL, world_id INTEGER, world_name TEXT,
                                 job TEXT, img_url TEXT, first_seen TEXT, last_seen TEXT);
        CREATE TABLE weekly_manual (character TEXT NOT NULL, week_start TEXT NOT NULL, culvert INTEGER,
                                    flag_race INTEGER, note TEXT, updated_at TEXT NOT NULL,
                                    PRIMARY KEY (character, week_start));
        INSERT INTO characters (name, region) VALUES ('A', 'eu');
        INSERT INTO weekly_manual VALUES ('A', '2026-11-30', 156023, 1000, NULL, '2026-12-05');
    """)
    old.commit(); old.close()
    conn = db.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(weekly_manual)")}
    assert "flag_race" not in cols
    assert tuple(conn.execute("SELECT week_start, culvert FROM weekly_manual").fetchone()) == ("2026-12-03", 156023)
    db.upsert_weekly(conn, "A", "2026-12-03", None, "note")      # None keeps the stored score
    assert tuple(conn.execute("SELECT culvert, note FROM weekly_manual").fetchone()) == (156023, "note")


def test_real_database_builds_a_full_dashboard(tmp_path):
    """The repository's own database (copied) exports a complete dashboard and insights file."""
    import shutil
    from tracker import export
    path = tmp_path / "copy.db"
    shutil.copy(db.DEFAULT_DB, path)
    d = export.build_dashboard(db_path=path)
    assert d["characters"] and "demo" not in d
    for c in d["characters"]:
        assert c["history"] and {"pace", "eta", "benchmark", "rivals", "weekly"} <= set(c)
        assert c["img_url"] is None or c["img_url"].startswith("https://")
    assert export.build_insights(db_path=path)["regions"]


def test_late_scheduled_run_is_filed_under_previous_day():
    from tracker.collector import snapshot_day
    assert str(snapshot_day(datetime(2026, 12, 7, 23, 55, tzinfo=timezone.utc))) == "2026-12-07"
    assert str(snapshot_day(datetime(2026, 12, 8, 0, 50, tzinfo=timezone.utc))) == "2026-12-07"
    assert str(snapshot_day(datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc))) == "2026-12-08"


def test_class_rank_in_world_is_collected():
    raw = json.loads(FIXTURE.read_text())["responses"]["Saffronyx"]
    s = collector.build_snapshot("Saffronyx", raw, datetime(2026, 12, 4, 18, tzinfo=timezone.utc))
    assert (s["rank_job"], s["rank_job_world"]) == (38, 24)


def test_neighbours_keep_two_above_and_below():
    from tracker.collector import fetch_neighbours

    class FakeClient:
        def __init__(self): self.calls = []
        def slice(self, board, start, **kw):
            self.calls.append((board, start, kw))
            return 9999, [{"rank": r, "characterName": f"c{r}", "level": 290, "exp": 1_000 * r,
                           "jobName": "Night Lord", "worldID": 46} for r in range(start, start + 10)]

    c = FakeClient()
    snap = {"rank_overall": 390, "rank_world": 266, "rank_job": 2, "rank_job_world": 24,
            "world_id": 46, "job": "Night Lord"}
    rows = fetch_neighbours(c, snap)
    by = {}
    for r in rows:
        by.setdefault(r["board"], []).append(r["rank"])
    assert by == {"overall": [388, 389, 390, 391, 392], "world": [264, 265, 266, 267, 268],
                  "job": [1, 2, 3, 4], "job_world": [22, 23, 24, 25, 26]}
    assert ("job", 22, {"id": "Night Lord", "reboot_index": 1}) in c.calls      # Solis = Heroic


def test_demographics_stop_when_blocked(tmp_path):
    import pytest
    from tracker import insights
    from tracker.nexon import NexonError

    class Refusing:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, *a, **k):
            Refusing.calls += 1
            raise NexonError("HTTP 403")

    conn = db.connect(tmp_path / "t.db")
    with pytest.raises(insights.Blocked):
        insights.collect_demographics(Refusing(), conn, day="2026-12-10")
    assert Refusing.calls == insights.MAX_CONSECUTIVE_FAILURES      # gave up after 3 boards, not 56


def test_old_snapshots_table_gets_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE snapshots (character TEXT NOT NULL, snapshot_date TEXT NOT NULL, "
                "fetched_at TEXT NOT NULL, level INTEGER, PRIMARY KEY (character, snapshot_date))")
    old.commit(); old.close()
    cols = {r[1] for r in db.connect(path).execute("PRAGMA table_info(snapshots)")}
    assert {"rank_job_world", "rank_job_world_change"} <= cols


def test_demographics_search_with_tied_ranks():
    """Real boards give tied characters the same rank (positions 5008 and 5009 both "rank 5008").
    Counting by rank instead of position looped forever on long ties (weekly job stuck 2 h)."""
    import random
    from tracker import insights

    cum = levels.cumulative_at_level()
    rnd = random.Random(3)
    for _ in range(30):
        # long runs of identical characters (same level, 0 EXP), around and away from the cut-offs
        vals = []
        for lv in (300, 295, 290, 285, 280, 275, 270, 265, 260, 255, 230, 200, 150):
            vals += [(lv, 0)] * rnd.choice([0, 3, 40, 400, 2500])
            vals += [(lv, rnd.randint(1, 10**9)) for _ in range(rnd.randint(0, 300))]
        vals.sort(key=lambda x: -levels.total_exp(*x))
        rows, prev = [], None
        for pos, (lv, e) in enumerate(vals, 1):
            t = levels.total_exp(lv, e)
            rank = rows[-1]["rank"] if prev == t else pos         # competition ranking, like Nexon
            rows.append({"rank": rank, "level": lv, "exp": e})
            prev = t
        truth = {f"ge_{t}": sum(levels.total_exp(r["level"], r["exp"]) >= cum[t] for r in rows)
                 for t in insights.THRESHOLDS}

        class C:
            calls = 0
            def slice(self, board, start, **kw):
                C.calls += 1
                assert C.calls < 400
                return len(rows), rows[start - 1:start + 9]

        for guess in (None, truth, {k: max(0, v - 37) for k, v in truth.items()}):
            got = insights.threshold_counts(insights._Board(C(), "job"), guess)
            assert {k: got[k] for k in truth} == truth


def test_lv285_added_to_existing_database(tmp_path, monkeypatch):
    """A database from before Lv 285 gets the column; that week's boards are redone (warm-started from
    their own counts) and the dashboard keeps older weeks' Lv 285 empty instead of 0."""
    import sqlite3
    from tracker import export, insights, nexon

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)          # demographics table as created before Dec 2026
    old.execute("""CREATE TABLE demographics (snapshot_date TEXT NOT NULL, region TEXT NOT NULL, scope TEXT NOT NULL,
        key TEXT NOT NULL, total INTEGER, ge_260 INTEGER, ge_270 INTEGER, ge_280 INTEGER, ge_290 INTEGER,
        ge_300 INTEGER, PRIMARY KEY (snapshot_date, region, scope, key))""")
    rows = [{"rank": i, "level": 300 - i // 50, "exp": 0} for i in range(1, 2001)]
    true = {t: sum(r["level"] >= t for r in rows) for t in (260, 270, 280, 285, 290, 300)}
    old.execute("INSERT INTO demographics VALUES ('2026-12-03','eu','job','Hero',2000,?,?,?,?,?)",
                (true[260], true[270], true[280], true[290], true[300]))
    old.commit(); old.close()

    conn = db.connect(path)              # migrates
    assert "ge_285" in {r[1] for r in conn.execute("PRAGMA table_info(demographics)")}

    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, board, start, **kw):
            C.calls += 1
            return len(rows), rows[start - 1:start + 9]

    r = insights.collect_demographics(C(), conn, day="2026-12-03", jobs=["Hero"])
    assert r["done"] == 0 and r["stored"] == 3                  # Hero redone (no Lv 285) + 2 EU worlds
    got = conn.execute("SELECT ge_260, ge_280, ge_285, ge_290, ge_300 FROM demographics "
                       "WHERE key='Hero'").fetchone()
    got = tuple(got)
    assert got == (true[260], true[280], true[285], true[290], true[300])
    again = insights.collect_demographics(C(), conn, day="2026-12-03", jobs=["Hero"])
    assert again["done"] == 3 and again["stored"] == 0

    # An older week without Lv 285 stays "unknown" in the trend, not 0
    conn.execute("INSERT INTO demographics (snapshot_date, region, scope, key, total, ge_260, ge_270, ge_280, "
                 "ge_290, ge_300) VALUES ('2026-11-26','eu','job','Hero',1990,1,1,1,1,0)")
    conn.commit(); conn.close()
    monkeypatch.setattr(nexon, "FINAL_JOBS", ["Hero"])       # a "complete" week = every class counted
    hist = {h["d"]: h for h in export.build_insights(path)["regions"]["eu"]["history"]}
    assert hist["2026-11-26"]["ge_285"] is None and hist["2026-12-03"]["ge_285"] == true[285]


# ---------------------------------------------------------------- shared Legion
def _legion_db(tmp_path, names, legion_of):
    conn = db.connect(tmp_path / "t.db")
    for n in names:
        db.upsert_character(conn, n, "eu", 46, "Solis", "Hero", None, "2026-12-01")
        for d in ("2026-12-01", "2026-12-02"):
            db.upsert_snapshot(conn, {"character": n, "snapshot_date": d, "fetched_at": d,
                                      "level": 280, "total_exp": 1, **legion_of.get(n, {})})
    return conn


def test_legion_is_shared_with_the_other_characters_of_the_account(tmp_path):
    main = {"legion_level": 10_056, "raid_power": 1_003_036_242, "rank_legion": 589}
    conn = _legion_db(tmp_path, ["Main", "Alt1", "Alt2"], {"Main": main})
    cfg = [{"name": n, "region": "eu"} for n in ("main", "Alt1", "alt2")]   # config case does not matter
    assert collector.share_legion(conn, cfg) == 4                      # 2 alts x 2 days, history included
    row = conn.execute("SELECT legion_level, raid_power, rank_legion, legion_from FROM snapshots "
                       "WHERE character='Alt2' AND snapshot_date='2026-12-02'").fetchone()
    assert tuple(row) == (10_056, 1_003_036_242, 589, "Main")
    assert conn.execute("SELECT legion_from FROM snapshots WHERE character='Main'").fetchone()[0] is None
    assert collector.share_legion(conn, cfg) == 0                      # idempotent


def test_legion_not_shared_across_accounts(tmp_path):
    a = {"legion_level": 9_000, "raid_power": 1, "rank_legion": 900}
    b = {"legion_level": 7_000, "raid_power": 2, "rank_legion": 2_000}
    # Two ranked characters on one world = two accounts: ambiguous without "account", left alone
    conn = _legion_db(tmp_path, ["A", "B", "Alt"], {"A": a, "B": b})
    cfg = [{"name": n} for n in ("A", "B", "Alt")]
    assert collector.share_legion(conn, cfg) == 0
    # With "account" in the config, each alt follows its own account
    cfg = [{"name": "A", "account": "one"}, {"name": "B", "account": "two"}, {"name": "Alt", "account": "two"}]
    assert collector.share_legion(conn, cfg) == 2
    assert conn.execute("SELECT DISTINCT legion_level FROM snapshots WHERE character='Alt'").fetchone()[0] == 7_000


def test_legion_column_added_to_existing_database(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE snapshots (character TEXT NOT NULL, snapshot_date TEXT NOT NULL, "
                "fetched_at TEXT NOT NULL, level INTEGER, PRIMARY KEY (character, snapshot_date))")
    old.commit(); old.close()
    assert "legion_from" in {r[1] for r in db.connect(path).execute("PRAGMA table_info(snapshots)")}


def test_eta_far_away_has_no_date():
    """A very slow pace used to overflow the date computation (thousands of years)."""
    import pandas as pd
    from tracker import export
    hist = pd.DataFrame([{"snapshot_date": "2026-12-01", "level": 200, "exp": 0, "total_exp": 1_000, "exp_week": None},
                         {"snapshot_date": "2026-12-02", "level": 200, "exp": 0, "total_exp": 3_000, "exp_week": None}])
    pace, eta = export.pace_and_eta(hist)
    assert eta["next_level"]["date"] is None and eta["next_level"]["days"] > 365 * 30


# ---------------------------------------------------------------- weeks start on Thursday
def test_week_starts_on_thursday():
    from datetime import date
    assert [str(db.week_start(date(2026, 12, d))) for d in (2, 3, 6, 9, 10)] == \
        ["2026-11-26", "2026-12-03", "2026-12-03", "2026-12-03", "2026-12-10"]


def test_monday_weeks_moved_to_thursday_weeks(tmp_path):
    """Scores stored under Monday weeks move to the Thursday week they were entered in."""
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE weekly_manual (character TEXT NOT NULL, week_start TEXT NOT NULL, culvert INTEGER, "
                "note TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (character, week_start))")
    old.executemany("INSERT INTO weekly_manual VALUES (?, ?, ?, NULL, ?)", [
        ("Saffronyx", "2026-11-30", 156_023, "2026-12-05T14:30:58+00:00"),   # entered Sat 5 Dec -> week of Thu 3 Dec
        ("Saffronyx", "2026-11-23", 150_000, "2026-11-24T10:00:00+00:00"),   # entered Tue 24 Nov -> week of Thu 19 Nov
        ("RubyOnyx", "2026-11-16", 40_000, "2026-12-01T10:00:00+00:00"),     # entered later -> Thu inside that week
    ])
    old.commit(); old.close()
    conn = db.connect(path)
    got = {(r[0], r[1]): r[2] for r in conn.execute("SELECT character, week_start, culvert FROM weekly_manual")}
    assert got == {("Saffronyx", "2026-12-03"): 156_023, ("Saffronyx", "2026-11-19"): 150_000,
                   ("RubyOnyx", "2026-11-19"): 40_000}
    conn.close()
    assert db.connect(path).execute("SELECT COUNT(*) FROM weekly_manual").fetchone()[0] == 3   # idempotent


def test_weekly_entry_is_filed_under_thursday(tmp_path):
    from tracker.__main__ import cmd_weekly
    conn = db.connect(tmp_path / "t.db")
    db.upsert_character(conn, "Saffronyx", "eu", 46, "Solis", "Night Lord", None, "2026-12-01")
    conn.commit(); conn.close()

    class A:
        db, character, culvert, note, week = tmp_path / "t.db", "saffronyx", 160_000, None, "2026-12-08"
    assert cmd_weekly(A()) == 0
    assert db.connect(tmp_path / "t.db").execute("SELECT week_start FROM weekly_manual").fetchone()[0] == "2026-12-03"


# ---------------------------------------------------------------- several runs a day, one snapshot a day
def _fake_nexon(monkeypatch, exp_of):
    """Mocked API serving the real Saffronyx payloads, with the in-level EXP taken from exp_of()."""
    from tracker import nexon
    raw = json.loads(FIXTURE.read_text())["responses"]["Saffronyx"]
    board_of = {"world": "world", "job": "job", "legion": "legion", "achievement": "achievement", "fame": "fame"}
    calls = {"n": 0}

    class Resp:
        status_code = 200
        def __init__(self, row): self._row = row
        def json(self): return {"totalCount": 1, "ranks": [self._row]}

    def fake_get(self, url, params=None, timeout=None):
        calls["n"] += 1
        board = url.rsplit("/", 1)[-1]
        key = {"legendary": "overall", "weekly": "weekly", "monthly": "monthly"}[params["id"]] \
            if board == "overall" else board_of[board]
        return Resp({**raw[key], "exp": exp_of()} if key == "overall" else raw[key])

    monkeypatch.setattr(nexon.requests.Session, "get", fake_get)
    monkeypatch.setattr(nexon.time, "sleep", lambda s: None)   # no pacing in tests
    return calls


def _run_at(monkeypatch, when, tmp_path):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None): return when
    monkeypatch.setattr(collector, "datetime", FixedDatetime)
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"characters": [{"name": "Saffronyx", "region": "eu"}]}))
    return collector.collect(tmp_path / "t.db", cfg)


def test_repeated_runs_store_one_snapshot_per_day_and_only_new_data(tmp_path, monkeypatch):
    exp = {"v": 100_000_000_000_000}
    _fake_nexon(monkeypatch, lambda: exp["v"])
    utc = timezone.utc
    rows = lambda: [tuple(r) for r in db.connect(tmp_path / "t.db").execute(
        "SELECT snapshot_date, exp, substr(fetched_at, 12, 5) FROM snapshots ORDER BY 1")]

    assert _run_at(monkeypatch, datetime(2026, 12, 8, 14, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert rows() == [("2026-12-08", 100_000_000_000_000, "14:37")]

    # Same data a few hours later (Nexon not refreshed): nothing written
    assert not _run_at(monkeypatch, datetime(2026, 12, 8, 17, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert rows() == [("2026-12-08", 100_000_000_000_000, "14:37")]

    # Nexon refreshed in the evening: the day's row is replaced (still one row for the day)
    exp["v"] += 5_000_000_000_000
    assert _run_at(monkeypatch, datetime(2026, 12, 8, 23, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert rows() == [("2026-12-08", 105_000_000_000_000, "23:37")]

    # Next day, before Nexon's refresh: no copy of yesterday's figures under the new day
    assert not _run_at(monkeypatch, datetime(2026, 12, 9, 1, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert not _run_at(monkeypatch, datetime(2026, 12, 9, 14, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert [r[0] for r in rows()] == ["2026-12-08"]
    exp["v"] += 4_000_000_000_000
    assert _run_at(monkeypatch, datetime(2026, 12, 9, 17, 37, tzinfo=utc), tmp_path)[0]["stored"]
    assert [r[:2] for r in rows()] == [("2026-12-08", 105_000_000_000_000), ("2026-12-09", 109_000_000_000_000)]


def test_update_skips_exports_when_nothing_is_new(tmp_path, monkeypatch):
    from tracker import __main__ as cli
    exported = []
    monkeypatch.setattr(collector, "collect", lambda *a, **k: [{"stored": False}])
    monkeypatch.setattr(cli, "cmd_export", lambda a: exported.append(1) or 0)
    monkeypatch.setattr(cli, "cmd_peers", lambda a: exported.append(2) or 0)

    class A:
        db = tmp_path / "t.db"
    assert cli.cmd_update(A()) == 0 and exported == []
    monkeypatch.setattr(collector, "collect", lambda *a, **k: [{"stored": True}])
    assert cli.cmd_update(A()) == 0 and exported == [2, 1]


# ---------------------------------------------------------------- Culvert entry from the dashboard (issue form)
ISSUE_BODY = """### Character

saffronyx

### Culvert score

160,500

### Week (any day of it)

_No response_
"""


def test_issue_form_is_parsed():
    from tracker.__main__ import parse_issue_form, parse_score
    f = parse_issue_form(ISSUE_BODY)
    assert f == {"character": "saffronyx", "culvert score": "160,500", "week (any day of it)": ""}
    assert [parse_score(x) for x in ("160000", "160 000", "160k", "1.15M")] == [160_000, 160_000, 160_000, 1_150_000]
    for bad in ("", "abc", "160.5", "-1", "99M"):
        with pytest.raises(ValueError):
            parse_score(bad)


def test_issue_entry_records_the_score(tmp_path, monkeypatch):
    from tracker.__main__ import cmd_issue_entry
    conn = db.connect(tmp_path / "t.db")
    db.upsert_character(conn, "Saffronyx", "eu", 46, "Solis", "Night Lord", None, "2026-12-01")
    conn.commit(); conn.close()
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    class A:
        db = tmp_path / "t.db"
    monkeypatch.setenv("ISSUE_BODY", ISSUE_BODY.replace("_No response_", "2026-12-12"))
    assert cmd_issue_entry(A()) == 0
    row = db.connect(tmp_path / "t.db").execute("SELECT character, week_start, culvert FROM weekly_manual").fetchone()
    assert tuple(row) == ("Saffronyx", "2026-12-10", 160_500)
    assert "Recorded" in out.read_text() and "2026-12-10" in out.read_text()

    monkeypatch.setenv("ISSUE_BODY", ISSUE_BODY.replace("160,500", "lots"))
    assert cmd_issue_entry(A()) == 1 and "Not recorded" in out.read_text().splitlines()[-1]
    monkeypatch.setenv("ISSUE_BODY", ISSUE_BODY.replace("saffronyx", "Nobody"))
    assert cmd_issue_entry(A()) == 1 and "not a tracked character" in out.read_text().splitlines()[-1]


def test_lv295_and_week_on_week_changes(tmp_path, monkeypatch):
    """Lv 295 is counted like the other brackets; the export carries last week's counts for the changes."""
    from tracker import export, insights, nexon
    rows = [{"rank": i, "level": 300 - i // 10, "exp": 0} for i in range(1, 501)]   # 10 characters per level

    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, board, start, **kw):
            return len(rows), rows[start - 1:start + 9]

    conn = db.connect(tmp_path / "t.db")
    assert "ge_295" in {r[1] for r in conn.execute("PRAGMA table_info(demographics)")}
    insights.collect_demographics(C(), conn, day="2026-12-03", jobs=["Hero"])
    rows = [{"rank": i, "level": 300 - i // 12, "exp": 0} for i in range(1, 501)]       # one week later: 12 per level
    insights.collect_demographics(C(), conn, day="2026-12-10", jobs=["Hero"])
    got = conn.execute("SELECT ge_290, ge_295, ge_300 FROM demographics WHERE key='Hero' ORDER BY snapshot_date").fetchall()
    assert [tuple(r) for r in got] == [(109, 59, 9), (131, 71, 11)]
    conn.close()
    monkeypatch.setattr(nexon, "FINAL_JOBS", ["Hero"])
    R = export.build_insights(tmp_path / "t.db")["regions"]["eu"]
    hero = R["jobs"][0]
    assert R["date"] == "2026-12-10" and R["prev_date"] == "2026-12-03"
    assert (hero["ge_295"], hero["prev"]["ge_295"]) == (71, 59)
    assert [h["ge_295"] for h in R["history"]] == [59, 71]


def test_weekly_insights_keep_one_snapshot_per_week(tmp_path, monkeypatch):
    """Runs on any day of a GMS week (Thursday -> Wednesday), re-runs and catch-up passes all land on the
    same snapshot: one row per class / world per week, never a duplicate; the next Thursday starts a new one."""
    from datetime import date
    from tracker import export, insights, nexon
    rows = [{"rank": i, "level": 300 - i // 10, "exp": 0} for i in range(1, 501)]

    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, board, start, **kw):
            return len(rows), rows[start - 1:start + 9]

    conn = db.connect(tmp_path / "t.db")
    jobs = ["Hero", "Paladin"]
    # Thursday 10 Dec (main pass), Thursday again (catch-up), Saturday, Wednesday (manual runs): same week
    for d in ("2026-12-10", "2026-12-10", "2026-12-12", "2026-12-16"):
        insights.collect_demographics(C(), conn, day=d, jobs=jobs)
    # Wiping one value (as when a bracket is added) makes the next pass redo it in place
    conn.execute("UPDATE demographics SET ge_295 = NULL WHERE key = 'Hero'"); conn.commit()
    insights.collect_demographics(C(), conn, day="2026-12-14", jobs=jobs)
    insights.collect_demographics(C(), conn, day="2026-12-17", jobs=jobs)          # next Thursday: new week
    weeks = [tuple(r) for r in conn.execute(
        "SELECT snapshot_date, COUNT(*), COUNT(DISTINCT scope || key) FROM demographics GROUP BY 1 ORDER BY 1")]
    assert weeks == [("2026-12-10", 4, 4), ("2026-12-17", 4, 4)]                    # 2 classes + 2 EU worlds
    assert all(date.fromisoformat(w[0]).weekday() == 3 for w in weeks)               # always a Thursday
    assert conn.execute("SELECT COUNT(*) FROM demographics WHERE ge_295 IS NULL").fetchone()[0] == 0
    conn.close()
    monkeypatch.setattr(nexon, "FINAL_JOBS", jobs)
    hist = export.build_insights(tmp_path / "t.db")["regions"]["eu"]["history"]
    assert [h["d"] for h in hist] == ["2026-12-10", "2026-12-17"]                    # one point per week


def test_backfilled_level_keeps_the_week_counts(tmp_path):
    """Adding a level bracket mid-week fills only that level: the counts already measured for the week
    stay as they were (recounting them days later mixed two dates and showed false drops)."""
    from tracker import insights
    board = {"rows": [{"rank": i, "level": 300 - i // 10, "exp": 0} for i in range(1, 501)]}

    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, b, start, **kw):
            return len(board["rows"]), board["rows"][start - 1:start + 9]

    conn = db.connect(tmp_path / "t.db")
    insights.collect_demographics(C(), conn, day="2026-12-10", jobs=["Hero"])
    before = dict(conn.execute("SELECT * FROM demographics WHERE key='Hero'").fetchone())
    conn.execute("UPDATE demographics SET ge_295 = NULL"); conn.commit()     # as when Lv 295 was added
    del board["rows"][:15]                                                    # 15 characters left the board
    insights.collect_demographics(C(), conn, day="2026-12-15", jobs=["Hero"])
    after = dict(conn.execute("SELECT * FROM demographics WHERE key='Hero'").fetchone())
    assert after["snapshot_date"] == "2026-12-10"
    for k in ("total", "ge_260", "ge_270", "ge_280", "ge_285", "ge_290", "ge_300"):
        assert after[k] == before[k], k                                       # untouched
    assert after["ge_300"] <= after["ge_295"] <= after["ge_290"]              # new value filled, in order


def test_keep_order_clamps_a_level_counted_another_day(tmp_path):
    from tracker import insights
    conn = db.connect(tmp_path / "t.db")
    conn.execute("INSERT INTO demographics (snapshot_date, region, scope, key, total, ge_260, ge_270, ge_280, "
                 "ge_285, ge_290, ge_295, ge_300) VALUES ('2026-12-10','eu','job','Hero',900,500,300,120,60,30,33,5)")
    insights._keep_order(conn, "2026-12-10", "eu", "job", "Hero")
    assert conn.execute("SELECT ge_295 FROM demographics").fetchone()[0] == 30



def test_pace_range_frames_the_projection():
    """Slowest / fastest 7-day pace over the last 30 days; a missed day is shared out, not a zero."""
    import pandas as pd
    from tracker import export
    days = pd.date_range("2026-11-01", periods=40, freq="D").strftime("%Y-%m-%d")
    gains = [10 if i < 20 else 30 for i in range(40)]           # slow first, then 3x faster
    total = pd.Series(gains).cumsum() + 1_000
    hist = pd.DataFrame({"snapshot_date": days, "total_exp": total})
    hist = hist.drop(index=[35]).reset_index(drop=True)         # one missed snapshot
    slow, fast = export.pace_range(hist)
    assert (slow, fast) == (10, 30)
    slow15, _ = export.pace_range(hist, days=15)                # only windows ending in the last 15 days
    assert 10 < slow15 < 30
    assert export.pace_range(hist.iloc[:1]) == (None, None)
    # Two snapshots only: one window, slow == fast
    s2, f2 = export.pace_range(hist.iloc[:2])
    assert s2 == f2 == 10


def test_rivals_above_and_below_with_catch_up_dates():
    import pandas as pd
    from tracker import export
    days = ["2026-12-01", "2026-12-08"]
    hist = pd.DataFrame({"snapshot_date": days, "total_exp": [1_000, 1_700]})        # 100 EXP/day
    rows = []
    for name, t0, t1 in (("Slow", 1_800, 1_850), ("Fast", 2_000, 2_700), ("Far", 9_000, 9_000),
                         ("Chaser", 1_500, 1_640), ("Idle", 1_200, 1_200), ("me", 1_000, 1_700)):
        for d, t in zip(days, (t0, t1)):
            rows.append({"snapshot_date": d, "region": "eu", "job": "Hero", "name": name, "rank_job": 0,
                         "level": 280, "exp": 0, "total_exp": t, "world_id": 46})
    peers = pd.DataFrame(rows)
    r = export.rivals({"name": "Me", "job": "Hero", "region": "eu"}, hist, peers)
    assert [x["name"] for x in r["above"]] == ["Slow", "Fast", "Far"]                 # closest first
    assert [x["name"] for x in r["below"]] == ["Chaser", "Idle"]
    slow = r["above"][0]
    assert slow["gap"] == 150 and slow["closing"] == 100 - 50 / 7 and slow["date"]      # you catch it
    assert r["above"][1]["closing"] == 0 and r["above"][1]["date"] is None             # same pace
    chaser = r["below"][0]
    assert chaser["gap"] == -60 and chaser["closing"] == 20 - 100 < 0                  # falls behind
    assert [t["gap"] for t in slow["trail"]] == [800, 150]
    # Kept to the character's world, ranked in that world's class ranking (counted from your own rank)
    peers.loc[peers.name.isin(["Slow", "Chaser"]), "world_id"] = 30
    hist["rank_job_world"] = [12, 10]
    r = export.rivals({"name": "Me", "job": "Hero", "region": "eu", "world_id": 46}, hist, peers)
    assert r["world"] == "Solis" and r["your_rank"] == 10
    assert [(x["name"], x["rank"]) for x in r["above"]] == [("Fast", 9), ("Far", 8)]
    assert [(x["name"], x["rank"]) for x in r["below"]] == [("Idle", 11)]


def test_insights_class_trend_is_aligned_on_complete_weeks(tmp_path, monkeypatch):
    from tracker import export, nexon
    monkeypatch.setattr(nexon, "FINAL_JOBS", ["Hero", "Paladin"])
    conn = db.connect(tmp_path / "t.db")
    rows = [("2026-12-03", "Hero", 10), ("2026-12-03", "Paladin", 5), ("2026-12-10", "Hero", 12),
            ("2026-12-10", "Paladin", 4), ("2026-12-17", "Hero", 13)]                  # 17 Dec: partial week
    for d, k, n in rows:
        conn.execute("INSERT INTO demographics (snapshot_date, region, scope, key, total, ge_260) VALUES (?,?,?,?,?,?)",
                     (d, "eu", "job", k, 100, n))
    conn.commit(); conn.close()
    t = export.build_insights(tmp_path / "t.db")["regions"]["eu"]["trend"]
    assert t["weeks"] == ["2026-12-03", "2026-12-10"]
    assert t["jobs"]["Hero"]["ge_260"] == [10, 12] and t["jobs"]["Paladin"]["ge_260"] == [5, 4]
    assert t["jobs"]["Hero"]["ge_300"] == [None, None]


def _roster_client(boards):
    class C:
        region, calls = "eu", 0
        def stats(self): return "test"
        def slice(self, board, start, **kw):
            rows = boards[kw["id"]]
            return len(rows), rows[start - 1:start + 9]
    return C()


def _world_rows(chars):
    """chars: [(name, job, level)] -> leaderboard rows sorted by lifetime EXP."""
    rows = [{"characterName": n, "jobName": j, "level": lv, "exp": e, "rank": 0} for n, j, lv, e in chars]
    from tracker import levels
    rows.sort(key=lambda r: -levels.total_exp(r["level"], r["exp"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def test_roster_lists_lv290_once_a_week_and_churn_counts_departures(tmp_path, monkeypatch):
    from tracker import export, insights, nexon
    monkeypatch.setattr(nexon, "FINAL_JOBS", ["Hero"])
    conn = db.connect(tmp_path / "t.db")

    def week(day, luna, solis):
        for key, chars in (("Luna", luna), ("Solis", solis)):
            conn.execute("INSERT OR REPLACE INTO demographics (snapshot_date, region, scope, key, total, ge_290) "
                         "VALUES (?, 'eu', 'world', ?, 999, ?)", (day, key, sum(c[2] >= 290 for c in chars)))
        conn.execute("INSERT OR REPLACE INTO demographics (snapshot_date, region, scope, key, total, ge_260) "
                     "VALUES (?, 'eu', 'job', 'Hero', 999, 1)", (day,))
        conn.commit()
        client = _roster_client({30: _world_rows(luna), 46: _world_rows(solis)})
        return insights.collect_roster(client, conn, day=day)

    low = [(f"Low{i}", "Hero", 285, 0) for i in range(30)]                 # below 290: never listed
    w1_luna = [("A", "Hero", 295, 0), ("B", "Bishop", 291, 0), ("C", "Hero", 290, 10)] + low
    w1_solis = [(f"S{i}", "Ren", 292, i) for i in range(23)] + low
    r = week("2026-12-17", w1_luna, w1_solis)
    assert r == {"stored": 2, "done": 0, "left": 0}
    assert conn.execute("SELECT COUNT(*) FROM roster WHERE snapshot_date='2026-12-17'").fetchone()[0] == 26
    assert week("2026-12-19", w1_luna, w1_solis)["stored"] == 0           # same week: not listed again
    # Next week: B left, C renamed to C2 (same class, world, a bit more EXP), D reached 290
    w2_luna = [("A", "Hero", 296, 0), ("C2", "Hero", 290, 20), ("D", "Hero", 290, 5)] + low
    w2_solis = [(f"S{i}", "Ren", 292, i) for i in range(22)] + low      # S22 left
    week("2026-12-24", w2_luna, w2_solis)
    conn.close()
    ch = export.build_insights(tmp_path / "t.db")["regions"]["eu"]["churn"]
    wk = ch["weeks"][-1]
    assert (wk["from"], wk["to"], wk["base"], wk["left"], wk["joined"], wk["renamed"]) == ("2026-12-17", "2026-12-24", 26, 2, 1, 1)
    assert wk["worlds"]["Luna"] == {"base": 3, "left": 1, "joined": 1}
    assert wk["worlds"]["Solis"] == {"base": 23, "left": 1, "joined": 0}
    assert {j["key"]: j["left"] for j in ch["jobs"]} == {"Ren": 1, "Bishop": 1, "Hero": 0}


def test_untrusted_inputs_are_kept_to_one_short_line(tmp_path, monkeypatch, capsys):
    from tracker import __main__ as cli
    assert cli.one_line("a\nb\r\nmessage=pwned\tc") == "a b message=pwned c"
    assert len(cli.one_line("x" * 500)) == 200
    assert cli.NAME_RE.match("Saffronyx") and cli.NAME_RE.match("Hayakí") and cli.NAME_RE.match("19991229")
    for bad in ("", "a", "Bad Name", "x;rm -rf", "<script>", "a" * 14, "name\n"):
        assert not cli.NAME_RE.match(bad), bad

    class A:
        name, region, label = "bad name; echo", "eu", "Mule"
    assert cli.cmd_add_character(A()) == 1          # refused before any request

    # Issue form: a multi-line field cannot add lines to $GITHUB_OUTPUT
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("ISSUE_BODY", "### Character\n\nNobody\nmessage=injected\n\n### Culvert score\n\n100k\n")
    class B:
        db = str(tmp_path / "t.db")
    assert cli.cmd_issue_entry(B()) == 1
    lines = out.read_text().splitlines()
    assert len(lines) == 1 and lines[0].startswith("message=❌")


def test_only_nexon_avatar_urls_are_published():
    from tracker.export import _safe_img
    assert _safe_img("https://msavatar1.nexon.net/Character/ABC.png")
    for bad in ("javascript:alert(1)", "http://msavatar1.nexon.net/x.png", "https://evil.com/nexon.net/x.png",
                "https://nexon.net.evil.com/x.png", None, float("nan")):
        assert _safe_img(bad) is None, bad


def test_board_without_answer_is_not_a_change(tmp_path, monkeypatch):
    """A secondary board refused by Nexon must not store a day, nor erase what an earlier run stored."""
    from datetime import datetime, timezone
    from tracker import collector
    cfg = tmp_path / "c.json"
    cfg.write_text('{"characters": [{"name": "Hero1", "region": "eu"}]}')
    state = {"exp": 100, "down": False}

    class C:
        def __init__(self, region="eu"): self.region = region
        def _row(self, **k):
            return {"characterName": "Hero1", "level": 285, "exp": state["exp"], "jobName": "Hero", "worldID": 46,
                    "rank": 50, "gap": 1, "legionLevel": 9000, "raidPower": 1, "starSum": 1, "tierID": 1, **k}
        def overall(self, name, period="legendary"): return self._row()
        def job(self, name, job, reboot_index=0):
            if state["down"]:
                raise collector.NexonError("HTTP 403")
            return self._row(rank=7)
        def world(self, *a): return self._row()
        legion = achievement = fame = world
        def slice(self, *a, **k): return 0, []

    monkeypatch.setattr(collector, "NexonClient", C)

    def run(day, hour):
        class Now(datetime):
            @classmethod
            def now(cls, tz=None): return datetime(2026, 12, day, hour, 37, tzinfo=timezone.utc)
        monkeypatch.setattr(collector, "datetime", Now)
        return collector.collect(tmp_path / "t.db", cfg)[0]["stored"]

    rows = lambda: [tuple(r) for r in db.connect(tmp_path / "t.db").execute(
        "SELECT snapshot_date, exp, rank_job, rank_overall FROM snapshots ORDER BY 1")]
    assert run(8, 14)
    state["down"] = True
    assert not run(8, 17) and not run(9, 14)                  # class board refused, nothing else changed
    assert rows() == [("2026-12-08", 100, 7, 50)]
    state["exp"] = 200
    assert run(8, 20)                                         # a real change: stored, the known rank is kept
    assert rows() == [("2026-12-08", 200, 7, 50)]
    assert run(9, 17) is False
    state["exp"] = 300
    assert run(9, 20) and rows()[1] == ("2026-12-09", 300, None, 50)      # new day: unknown stays unknown


def test_roster_refuses_a_list_that_cannot_be_trusted(tmp_path):
    from tracker import insights
    conn = db.connect(tmp_path / "t.db")
    for w in ("Luna", "Solis"):
        conn.execute("INSERT INTO demographics (snapshot_date, region, scope, key, total, ge_290) "
                     "VALUES ('2026-12-17', 'eu', 'world', ?, 999, 20)", (w,))
    conn.commit()
    # 60 characters at Lv 290 although 20 were counted earlier in the day: all listed, not cut near 20
    board = _world_rows([(f"P{i}", "Hero", 290, 1000 - i) for i in range(60)] + [("Low", "Hero", 280, 0)])
    calls = {"n": 0}

    class C:
        region, calls = "eu", 0
        mode = "ok"
        def slice(self, b, start, **kw):
            calls["n"] += 1
            if self.mode == "cut" and start >= 21:
                return 61, []
            if self.mode == "refresh" and kw["id"] == 46:
                return 61, [{**r, "exp": r["exp"] + calls["n"]} for r in board[start - 1:start + 9]]
            return 61, board[start - 1:start + 9]

    c = C()
    c.mode = "cut"
    assert insights.collect_roster(c, conn, day="2026-12-17") == {"stored": 0, "done": 0, "left": 2}
    c.mode = "refresh"                                        # Solis keeps moving, Luna is fine
    assert insights.collect_roster(c, conn, day="2026-12-17") == {"stored": 1, "done": 0, "left": 1}
    c.mode = "ok"
    assert insights.collect_roster(c, conn, day="2026-12-17") == {"stored": 1, "done": 1, "left": 0}
    assert [tuple(r) for r in conn.execute("SELECT expected, stored FROM roster_runs")] == [(20, 60), (20, 60)]


def test_entry_refuses_future_weeks_and_non_finite_scores():
    from tracker.__main__ import entry_week, parse_score
    for bad in ("inf", "nan", "1e400", "-inf"):
        with pytest.raises(ValueError):
            parse_score(bad)
    assert entry_week("2026-12-19").isoformat() == "2026-12-17"
    assert entry_week(None) <= date.today()
    for bad in ("2099-01-01", "19/12/2026"):
        with pytest.raises(ValueError):
            entry_week(bad)


def test_culvert_ignore_list(tmp_path):
    from tracker import export
    from tracker.collector import load_culvert_ignore
    f = tmp_path / "ignore.txt"
    assert load_culvert_ignore(f) == set()                                 # no file: nobody is left out
    f.write_text("\ufeff# comment\n\n  HERO1  \nSomeoneElse # alt\n#Hero2\n", encoding="utf-8")
    assert load_culvert_ignore(f) == {"hero1", "someoneelse"}
    conn = db.connect(tmp_path / "t.db")
    for i, n in enumerate(("Hero1", "Hero2")):
        db.upsert_character(conn, n, "eu", 46, "Solis", "Hero", None, "2026-12-17")
        db.upsert_weekly(conn, n, "2026-12-17", 100 + i, None, "2026-12-18T00:00:00+00:00")
    conn.commit()
    weekly = export.load_frames(tmp_path / "t.db", f)["weekly"]
    assert list(weekly.character) == ["Hero2"]
    assert conn.execute("SELECT COUNT(*) FROM weekly_manual").fetchone()[0] == 2      # nothing is deleted


# ---------------------------------------------------------------- Discord alerts
HOOK = "https://discord.com/api/webhooks/123456/abc-DEF_token"


def _alert_db(path):
    """Hero1 (Lv 290) over 2 weeks: overtakes Slow, is overtaken by Fast, levels up on the last day."""
    from tracker import levels
    conn = db.connect(path)
    base = levels.cumulative_at_level()
    db.upsert_character(conn, "Hero1", "eu", 46, "Solis", "Hero", None, "2026-12-09")
    cols = "(snapshot_date, region, job, name, world_id, level, exp, total_exp, rank_job)"
    for i in range(15):
        d = (date(2026, 12, 9) + timedelta(days=i)).isoformat()
        lvl = 291 if i == 14 else 290
        db.upsert_snapshot(conn, {"character": "Hero1", "snapshot_date": d, "fetched_at": d + "T17:00:00+00:00", "level": lvl,
                                  "exp": 1000 * i, "total_exp": base[lvl] + 1000 * i, "job": "Hero", "world_id": 46,
                                  "rank_job": 30 - i, "rank_job_world": 20 - i})
        if i >= 13:
            me = base[lvl] + 1000 * i
            for n, w, gap in (("Slow", 46, 5 if i == 13 else -5), ("Fast", 46, -5 if i == 13 else 5),
                              ("Elsewhere", 30, 5 if i == 13 else -5), ("Same", 46, 9)):
                conn.execute(f"INSERT INTO class_peers {cols} VALUES (?,?,?,?,?,?,?,?,?)",
                             (d, "eu", "Hero", n, w, lvl, 0, me + gap, 1))
    db.upsert_weekly(conn, "Hero1", "2026-12-10", 100, None, "x")
    db.upsert_weekly(conn, "Hero1", "2026-12-17", 150, None, "x")
    conn.commit()
    return path


class _Hook:
    """Keeps the messages: one (embeds, files) per send."""
    def __init__(self, ok=True): self.ok, self.got = ok, []
    def send(self, embeds, files=()):
        if self.ok:
            self.got.append((embeds, files))
        return self.ok


def _paper(p, st, *when, **k):
    from tracker import notify
    h = k.pop("hook", None) or _Hook()
    return notify.run("recap", p, state_path=st, now=datetime(*when, tzinfo=timezone.utc), hook=h, fetch=lambda c: {}, **k), h.got


def test_daily_paper_tells_level_ups_and_rivals(tmp_path):
    p, st = _alert_db(tmp_path / "t.db"), tmp_path / "s.json"
    assert _paper(p, st, 2026, 12, 24, 5, 0) == (0, [])                          # 06:00 in Paris: too early
    code, _ = _paper(p, st, 2026, 12, 24, 9, 0, hook=_Hook(ok=False))
    assert code == 1 and not st.exists()                                         # not sent: tried again next time
    code, got = _paper(p, st, 2026, 12, 24, 9, 0)                                # Thursday 10:00: daily + weekly
    assert code == 0 and len(got) == 2
    embeds, files = got[0]
    assert files[0][0] == "front.png" and files[0][1][:4] == b"\x89PNG"
    assert files[0][2].startswith("The Maple Daily, Wednesday 23 December 2026. Hero1 reaches level 291!")
    news, card = embeds[0]["description"], embeds[1]
    assert "**Hero1** reached **level 291**" in news and "overtook **Slow**" in news and "overtaken by **Fast**" in news
    assert "Elsewhere" not in str(embeds)                                        # another world
    assert "LEVEL UP!** Lv 290 → **Lv 291**" in card["description"]
    assert "**#6** Hero in Solis 📈 +1" in card["description"] and "#16" not in str(embeds)   # Solis rank, not GMS EU's
    assert card["thumbnail"]["url"] == "attachment://c0.png" and files[1][0] == "c0.png" and "who" not in card
    embeds, files = got[1]
    assert files[0][2].startswith("The Maple Weekly, 17 – 23 December 2026.")
    assert "Culvert **150** (+50%)" in embeds[0]["description"] and "Lv 290 → **Lv 291**" in embeds[0]["description"]
    assert _paper(p, st, 2026, 12, 24, 10, 50) == (0, [])                        # the backup run sends nothing
    _, got = _paper(p, st, 2026, 12, 25, 9, 0)
    assert len(got) == 1 and "No edition for Thursday 24 December" in got[0][0][0]["title"] and got[0][1] == []
    assert len(_paper(p, tmp_path / "s2.json", 2027, 7, 1, 8, 0)[1]) == 1        # summer time: 10:00 is 08:00 UTC
    assert _paper(p, tmp_path / "s3.json", 2027, 7, 1, 6, 0)[1] == []


def test_paper_tells_a_day_off_from_a_day_without_nexon(tmp_path):
    from tracker import export, journal
    p = _alert_db(tmp_path / "t.db")
    conn = db.connect(p)
    hero = conn.execute("SELECT total_exp FROM snapshots WHERE snapshot_date = '2026-12-14'").fetchone()[0]
    conn.execute("UPDATE snapshots SET total_exp = ? WHERE snapshot_date = '2026-12-15'", (hero,))
    conn.execute("DELETE FROM class_peers")
    days = ["2026-12-14", "2026-12-15", "2026-12-16"]

    def peers(moved):
        conn.execute("DELETE FROM class_peers")
        for k, d in enumerate(days):
            for n in range(25):
                conn.execute("INSERT INTO class_peers (snapshot_date, region, job, name, world_id, level, exp, total_exp, rank_job)"
                             " VALUES (?, 'eu', 'Hero', ?, 46, 280, 0, ?, 1)", (d, f"P{n}", 1000 + (k == 2) + (moved and k == 1 and n == 0)))
        conn.commit()
        f = export.load_frames(p)["peers"]
        return export.build_dashboard(p), f
    off, none = (journal.daily(*peers(m), "2026-12-15") for m in (True, False))
    assert off["page"]["kicker"] == "Day off" and "💤 no EXP" in str(off["embeds"])
    assert none["page"]["headline"] == "No news from Nexon" and none["embeds"] == []
    assert none["page"]["days"][-1] == {"label": "Tue", "values": None, "total": "—"}
    after = journal.daily(*peers(False), "2026-12-16")                           # what was missing is counted, and said
    assert after["page"]["numbers"][0] == ("2.00 K", "EXP in 2 days") and "covers 2 days" in after["embeds"][0]["description"]


def test_pictures_accept_anything_and_never_stop_the_paper(tmp_path, monkeypatch):
    import io
    from PIL import Image
    from tracker import export, frontpage, journal, notify
    p = _alert_db(tmp_path / "t.db")
    dash, peers = export.build_dashboard(p), export.load_frames(p)["peers"]
    ed = journal.daily(dash, peers, "2026-12-23")
    ed["page"].update(headline="W" * 90 + " " + "very long words " * 30, text="x" * 400, people=[("ÀéîöÑ" * 9, "#112233")] * 8)
    buf = io.BytesIO()
    Image.new("RGBA", (90, 120), (255, 0, 0, 255)).save(buf, "PNG")
    good = "https://msavatar1.nexon.net/Character/ABC"

    class R:
        def __init__(self, content, code=200): self.content, self.status_code = content, code

    class S:
        def __init__(self, r): self.r, self.urls = r, []
        def get(self, url, **k):
            self.urls.append(url)
            assert k["allow_redirects"] is False
            return self.r
    sprite = frontpage.fetch_sprite(good, S(R(buf.getvalue())))
    assert sprite.size == (90, 120)
    assert frontpage.render(ed["page"], sprite).size == (frontpage.W, frontpage.H)
    s = S(R(buf.getvalue()))
    for bad in (None, "", "http://msavatar1.nexon.net/a", "https://nexon.net.evil.example/a", "https://evil.example/.nexon.net/a",
                "https://a@evil.example/x.nexon.net/a", good + "\n"):
        assert frontpage.fetch_sprite(bad, s) is None
    assert s.urls == []                                                          # only Nexon is ever asked
    assert frontpage.fetch_sprite(good, S(R(b"<html>"))) is None and frontpage.fetch_sprite(good, S(R(b"", 404))) is None
    # Drawing fails: the same news go out as text
    monkeypatch.setattr(frontpage, "render", lambda *a: 1 / 0)
    ed = journal.daily(dash, peers, "2026-12-23")
    embeds, files = notify.print_edition(ed, dash["characters"], {})
    assert files == [] and "The Maple Daily" in embeds[0]["title"] and "reaches level 291" in embeds[0]["description"]
    assert "thumbnail" not in str(embeds) and "who" not in embeds[2]


def test_message_with_pictures_is_well_formed(monkeypatch):
    import requests
    from tracker import notify
    monkeypatch.setenv("GITHUB_REPOSITORY", "Some/repo")
    seen = []

    class S:
        def post(self, url, timeout, allow_redirects, **kw):
            seen.append(requests.Request("POST", url, **kw).prepare())
            r = requests.Response()
            r.status_code = 200
            return r
    assert notify.Webhook(HOOK, S()).send([{"title": "é"}], [("front.png", b"PNGDATA", "alt text")])
    body = seen[0].body
    assert seen[0].headers["Content-Type"].startswith("multipart/form-data") and b"PNGDATA" in body
    assert b'name="files[0]"; filename="front.png"' in body and b'name="payload_json"' in body
    sent = json.loads(body.split(b'name="payload_json"')[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0])
    assert sent["attachments"] == [{"id": 0, "filename": "front.png", "description": "alt text"}]
    assert sent["avatar_url"] == "https://some.github.io/repo/assets/apple-touch-icon.png"
    assert sent["allowed_mentions"] == {"parse": []}


def test_discord_webhook_is_never_leaked(caplog):
    import requests
    from tracker import journal, notify
    for bad in ("http://discord.com/api/webhooks/1/a", "https://evil.example/api/webhooks/1/a", HOOK + "\n",
                "https://discord.com.evil.example/api/webhooks/1/a", HOOK + "/../../x"):
        with pytest.raises(ValueError) as exc:
            notify.Webhook(bad)
        assert "abc-DEF" not in str(exc.value)

    class R:
        def __init__(self, code, js=None): self.status_code, self.js = code, js
        def json(self): return self.js

    class S:
        def __init__(self, *seq): self.seq, self.sent = list(seq), []
        def post(self, url, **kw):
            self.sent.append(kw)
            x = self.seq.pop(0)
            if isinstance(x, Exception):
                raise x
            return x

    waits = []
    s = S(requests.ConnectionError(f"cannot reach {HOOK}"), R(429, {"retry_after": 1.5}), R(200))
    with caplog.at_level("INFO"):
        assert notify.Webhook(HOOK, s, waits.append).send([{"title": "x"}])
        assert not notify.Webhook(HOOK, S(R(404)), waits.append).send([{"title": "x"}])
    assert waits == [2, 1.5] and "abc-DEF" not in caplog.text and "ConnectionError" in caplog.text
    assert s.sent[0]["json"]["allowed_mentions"] == {"parse": []} and s.sent[0]["allow_redirects"] is False
    assert journal.md("a*b_c@everyone [x](y)") == r"a\*b\_c\@everyone \[x\]\(y\)"


def test_health_report(tmp_path):
    from tracker import health
    p = _alert_db(tmp_path / "t.db")
    now = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
    by = lambda h: {c["title"]: c for c in h["checks"]}
    conn = db.connect(p)
    conn.execute("UPDATE snapshots SET legion_level = 9000 WHERE snapshot_date >= '2026-12-11'")
    conn.execute("UPDATE snapshots SET rank_overall = 1, rank_world = 1")
    conn.commit()
    h = health.build(p, ["Hero1"], now=now)
    c = by(h)
    assert c["No missing day"]["status"] == "ok" and "15 of 15" in c["No missing day"]["text"]
    assert c["Complete snapshots"]["status"] == "ok"             # Legion: not collected before 11 December
    assert c["Weekly demographics"]["status"] == "bad"           # Wednesday, nothing for the week
    assert c["Culvert scores"]["status"] == "ok"                 # the week in progress is not late
    conn.execute("DELETE FROM snapshots WHERE snapshot_date = '2026-12-15'")
    conn.execute("UPDATE snapshots SET rank_job = NULL WHERE snapshot_date = '2026-12-12'")
    conn.execute("DELETE FROM weekly_manual WHERE week_start = '2026-12-17'")
    conn.execute("UPDATE snapshots SET total_exp = 5 WHERE snapshot_date = '2026-12-13'")
    conn.commit()
    h = health.build(p, ["Hero1"], now=now + timedelta(days=1))
    c = by(h)
    assert "1 missing" in c["No missing day"]["text"] and c["No missing day"]["status"] == "warn"
    assert {x["d"]: x["s"] for x in h["coverage"][0]["days"] if x["s"] != "ok"} == {"2026-12-15": "missing", "2026-12-12": "partial"}
    assert c["Consistent values"]["status"] == "bad" and "1 EXP drop" in c["Consistent values"]["text"]
    assert c["Culvert scores"]["status"] == "info" and c["Culvert scores"]["text"] == "not entered: Hero1 (17 Dec)"
    assert c["Weekly demographics"]["status"] == "wait"          # Thursday: still being counted
    assert by(health.build(p, ["Hero1"], no_culvert={"hero1"}, now=now + timedelta(days=1)))["Culvert scores"]["status"] == "ok"
    assert health.build(tmp_path / "empty.db") is None


# ---------------------------------------------------------------- analysis projects
def _captures(rows, start="2026-11-01"):
    """{name: [daily EXP gains]} -> class captures (one more day than gains)."""
    import pandas as pd
    out, d0 = [], date.fromisoformat(start)
    for name, gains in rows.items():
        total = 1_000_000
        for i, g in enumerate([0, *gains]):
            total += g or 0
            if g is not None:
                out.append({"region": "eu", "job": "Hero", "name": name, "snapshot_date": (d0 + timedelta(days=i)).isoformat(),
                            "total_exp": total, "level": 280, "world_id": 46})
    return pd.DataFrame(out)


def test_forecast_replay_is_exact_and_never_peeks():
    import numpy as np
    import pandas as pd
    from tracker import analysis
    steady = {f"S{i}": [100 + i] * 20 for i in range(30)}
    g = analysis.daily_gains(_captures(steady), ["region", "job", "name"])
    f = analysis.forecast(g, g.droplevel([0, 1]).iloc[:1])
    assert [h["h"] for h in f["horizons"]] == [1, 3, 7] and [h["origins"] for h in f["horizons"]] == [13, 11, 7]
    for h in f["horizons"]:                                       # a steady player is forecast perfectly
        assert all(v == 0 for v in h["error"].values()) and all(v == 1 for v in h["close"].values())
    assert f["horizons"][2]["range"] == 1
    assert f["mine"]["S0"]["7"]["days"][-1] == "2026-11-21" and f["mine"]["S0"]["7"]["real"][-1] == 700
    # Changing the future changes the real value, never the forecast
    past = np.array([[10., 0, 20, 30, 0, 0, 80, 40]])
    a, b = (analysis._replay(np.hstack([past, [[x, x, x]]]), 3) for x in (1., 999.))
    last = lambda r, m: r[m][r["origin"] == 8][0]
    assert all(last(a, m) == last(b, m) for m in analysis.METHODS) and last(a, "real") == 3 and last(b, "real") == 2997
    assert last(a, "last") == 120 and last(a, "avg3") == 120 and last(a, "med7") == 60 and last(a, "week") == 50
    assert last(a, "avg7") == pytest.approx(170 / 7 * 3) and last(a, "avg30") == pytest.approx(180 / 8 * 3)
    empty = analysis.forecast(pd.DataFrame(), pd.DataFrame())
    assert empty["horizons"] == [] and empty["mine"] == {}


def test_player_rhythms(tmp_path):
    from tracker import analysis
    rows = {f"Off{i}": [0] * 10 for i in range(8)} | {f"Rare{i}": [0] * 8 + [5, 5] for i in range(6)} \
        | {f"Reg{i}": [9, 0] * 5 for i in range(5)} | {f"Day{i}": [7] * 10 for i in range(4)} | {"Gap": [7, 7, None, 7, 7, 7, 7, 7, 7, 7]}
    peers = _captures({**rows, "Me": [3] * 10})
    prog = _captures({"Me": [3] * 10}).rename(columns={"name": "character"})
    r = analysis.build({"peers": peers, "progress": prog}, ["Me"])
    p = r["profiles"]
    assert [g["players"] for g in p["groups"]] == [8, 6, 5, 5]    # a missed day does not make a player inactive
    assert p["players"] == sum(p["histogram"]) == 24 and "Me" not in str(p["by_job"])
    assert p["you"][0]["rhythm"] == 3 and p["you"][0]["same_rhythm"] == 5 and p["you"][0]["peers"] == 24
    assert abs(sum(g["exp_share"] for g in p["groups"]) - 1) < 1e-3
    assert list(analysis.rhythm_of([0, .01, .29, .3, .79, .8, 1])) == [0, 1, 1, 2, 2, 3, 3]
    text = json.dumps({"f": r["forecast"], "p": p}, allow_nan=False)
    assert not any(n in text for n in ("Off0", "Rare0", "Day0"))  # no player is named
    none = analysis.build({"peers": peers.iloc[:0], "progress": prog}, ["Me"])
    assert none["profiles"] is None and none["forecast"]["horizons"] == []


def test_exports_are_rewritten_only_when_they_change(tmp_path, monkeypatch):
    from tracker import export
    p = _alert_db(tmp_path / "t.db")
    ignore = tmp_path / "ignore.txt"
    monkeypatch.setattr(export, "DASHBOARD_JSON", tmp_path / "d.json")
    monkeypatch.setattr(export, "INSIGHTS_JSON", tmp_path / "i.json")
    monkeypatch.setattr(export, "write_dashboard", lambda db_path: export._write_json(export.DASHBOARD_JSON, build(db_path)))
    monkeypatch.setattr(export, "write_excel", lambda db_path: None)
    real = export.build_dashboard
    build = lambda db_path: real(db_path, tmp_path / "none.json", ignore)
    monkeypatch.setattr(export, "build_dashboard", build)
    assert export.refresh(p) is True and export.refresh(p) is False
    assert export.refresh(tmp_path / "empty.db") is False         # an empty database never blanks the site
    ignore.write_text("hero1")
    assert export.refresh(p) is True
    c = json.loads((tmp_path / "d.json").read_text())["characters"][0]
    assert c["culvert_ignored"] and c["weekly"] == []
