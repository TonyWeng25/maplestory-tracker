# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Command line: python -m tracker <command>

  collect                     fetch today's snapshot for every character in config/characters.json
  peers                       capture the ~100 class-leaderboard neighbours of each character (benchmark)
  demographics                count Lv 260/270/280/285/290/295/300 characters per class and world
                              [--budget MIN]  (resumable: a re-run only fills the gaps)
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
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import collector, db, export, insights
from .nexon import NexonClient, NexonError, world_name

ROOT = Path(__file__).resolve().parent.parent
LAST_RUN = ROOT / "data" / "last_run.json"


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


def _gh(kind: str, msg: str) -> None:
    """GitHub Actions annotation (shown on the run page, even to visitors who are not signed in)."""
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::{kind}::{msg}", flush=True)


def _summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def cmd_demographics(a):
    """Exit 0 when the week is complete or the time budget ran out after progress (a catch-up pass
    resumes it), exit 1 when Nexon blocked us or a pass stored nothing (shows red in GitHub Actions)."""
    import time
    conn = db.connect(a.db)
    deadline = time.monotonic() + a.budget * 60 if a.budget else None
    regions = sorted({c.get("region", "eu") for c in collector.load_config()})
    week = insights.demographics_week(datetime.now(timezone.utc).date())
    code, report = 0, [f"### GMS demographics · week of {week}", "",
                       "| Region | Already stored | Stored now | Refused | Left | API | Outcome |",
                       "|---|---|---|---|---|---|---|"]
    for region in regions:
        client = NexonClient(region=region, delay=1.1, retries=4, backoff=10)
        logging.info("→ GMS %s demographics (week of %s)", region.upper(), week)
        try:
            r = insights.collect_demographics(client, conn, deadline=deadline)
            if r["left"] or r["failed"]:
                outcome = (f"incomplete: {r['left'] + r['failed']} boards left for the next pass"
                           if r["stored"] else "no progress")
                _gh("warning" if r["stored"] else "error", f"{region.upper()} demographics {outcome}")
                code = code or (0 if r["stored"] else 1)
            else:
                outcome = "complete" if r["stored"] else "already complete"
                try:                             # the weekly list of Lv 290+ characters (departures)
                    ro = insights.collect_roster(client, conn, deadline=deadline)
                    outcome += (f" · Lv {insights.ROSTER_LEVEL}+ list: {ro['done'] + ro['stored']} world(s)"
                                + (f", {ro['left']} left for the next pass" if ro["left"] else ""))
                except NexonError as exc:            # the counts are stored: the next pass retries the list
                    outcome += " · Lv 290+ list failed"
                    _gh("warning", f"{region.upper()} Lv {insights.ROSTER_LEVEL}+ list: {exc}")
        except insights.Blocked as exc:
            r, outcome, code = {"done": "-", "stored": "-", "failed": "-", "left": "-"}, "blocked", 1
            _gh("error", f"{region.upper()} demographics: {exc}")
        logging.info("✓ %s: %s (%s)", region.upper(), outcome, client.stats())
        report.append(f"| {region.upper()} | {r['done']} | {r['stored']} | {r['failed']} | {r['left']} "
                      f"| {client.stats()} | {outcome} |")
    _summary(report)
    return code


def cmd_update(a):
    snaps = collector.collect(a.db, raw_dump=LAST_RUN)
    if not snaps:
        logging.error("No character collected.")
        return 1
    if not any(s["stored"] for s in snaps):
        if db.FIXES_APPLIED:                     # a stored-data fix was applied: publish it
            logging.info("Data fixes applied (%s): exporting.", ", ".join(db.FIXES_APPLIED))
            cmd_export(a)
        else:
            logging.info("Nothing new from Nexon: peers and exports left as they are.")
        return 0
    code = 0
    try:
        cmd_peers(a)
    except Exception as exc:                     # the benchmark must never block the daily snapshot
        logging.warning("Peers skipped: %s", exc)
    cmd_export(a)
    return code


def cmd_weekly(a):
    week = db.week_start(date.fromisoformat(a.week) if a.week else datetime.now(timezone.utc).date())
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


def parse_score(text: str) -> int:
    """Culvert score as typed by a person: "160000", "160,000", "160 000", "160k", "1.2M"."""
    t = (text or "").strip().lower().replace(",", "").replace(" ", "").replace("\u202f", "").replace("_", "")
    mult = 1
    if t.endswith(("k", "m")):
        mult, t = (1_000 if t[-1] == "k" else 1_000_000), t[:-1]
    try:
        raw = float(t) * mult
    except ValueError:
        raise ValueError(f"'{text}' is not a score") from None
    value = round(raw)
    if abs(raw - value) > 1e-6 or not 0 <= value <= 10_000_000:   # 1.15M -> 1150000, 160.5 -> refused
        raise ValueError(f"'{text}' is not a plausible Culvert score")
    return value


def parse_issue_form(body: str) -> dict:
    """Fields of a GitHub issue form: '### Label' headings, each followed by its value."""
    fields, label = {}, None
    for line in (body or "").splitlines():
        if line.startswith("### "):
            label = line[4:].strip().lower()
            fields[label] = ""
        elif label is not None and line.strip():
            fields[label] = (fields[label] + "\n" + line.strip()).strip()
    return {k: ("" if v == "_No response_" else v) for k, v in fields.items()}


def cmd_issue_entry(a):
    """Record a Culvert score sent with the dashboard's pre-filled GitHub form (issue body in $ISSUE_BODY).
    Writes a one-line result to $GITHUB_OUTPUT (message=...) for the reply on the issue."""
    f = parse_issue_form(os.environ.get("ISSUE_BODY", ""))
    out = os.environ.get("GITHUB_OUTPUT")

    def reply(msg: str, code: int) -> int:
        logging.info(msg) if code == 0 else logging.error(msg)
        if out:
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(f"message={msg}\n")
        return code

    try:
        score = parse_score(f.get("culvert score", ""))
        week = f.get("week (any day of it)", "") or None
        if week:
            date.fromisoformat(week)
    except ValueError as exc:
        return reply(f"❌ Not recorded: {exc}.", 1)

    class Args:
        db, character, culvert, note = a.db, f.get("character", ""), score, None
    Args.week = week
    if cmd_weekly(Args) != 0:
        return reply(f"❌ Not recorded: '{Args.character}' is not a tracked character.", 1)
    start = db.week_start(date.fromisoformat(week) if week else datetime.now(timezone.utc).date())
    return reply(f"✅ Recorded: {Args.character} · Culvert {score:,} · week of {start} (Thursday).", 0)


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
    dm = sub.add_parser("demographics")
    dm.add_argument("--budget", type=float, default=0,
                    help="stop cleanly after this many minutes (0 = no limit); a re-run resumes")
    dm.set_defaults(fn=cmd_demographics)
    sub.add_parser("export").set_defaults(fn=cmd_export)
    sub.add_parser("update").set_defaults(fn=cmd_update)
    w = sub.add_parser("weekly")
    w.add_argument("-c", "--character", required=True)
    w.add_argument("--culvert", type=int, required=True)
    w.add_argument("--week", help="any day of the target week (default: current week)")
    w.add_argument("--note")
    w.set_defaults(fn=cmd_weekly)
    sub.add_parser("issue-entry", help="record a Culvert score from the GitHub form ($ISSUE_BODY)") \
        .set_defaults(fn=cmd_issue_entry)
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
