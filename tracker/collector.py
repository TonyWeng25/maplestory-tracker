"""Builds one daily snapshot per character from the 8 ranking boards."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from . import db, levels
from .nexon import NexonClient, NexonError, world_name

log = logging.getLogger("tracker")
ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "characters.json"


def load_config(path: Path = CONFIG) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["characters"]


def build_snapshot(name: str, responses: dict[str, dict | None], now: datetime) -> dict:
    """Pure function: raw board rows -> one flat snapshot row (easy to unit-test)."""
    base = responses["overall"]
    if base is None:
        raise NexonError(f"'{name}' not found in the overall ranking")

    level, exp = int(base["level"]), int(base.get("exp") or 0)

    def pick(board, field):
        row = responses.get(board)
        return None if row is None else row.get(field)

    return {
        "character": base["characterName"],
        "snapshot_date": now.date().isoformat(),
        "fetched_at": now.isoformat(timespec="seconds"),
        "level": level,
        "exp": exp,
        "exp_pct": levels.exp_pct(level, exp),
        "total_exp": levels.total_exp(level, exp),
        "job": base.get("jobName"),
        "world_id": base.get("worldID"),
        "img_url": base.get("characterImgURL"),
        "rank_overall": base.get("rank"),
        "rank_overall_change": base.get("gap"),
        "rank_world": pick("world", "rank"),
        "rank_world_change": pick("world", "gap"),
        "rank_job": pick("job", "rank"),
        "rank_job_change": pick("job", "gap"),
        "exp_week": pick("weekly", "gap"),
        "rank_week": pick("weekly", "rank"),
        "exp_month": pick("monthly", "gap"),
        "rank_month": pick("monthly", "rank"),
        "legion_level": pick("legion", "legionLevel"),
        "raid_power": pick("legion", "raidPower"),
        "rank_legion": pick("legion", "rank"),
        "achievement_score": pick("achievement", "starSum"),
        "achievement_tier": pick("achievement", "tierID"),
        "rank_achievement": pick("achievement", "rank"),
        "fame": pick("fame", "exp"),
        "rank_fame": pick("fame", "rank"),
    }


def fetch_responses(client: NexonClient, name: str) -> dict[str, dict | None]:
    """Query every board for one character. Secondary boards may fail without killing the run."""
    out: dict[str, dict | None] = {"overall": client.overall(name, "legendary")}
    base = out["overall"]
    if base is None:
        return out
    wid, job = base.get("worldID"), base.get("jobName")
    calls = {
        "world": lambda: client.world(name, wid),
        "job": lambda: client.job(name, job),
        "weekly": lambda: client.overall(name, "weekly"),
        "monthly": lambda: client.overall(name, "monthly"),
        "legion": lambda: client.legion(name, wid),
        "achievement": lambda: client.achievement(name),
        "fame": lambda: client.fame(name),
    }
    for board, call in calls.items():
        try:
            out[board] = call()
        except NexonError as exc:
            log.warning("  %s: %s", board, exc)
            out[board] = None
    return out


def collect(db_path=db.DEFAULT_DB, config_path=CONFIG, raw_dump: Path | None = None) -> list[dict]:
    """Collect every configured character and store today's snapshot."""
    now = datetime.now(timezone.utc)
    conn = db.connect(db_path)
    results, raw = [], {}
    clients: dict[str, NexonClient] = {}

    for char in load_config(config_path):
        name, region = char["name"], char.get("region", "eu").lower()
        client = clients.setdefault(region, NexonClient(region=region))
        log.info("→ %s (%s)", name, region.upper())
        try:
            responses = fetch_responses(client, name)
            snap = build_snapshot(name, responses, now)
        except NexonError as exc:
            log.error("  ✗ %s", exc)
            continue
        raw[name] = responses
        db.upsert_character(conn, snap["character"], region, snap["world_id"],
                            world_name(snap["world_id"]), snap["job"], snap["img_url"],
                            snap["snapshot_date"])
        db.upsert_snapshot(conn, snap)
        results.append(snap)
        log.info("  ✓ Lv.%s (%s) · %s · %s · rank #%s",
                 snap["level"], "MAX" if snap["exp_pct"] is None else f"{snap['exp_pct']:.2f} %", snap["job"],
                 world_name(snap["world_id"]), snap["rank_overall"])

    conn.commit()
    conn.close()
    if raw_dump:
        raw_dump.parent.mkdir(parents=True, exist_ok=True)
        raw_dump.write_text(json.dumps({"fetched_at": now.isoformat(), "responses": raw},
                                       indent=1, ensure_ascii=False))
    return results
