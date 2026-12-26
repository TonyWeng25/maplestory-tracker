# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Builds one daily snapshot per character from 9 ranking boards, plus its leaderboard neighbours."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import db, levels
from .nexon import NexonClient, NexonError, world_name, world_type_index

log = logging.getLogger("tracker")
ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "characters.json"
CULVERT_IGNORE = ROOT / "config" / "culvertignore.txt"


LATE_RUN_HOURS = 3     # a late 23:37 run, or the 01:37 run, still belongs to "yesterday"


def snapshot_day(now: datetime) -> date:
    """Day a snapshot is filed under (UTC).

    The daily job runs several times a day (last ones at 23:37 and 01:37 UTC) and GitHub can start
    scheduled runs late. A run between 00:00 and 03:00 UTC is therefore filed under the previous day,
    so a late start never creates a gap followed by a duplicate.
    """
    now = now.astimezone(timezone.utc)
    return (now - timedelta(days=1)).date() if now.hour < LATE_RUN_HOURS else now.date()


def load_config(path: Path = CONFIG) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["characters"]


def load_culvert_ignore(path: Path = CULVERT_IGNORE) -> set[str]:
    """Names (lower case) left out of the Culvert views: one per line, "#" starts a comment, no file = nobody."""
    if not Path(path).exists():
        return set()
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return {n for n in (line.split("#", 1)[0].strip().lower() for line in lines) if n}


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
        "snapshot_date": snapshot_day(now).isoformat(),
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
        "rank_job_world": pick("job_world", "rank"),
        "rank_job_world_change": pick("job_world", "gap"),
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


# Snapshot fields that come from each secondary board
BOARD_FIELDS = {
    "world": ("rank_world", "rank_world_change"),
    "job": ("rank_job", "rank_job_change"),
    "job_world": ("rank_job_world", "rank_job_world_change"),
    "weekly": ("exp_week", "rank_week"),
    "monthly": ("exp_month", "rank_month"),
    "legion": ("legion_level", "raid_power", "rank_legion"),
    "achievement": ("achievement_score", "achievement_tier", "rank_achievement"),
    "fame": ("fame", "rank_fame"),
}


