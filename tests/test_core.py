"""Run with: python -m pytest -q"""

import json
from datetime import datetime, timezone
from pathlib import Path

from tracker import collector, db, levels

FIXTURE = Path(__file__).parent / "fixtures" / "saffronyx_2026-12-04.json"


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
    """Full collect() path: HTTP layer mocked with the real payloads, DB + raw dump checked."""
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
    monkeypatch.setattr(nexon.NexonClient, "delay", 0)
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"characters": [{"name": "saffronyx", "region": "eu"}]}))
    snaps = collector.collect(tmp_path / "t.db", cfg, raw_dump=tmp_path / "raw.json")
    assert len(snaps) == 1 and snaps[0]["character"] == "Saffronyx"
    conn = db.connect(tmp_path / "t.db")
    row = conn.execute("SELECT * FROM v_latest").fetchone()
    assert (row["level"], row["rank_job"], row["legion_level"], row["fame"]) == (294, 38, 10_055, 222)
    assert json.loads((tmp_path / "raw.json").read_text())["responses"]["saffronyx"]["overall"]["level"] == 294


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
    assert FakeClient.calls < 60          # pure bisection would need ~60 for 5 thresholds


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
    assert conn.execute("SELECT culvert FROM weekly_manual").fetchone()[0] == 156023
    db.upsert_weekly(conn, "A", "2026-11-30", None, "note")      # None keeps the stored score
    assert tuple(conn.execute("SELECT culvert, note FROM weekly_manual").fetchone()) == (156023, "note")


def test_demo_database_builds_a_full_dashboard(tmp_path):
    from tracker import demo, export
    path = demo.generate(days=40, path=tmp_path / "demo.db")
    d = export.build_dashboard(db_path=path, demo=True)
    assert [c["name"] for c in d["characters"]][:1] == ["Saffronyx"]
    for c in d["characters"]:
        assert len(c["history"]) == 40 and c["benchmark"]["status"] == "ok"
        assert all("flag_race" not in w for w in c["weekly"])
