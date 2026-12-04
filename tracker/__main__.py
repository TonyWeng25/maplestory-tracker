"""Command line: python -m tracker <command>

  collect                     fetch today's snapshot for every character in config/characters.json
  export                      write docs/data/dashboard.json + data/export/*.xlsx/csv
  update                      collect + export (what the daily GitHub Action runs)
  weekly  -c NAME --culvert N [--flag N] [--week YYYY-MM-DD] [--note TXT]
                              record Culvert / Flag Race (defaults to the current week)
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

from . import collector, db, export
from .nexon import NexonClient, NexonError, world_name

ROOT = Path(__file__).resolve().parent.parent
LAST_RUN = ROOT / "data" / "last_run.json"


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def cmd_collect(a):
    snaps = collector.collect(a.db, raw_dump=LAST_RUN)
    if not snaps:
        logging.error("Aucun personnage collecté.")
        return 1
    return 0


def cmd_export(a):
    p = export.write_dashboard(db_path=a.db)
    x = export.write_excel(db_path=a.db)
    logging.info("Dashboard : %s\nExcel     : %s", p.relative_to(ROOT), x.relative_to(ROOT))
    return 0


def cmd_update(a):
    code = cmd_collect(a)
    cmd_export(a)
    return code


def cmd_weekly(a):
    week = monday(date.fromisoformat(a.week) if a.week else datetime.now(timezone.utc).date())
    conn = db.connect(a.db)
    exists = conn.execute("SELECT 1 FROM characters WHERE lower(name)=lower(?)", (a.character,)).fetchone()
    if not exists:
        logging.error("'%s' n'est pas encore en base : lance d'abord `collect`.", a.character)
        return 1
    name = conn.execute("SELECT name FROM characters WHERE lower(name)=lower(?)", (a.character,)).fetchone()[0]
    db.upsert_weekly(conn, name, week.isoformat(), a.culvert, a.flag, a.note,
                     datetime.now(timezone.utc).isoformat(timespec="seconds"))
    conn.commit()
    logging.info("✓ %s · semaine du %s · Culvert=%s · Flag=%s", name, week, a.culvert, a.flag)
    return 0


def cmd_add_character(a):
    cfg_path = collector.CONFIG
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if any(c["name"].lower() == a.name.lower() for c in cfg["characters"]):
        logging.info("'%s' est déjà suivi.", a.name)
        return 0
    try:
        row = NexonClient(region=a.region).overall(a.name)
    except NexonError as exc:
        logging.error("Erreur API : %s", exc)
        return 1
    if row is None:
        logging.error("'%s' introuvable dans le classement %s (orthographe ? I/l, 0/O ?)",
                      a.name, a.region.upper())
        return 1
    entry = {"name": row["characterName"], "region": a.region}
    if a.label:
        entry["label"] = a.label
    cfg["characters"].append(entry)
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logging.info("✓ Ajouté : %s · Lv.%s %s · %s", row["characterName"], row["level"],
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
    logging.info("Démo : %s + %s", path.relative_to(ROOT), out.relative_to(ROOT))
    return 0


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(prog="tracker", description="Suivi de progression MapleStory GMS")
    p.add_argument("--db", default=str(db.DEFAULT_DB), help="chemin de la base SQLite")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect").set_defaults(fn=cmd_collect)
    sub.add_parser("export").set_defaults(fn=cmd_export)
    sub.add_parser("update").set_defaults(fn=cmd_update)
    w = sub.add_parser("weekly")
    w.add_argument("-c", "--character", required=True)
    w.add_argument("--culvert", type=int)
    w.add_argument("--flag", type=int)
    w.add_argument("--week", help="n'importe quel jour de la semaine visée (défaut : semaine en cours)")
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
