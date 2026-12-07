# Maple Tracker — © 2026 TonyWeng25. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Command line: python -m tracker <command>

  collect                     fetch today's snapshot for every character in config/characters.json
  peers                       capture the ~100 class-leaderboard neighbours of each character (benchmark)
  demographics                count Lv 260/270/280/290/300 characters per class and world (~45 min, resumable)
  export                      write docs/data/*.json + data/export/*.xlsx/csv
  update                      collect + peers + export (what the daily GitHub Action runs)
  weekly  -c NAME --culvert N [--week YYYY-MM-DD] [--note TXT]
                              record the Culvert score (defaults to the current week)
  add-character NAME [--region eu|na] [--label TXT]
                              check NAME exists in the rankings, then add it to the config
  import-raw FILE [--date YYYY-MM-DD]
                              rebuild a snapshot from a saved raw API dump (tests, backfill)
  demo                        build data/demo.db + docs/data/demo.json with simulated history
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import collector, db, export, insights
from .nexon import NexonClient, NexonError, world_name

ROOT = Path(__file__).resolve().parent.parent
LAST_RUN = ROOT / "data" / "last_run.json"


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def cmd_collect(a):
    snaps = collector.collect(a.db, raw_dump=LAST_RUN)
    if not snaps:
        logging.error("No character collected.")
        return 1
    return 0


def cmd_export(a):
    p = export.write_dashboard(db_path=a.db)
    x = export.write_excel(db_path=a.db)
    i = export.write_insights(db_path=a.db)
    logging.info("Dashboard: %s\nInsights:  %s\nExcel:     %s",
                 p.relative_to(ROOT), i.relative_to(ROOT), x.relative_to(ROOT))
    return 0


def cmd_peers(a):
    conn = db.connect(a.db)
    chars = insights.tracked_characters(conn)
    day = collector.snapshot_day(datetime.now(timezone.utc)).isoformat()
    for region in sorted({c["region"] for c in chars}):
        client = NexonClient(region=region)
        n = insights.collect_peers(client, conn, [c for c in chars if c["region"] == region], day)
        logging.info("✓ %s peer rows stored (%s)", n, region.upper())
    return 0


def cmd_demographics(a):
    """Exit code 1 when the snapshot is incomplete, so the run shows as failed in GitHub Actions."""
    conn = db.connect(a.db)
    regions = sorted({c.get("region", "eu") for c in collector.load_config()})
    complete = True
    for region in regions:
        client = NexonClient(region=region, delay=1.1, retries=4, backoff=10)
        logging.info("→ GMS %s demographics (week of %s)", region.upper(),
                     insights.demographics_week(datetime.now(timezone.utc).date()))
        try:
            stored, missing = insights.collect_demographics(client, conn)
            logging.info("✓ %s boards stored, %s missing, %s API calls", stored, missing, client.calls)
            complete &= missing == 0
        except insights.Blocked as exc:
            logging.error("✗ %s", exc)
            complete = False
    return 0 if complete else 1


def cmd_update(a):
    code = cmd_collect(a)
    try:
        cmd_peers(a)
    except Exception as exc:                     # the benchmark must never block the daily snapshot
        logging.warning("Peers skipped: %s", exc)
    cmd_export(a)
    return code


def cmd_weekly(a):
    week = monday(date.fromisoformat(a.week) if a.week else datetime.now(timezone.utc).date())
    conn = db.connect(a.db)
    row = conn.execute("SELECT name FROM characters WHERE lower(name)=lower(?)", (a.character,)).fetchone()
    if not row:
        logging.error("'%s' is not in the database yet: run `collect` first.", a.character)
        return 1
    name = row[0]
    db.upsert_weekly(conn, name, week.isoformat(), a.culvert, a.note,
                     datetime.now(timezone.utc).isoformat(timespec="seconds"))
    conn.commit()
    logging.info("✓ %s · week of %s · Culvert=%s", name, week, a.culvert)
    return 0


def cmd_add_character(a):
    cfg_path = collector.CONFIG
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if any(c["name"].lower() == a.name.lower() for c in cfg["characters"]):
        logging.info("'%s' is already tracked.", a.name)
        return 0
    try:
        row = NexonClient(region=a.region).overall(a.name)
    except NexonError as exc:
        logging.error("API error: %s", exc)
        return 1
    if row is None:
        logging.error("'%s' not found in the %s rankings (spelling? I/l, 0/O?)",
                      a.name, a.region.upper())
        return 1
    entry = {"name": row["characterName"], "region": a.region}
    if a.label:
        entry["label"] = a.label
    cfg["characters"].append(entry)
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logging.info("✓ Added: %s · Lv.%s %s · %s", row["characterName"], row["level"],
                 row["jobName"], world_name(row["worldID"]))
    return 0


def cmd_import_raw(a):
    raw = json.loads(Path(a.file).read_text(encoding="utf-8"))
    when = (datetime.fromisoformat(a.date).replace(tzinfo=timezone.utc) if a.date
            else datetime.fromisoformat(raw["fetched_at"]))
    regions = {c["name"].lower(): c.get("region", "eu") for c in collector.load_config()}
    conn = db.connect(a.db)
    for name, responses in raw["responses"].items():
        s = collector.build_snapshot(name, responses, when)
        db.upsert_character(conn, s["character"], regions.get(name.lower(), "eu"), s["world_id"],
                            world_name(s["world_id"]), s["job"], s["img_url"], s["snapshot_date"])
        db.upsert_snapshot(conn, s)
        logging.info("✓ %s %s Lv.%s (%.2f %%)", s["snapshot_date"], s["character"], s["level"], s["exp_pct"])
    conn.commit()
    return 0


def cmd_demo(a):
    from . import demo
    path = demo.generate()
    out = export.write_dashboard(path=ROOT / "docs" / "data" / "demo.json", db_path=path, demo=True)
    logging.info("Demo: %s + %s", path.relative_to(ROOT), out.relative_to(ROOT))
    return 0


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(prog="tracker", description="MapleStory GMS progression tracker")
    p.add_argument("--db", default=str(db.DEFAULT_DB), help="path of the SQLite database")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect").set_defaults(fn=cmd_collect)
    sub.add_parser("peers").set_defaults(fn=cmd_peers)
    sub.add_parser("demographics").set_defaults(fn=cmd_demographics)
    sub.add_parser("export").set_defaults(fn=cmd_export)
    sub.add_parser("update").set_defaults(fn=cmd_update)
    w = sub.add_parser("weekly")
    w.add_argument("-c", "--character", required=True)
    w.add_argument("--culvert", type=int, required=True)
    w.add_argument("--week", help="any day of the target week (default: current week)")
    w.add_argument("--note")
    w.set_defaults(fn=cmd_weekly)
    ac = sub.add_parser("add-character")
    ac.add_argument("name")
    ac.add_argument("--region", default="eu", choices=["eu", "na"])
    ac.add_argument("--label")
    ac.set_defaults(fn=cmd_add_character)
    ir = sub.add_parser("import-raw")
    ir.add_argument("file")
    ir.add_argument("--date")
    ir.set_defaults(fn=cmd_import_raw)
    sub.add_parser("demo").set_defaults(fn=cmd_demo)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