def fetch_responses(client: NexonClient, name: str, failed: list[str] | None = None) -> dict[str, dict | None]:
    """Query every board for one character. Secondary boards may fail without killing the run: their
    names are added to `failed`, to tell "no answer" from "not ranked" (None in both cases)."""
    out: dict[str, dict | None] = {"overall": client.overall(name, "legendary")}
    base = out["overall"]
    if base is None:
        return out
    wid, job = base.get("worldID"), base.get("jobName")
    calls = {
        "world": lambda: client.world(name, wid),
        "job": lambda: client.job(name, job),
        "job_world": lambda: client.job(name, job, reboot_index=world_type_index(wid)),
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
            if failed is not None:
                failed.append(board)
    return out


NEIGHBOUR_BOARDS = {
    # board key: (API board, params builder, rank field in the snapshot)
    "overall": ("overall", lambda s: {"id": "legendary", "reboot_index": 0}, "rank_overall"),
    "world": ("world", lambda s: {"id": s["world_id"]}, "rank_world"),
    "job": ("job", lambda s: {"id": s["job"], "reboot_index": 0}, "rank_job"),
    "job_world": ("job", lambda s: {"id": s["job"], "reboot_index": world_type_index(s["world_id"])},
                  "rank_job_world"),
}


def fetch_neighbours(client: NexonClient, snap: dict, around: int = 2) -> list[dict]:
    """The `around` characters above and below the character on each of its 4 leaderboards (1 call each)."""
    out = []
    for key, (board, params, rank_field) in NEIGHBOUR_BOARDS.items():
        rank = snap.get(rank_field)
        if not rank or snap.get("world_id") is None or not snap.get("job"):
            continue
        try:
            _, rows = client.slice(board, max(1, int(rank) - around), **params(snap))
        except NexonError as exc:
            log.warning("  neighbours %s: %s", key, exc)
            continue
        for r in rows:
            if abs(int(r["rank"]) - int(rank)) <= around:
                lvl, exp = int(r["level"]), int(r.get("exp") or 0)
                out.append({"board": key, "rank": int(r["rank"]), "name": r["characterName"], "level": lvl,
                            "exp": exp, "total_exp": levels.total_exp(lvl, exp), "job": r.get("jobName"),
                            "world_id": r.get("worldID")})
    return out


LEGION_FIELDS = ("legion_level", "raid_power", "rank_legion")


def account_groups(config: list[dict], worlds: dict[str, int | None]) -> dict[str, list[str]]:
    """Characters that share a Legion, i.e. the same account on the same world.

    Nexon's rankings do not say which characters belong to which account, so tracked characters on
    the same region + world are assumed to be one account, unless config gives them different
    "account" values (set it when you track characters of several accounts on one world).
    """
    groups: dict[str, list[str]] = {}
    for c in config:
        name = c["name"]
        key = f'{c.get("region", "eu").lower()}:{worlds.get(name.lower())}:{c.get("account", "")}'
        groups.setdefault(key, []).append(name)
    return groups


def share_legion(conn, config: list[dict]) -> int:
    """Copy the Legion of an account's ranked character to its other tracked characters.

    Nexon's Legion board lists one character per account (the one that represents it) and the
    other boards report 0 for everyone, so only that character gets Legion data. Applied to every
    snapshot still missing it (past ones too); a group with two ranked characters is ambiguous and
    left alone — give them different "account" values in the config. Returns rows filled.
    """
    worlds = {r[0].lower(): r[1] for r in conn.execute("SELECT name, world_id FROM characters")}
    filled = 0
    for members in account_groups(config, worlds).values():
        if len(members) < 2:
            continue
        marks = ",".join("?" * len(members))
        sources = [r[0] for r in conn.execute(
            f"SELECT DISTINCT character FROM snapshots WHERE character COLLATE NOCASE IN ({marks}) "
            f"AND legion_level IS NOT NULL AND legion_from IS NULL", members)]
        if len(sources) != 1:
            if len(sources) > 1:
                log.warning("  Legion: %s are all ranked, set \"account\" in the config to tell them apart",
                            ", ".join(sources))
            continue
        src = sources[0]
        for target in members:
            if target.lower() == src.lower():
                continue
            cur = conn.execute(
                f"""UPDATE snapshots SET ({", ".join(LEGION_FIELDS)}, legion_from) =
                      (SELECT {", ".join("s." + f for f in LEGION_FIELDS)}, s.character FROM snapshots s
                       WHERE s.character = ? AND s.snapshot_date = snapshots.snapshot_date)
                    WHERE character = ? COLLATE NOCASE AND legion_level IS NULL
                      AND EXISTS (SELECT 1 FROM snapshots s WHERE s.character = ?
                                  AND s.snapshot_date = snapshots.snapshot_date AND s.legion_level IS NOT NULL)""",
                (src, target, src))
            filled += cur.rowcount
    return filled


IGNORED_IN_COMPARISON = {"character", "snapshot_date", "fetched_at", "legion_from"}


def keep_known_values(conn, snap: dict, unknown: set[str]) -> None:
    """Fields of a board that did not answer: keep what an earlier run of the same day stored."""
    if not unknown:
        return
    row = conn.execute("SELECT * FROM snapshots WHERE character = ? COLLATE NOCASE AND snapshot_date = ?",
                       (snap["character"], snap["snapshot_date"])).fetchone()
    for k in unknown if row is not None else ():
        snap[k] = row[k]


def is_new_data(conn, snap: dict, unknown: set[str] = frozenset()) -> bool:
    """Does this snapshot differ from the character's latest stored one (any earlier or same day)?

    `unknown`: fields of boards that did not answer this time. They say nothing about Nexon having
    refreshed, so they are left out (a failed call must not look like a change and store a "0 EXP" day).

    Nexon refreshes its rankings about once a day, at a time that varies. The tracker runs several times
    a day; a run whose data is identical to what is already stored has nothing new to say.
    """
    row = conn.execute("SELECT * FROM snapshots WHERE character = ? COLLATE NOCASE "
                       "ORDER BY snapshot_date DESC LIMIT 1", (snap["character"],)).fetchone()
    if row is None:
        return True
    stored = dict(zip(row.keys(), row))
    for k, v in snap.items():
        if k in IGNORED_IN_COMPARISON or k in unknown or k not in stored:
            continue
        if k in LEGION_FIELDS and v is None and stored.get("legion_from"):
            continue                              # Legion shared from another character of the account
        if v != stored[k] and not (isinstance(v, float) and stored[k] is not None and abs(v - stored[k]) < 1e-9):
            return True
    return False


def collect(db_path=db.DEFAULT_DB, config_path=CONFIG) -> list[dict]:
    """Collect every configured character and store the day's snapshot (one row per day).

    Several runs a day: each one replaces the day's row, so the last run of the day is kept. When no
    tracked character changed since the latest stored snapshot (Nexon has not refreshed its rankings
    yet), nothing is written: no row copied from yesterday, no commit. Every returned snapshot has
    "stored": True/False.
    """
    now = datetime.now(timezone.utc)
    conn = db.connect(db_path)
    results, clients = [], {}
    fetched: list[tuple[NexonClient, str, dict, set[str]]] = []

    for char in load_config(config_path):
        name, region = char["name"], char.get("region", "eu").lower()
        client = clients.setdefault(region, NexonClient(region=region))
        log.info("→ %s (%s)", name, region.upper())
        failed: list[str] = []
        try:
            responses = fetch_responses(client, name, failed)
            snap = build_snapshot(name, responses, now)
        except NexonError as exc:
            log.error("  ✗ %s", exc)
            continue
        fetched.append((client, region, snap, {f for b in failed for f in BOARD_FIELDS[b]}))
        log.info("  ✓ Lv.%s (%s) · %s · %s · rank #%s",
                 snap["level"], "MAX" if snap["exp_pct"] is None else f"{snap['exp_pct']:.2f} %", snap["job"],
                 world_name(snap["world_id"]), snap["rank_overall"])

    # One changed character is enough: Nexon refreshed, so store everyone (dormant characters included)
    fresh = any(is_new_data(conn, snap, unknown) for _, _, snap, unknown in fetched)
    if fetched and not fresh:
        log.info("Nexon rankings unchanged since the last stored snapshot: nothing stored.")
    for client, region, snap, unknown in fetched:
        keep_known_values(conn, snap, unknown)
        snap["stored"] = fresh
        results.append(snap)
        if not fresh:
            continue
        db.upsert_character(conn, snap["character"], region, snap["world_id"],
                            world_name(snap["world_id"]), snap["job"], snap["img_url"],
                            snap["snapshot_date"])
        db.upsert_snapshot(conn, snap)
        db.replace_neighbours(conn, snap["snapshot_date"], snap["character"], fetch_neighbours(client, snap))
    if fresh:
        log.info("Stored as the snapshot of %s.", fetched[0][2]["snapshot_date"])

    shared = share_legion(conn, load_config(config_path))
    if shared:
        log.info("Legion shared across the account: %s snapshot(s) filled", shared)
    conn.commit()
    conn.close()
    return results
