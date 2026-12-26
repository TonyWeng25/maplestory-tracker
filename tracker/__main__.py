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
  notify  events|recap|test   Discord alerts ($DISCORD_WEBHOOK_URL); [--force] sends again
  issue-entry                 record a Culvert score sent with the dashboard's GitHub form ($ISSUE_BODY)
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import collector, db, export, insights, notify
from .nexon import NexonClient, NexonError, world_name

ROOT = Path(__file__).resolve().parent.parent
# GMS names: letters (accents included) and digits only, 2 to 13 characters
NAME_RE = re.compile(r"\A[^\W_]{2,13}\Z")   # \Z: no trailing newline either


def one_line(text, limit: int = 200) -> str:
    """Untrusted text (workflow inputs, issue forms) as a single short line: no line breaks or
    control characters can reach a log, $GITHUB_OUTPUT or a comment."""
    return " ".join(str(text or "").split())[:limit]


def cmd_collect(a):
    snaps = collector.collect(a.db)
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
        print(f"::{kind}::{one_line(msg, 500)}", flush=True)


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
    snaps = collector.collect(a.db)
    if not snaps:
        logging.error("No character collected.")
        return 1
    if not any(s["stored"] for s in snaps):
        changed = export.refresh(a.db)
        logging.info("Nothing new from Nexon: %s.", "exports refreshed (settings or code changed)" if changed
                     else "peers and exports left as they are")
        return 0
    code = 0
    try:
        cmd_peers(a)
    except Exception as exc:                     # the benchmark must never block the daily snapshot
        logging.warning("Peers skipped: %s", exc)
    cmd_export(a)
    return code


def entry_week(text: str | None) -> date:
    """Thursday of the week named by any of its days (empty = the current week). A week that has not
    started yet is refused: it can only be a typing mistake."""
    today = datetime.now(timezone.utc).date()
    try:
        week = db.week_start(date.fromisoformat(text) if text else today)
    except ValueError:
        raise ValueError(f"'{text}' is not a date (YYYY-MM-DD)") from None
    if week > today:
        raise ValueError(f"the week of {week} has not started yet")
    return week


def cmd_weekly(a):
    try:
        week = entry_week(a.week)
    except ValueError as exc:
        logging.error("Not recorded: %s.", exc)
        return 1
    conn = db.connect(a.db)
    row = conn.execute("SELECT name FROM characters WHERE lower(name)=lower(?)", (a.character,)).fetchone()
    if not row:
        logging.error("'%s' is not in the database yet: run `collect` first.", a.character)
        return 1
    name = row[0]
    if not 0 <= a.culvert <= 10_000_000:
        logging.error("Culvert score out of range: %s", a.culvert)
        return 1
    db.upsert_weekly(conn, name, week.isoformat(), a.culvert, one_line(a.note) or None,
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
    if not math.isfinite(raw):                   # "inf", "nan", "1e400"
        raise ValueError(f"'{text}' is not a score")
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
        msg = one_line(msg, 300)                 # the form is free text: one line, short, in the output
        logging.info(msg) if code == 0 else logging.error(msg)
        if out:
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(f"message={msg}\n")
        return code

    try:
        score = parse_score(f.get("culvert score", ""))
        week = one_line(f.get("week (any day of it)", ""), 10) or None
        start = entry_week(week)
    except ValueError as exc:
        return reply(f"❌ Not recorded: {exc}.", 1)

    class Args:
        db, character, culvert, note = a.db, one_line(f.get("character", ""), 40), score, None
    Args.week = week
    if cmd_weekly(Args) != 0:
        return reply(f"❌ Not recorded: '{Args.character}' is not a tracked character.", 1)
    hidden = " It is listed in config/culvertignore.txt, so the dashboard does not show it." \
        if Args.character.lower() in collector.load_culvert_ignore() else ""
    return reply(f"✅ Recorded: {Args.character} · Culvert {score:,} · week of {start} (Thursday).{hidden}", 0)


def cmd_add_character(a):
    a.name, a.label = one_line(a.name, 40), one_line(a.label, 30) or None
    if not NAME_RE.match(a.name):
        logging.error("'%s' is not a valid character name (letters and digits, 2 to 13).", a.name)
        return 1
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


def cmd_notify(a):
    return notify.run(a.what, db_path=a.db, force=a.force)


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
    nt = sub.add_parser("notify", help="Discord alerts")
    nt.add_argument("what", choices=["events", "recap", "test"])
    nt.add_argument("--force", action="store_true", help="send even if already sent, at any hour")
    nt.set_defaults(fn=cmd_notify)
    ac = sub.add_parser("add-character")
    ac.add_argument("name")
    ac.add_argument("--region", default="eu", choices=["eu", "na"])
    ac.add_argument("--label")
    ac.set_defaults(fn=cmd_add_character)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
