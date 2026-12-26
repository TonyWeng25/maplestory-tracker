# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Discord alerts through a channel webhook: level-ups, rivals overtaken, daily and weekly recaps.

The webhook URL is a secret: whoever has it can post in the channel. It is read from the environment variable
DISCORD_WEBHOOK_URL (a GitHub Actions secret), and never written to a file, a log or an error message.
What was already sent is remembered in data/notified.json, so a workflow that runs again never repeats itself.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import db, export
from .collector import snapshot_day

log = logging.getLogger("tracker")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "notified.json"
TZ = "Europe/Paris"
RECAP_FROM_HOUR = 9          # the recap is planned at 10:00: an earlier start is a mistake, not a delay
EVENT_DAYS = 2               # older events are not announced (first use, or after an interruption)
KEEP_DAYS = 120
WEBHOOK_RE = re.compile(r"\Ahttps://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+\Z")
ORANGE, GREEN, VIOLET, RED = 0xFF6B35, 0x16A34A, 0x8B6CFF, 0xE5484D


# ---------------------------------------------------------------- sending
class Webhook:
    """Posts messages; every failure is reported without the URL."""

    def __init__(self, url: str, session=None, sleep=time.sleep):
        if not WEBHOOK_RE.match(url):
            raise ValueError("DISCORD_WEBHOOK_URL is not a Discord webhook address "
                             "(https://discord.com/api/webhooks/…)")
        self._url, self._http, self._sleep = url, session or requests.Session(), sleep

    def send(self, embeds: list[dict]) -> bool:
        body = {"username": "Maple Tracker", "embeds": embeds[:10],
                "allowed_mentions": {"parse": []}}               # a name can never ping anyone
        for attempt in range(3):
            try:
                r = self._http.post(self._url, json=body, params={"wait": "true"}, timeout=20, allow_redirects=False)
            except requests.RequestException as exc:             # its text holds the URL: only keep the type
                log.warning("Discord: %s (try %s of 3)", type(exc).__name__, attempt + 1)
                self._sleep(2 * (attempt + 1))
                continue
            if r.status_code in (200, 204):
                return True
            if r.status_code == 429 or r.status_code >= 500:
                try:
                    wait = float(r.json().get("retry_after", 2))
                except (ValueError, TypeError, AttributeError):
                    wait = 2.0
                log.warning("Discord: HTTP %s (try %s of 3)", r.status_code, attempt + 1)
                self._sleep(min(30.0, max(1.0, wait)))
                continue
            hint = " (webhook deleted or wrong address: create a new one and update the secret)" \
                if r.status_code in (401, 403, 404) else ""
            log.error("Discord refused the message: HTTP %s%s", r.status_code, hint)
            return False
        return False


def load_state(path: Path = STATE) -> dict[str, str]:
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict[str, str], path: Path = STATE, now: datetime | None = None) -> None:
    limit = ((now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)).isoformat()
    kept = {k: v for k, v in sorted(state.items()) if v >= limit}
    Path(path).write_text(json.dumps(kept, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- formatting
def big(n) -> str:
    if n is None:
        return "—"
    for div, unit in ((1e15, "Q"), (1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= div:
            return f"{n / div:.2f} {unit}"
    return f"{n:.0f}"


def md(text) -> str:
    """Text from the game shown as is: no Discord formatting, link or mention."""
    return re.sub(r"([\\*_~`|>\[\]()#@:<-])", r"\\\1", str(text or ""))


def day(d: str, year=False, weekday=False) -> str:
    x = date.fromisoformat(d)
    return f"{x:%A} " * weekday + f"{x.day} {x:%B}" + f" {x.year}" * year


def change(now, before) -> str:
    if now is None or not before:
        return ""
    p = (now - before) / abs(before) * 100
    return f" ({'+' if p >= 0 else '−'}{abs(p):.0f}%)" if abs(p) < 1000 else ""


def moves(now, before) -> str:
    return "" if now is None or before is None or now == before else f" {'▲' if now < before else '▼'}{abs(now - before)}"


def level(h: dict) -> str:
    return f"Lv {h['lvl']}" + (f" · {h['pct']:.2f}%" if h.get("pct") is not None else "")


def site(query: str = "") -> str | None:
    owner, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    return f"https://{owner.lower()}.github.io/{repo}/{query}" if repo else None


def embed(title, color, description=None, fields=None, url=None, thumb=None, footer=None) -> dict:
    e = {"title": title[:256], "color": color}
    if description:
        e["description"] = description[:2000]
    if fields:
        e["fields"] = [{"name": n[:256], "value": (v or "—")[:300], "inline": False} for n, v in fields[:10]]
    if url:
        e["url"] = url
    if thumb:
        e["thumbnail"] = {"url": thumb}
    if footer:
        e["footer"] = {"text": footer}
    return e


# ---------------------------------------------------------------- events: level-ups and rivals
def crossings(char: dict, peers) -> dict | None:
    """Players of the character's class and world it overtook, or who overtook it, between its last two
    captures: the sign of the EXP gap changed. None when there is nothing to compare."""
    mine = {h["d"]: h["total"] for h in char["history"]}
    world = char["latest"].get("world_id")
    p = peers[(peers.job == char["job"]) & (peers.region == char["region"])
              & (peers.name.str.lower() != char["name"].lower())]
    if world is not None:
        p = p[p.world_id == int(world)]
    dates = [d for d in sorted(p.snapshot_date.unique()) if d in mine][-2:]
    if len(dates) < 2 or (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days > 3:
        return None
    a, b = (p[p.snapshot_date == d].set_index("name").total_exp.astype("int64").to_dict() for d in dates)
    gaps = [(n, a[n] - mine[dates[0]], b[n] - mine[dates[1]]) for n in a if n in b]
    return {"date": dates[1],
            "passed": [n for n, x, y in sorted(gaps, key=lambda g: -g[2]) if x > 0 > y],
            "passed_by": [n for n, x, y in sorted(gaps, key=lambda g: g[2]) if x < 0 < y]}


def events(dash: dict, peers, today: date, seen=()) -> list[tuple[list[str], dict]]:
    """(keys, embed) of every recent level-up and overtaking whose key is not in `seen`."""
    out, since = [], (today - timedelta(days=EVENT_DAYS)).isoformat()
    for c in dash["characters"]:
        link = site(f"?view=characters&c={c['name']}")
        for u in c["level_ups"]:
            if u["date"] >= since and f"level:{c['name']}:{u['level']}" not in seen:
                nxt = c["eta"]["next_level"]
                eta = f"\nNext: Lv {nxt['target']} around {day(nxt['date'], year=True)}" \
                    if nxt.get("date") and nxt["target"] == u["level"] + 1 else ""
                out.append(([f"level:{c['name']}:{u['level']}"], embed(
                    f"⬆️ {md(c['name'])} reached level {u['level']}!", ORANGE,
                    f"{md(c['job'])} · {md(c['world_name'])}{eta}", url=link, thumb=c["img_url"])))
        x = crossings(c, peers)
        if not x or x["date"] < since:
            continue
        rank = next((h["r_job_world"] for h in c["history"] if h["d"] == x["date"]), None)
        where = f"\nNow #{rank} in the {md(c['world_scope'])} {md(c['job'])} ranking" if rank else ""
        for kind, title, color in (("passed", "overtook", GREEN), ("passed_by", "was overtaken by", RED)):
            names = [n for n in x[kind] if f"{kind}:{c['name']}:{n}:{x['date']}" not in seen]
            if names:
                shown = ", ".join(f"**{md(n)}**" for n in names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
                n = f"{len(names)} rival" + "s" * (len(names) > 1)
                out.append(([f"{kind}:{c['name']}:{r}:{x['date']}" for r in names], embed(
                    f"{'⚔️' if kind == 'passed' else '🛡️'} {md(c['name'])} {title} {n}", color, shown + where,
                    url=site(f"?view=characters&c={c['name']}&page=rivals"))))
    return out


# ---------------------------------------------------------------- recaps
def _at(c, d):
    """Last snapshot on or before day d."""
    return next((h for h in reversed(c["history"]) if h["d"] <= d), None)


def daily_recap(dash: dict, d: str) -> dict:
    fields, total, before, missing = [], 0, 0, []
    for c in dash["characters"]:
        now = next((h for h in c["history"] if h["d"] == d), None)
        if now is None:
            missing.append(md(c["name"]))
            continue
        prev = _at(c, (date.fromisoformat(d) - timedelta(days=1)).isoformat())
        gained = now["total"] - prev["total"] if prev else None
        days = (date.fromisoformat(d) - date.fromisoformat(prev["d"])).days if prev else 0
        total += gained or 0
        before += (prev or {}).get("gained") or 0
        line = "first snapshot" if prev is None else "no EXP gained" if gained == 0 else f"**+{big(gained)} EXP**"
        line += f" (over {days} days)" if days > 1 else ""
        if now["r_job"]:
            line += f"\n#{now['r_job']}{moves(now['r_job'], prev and prev['r_job'])} {md(c['job'])}"
        ups = [str(u["level"]) for u in c["level_ups"] if u["date"] == d]
        nxt = c["eta"]["next_level"]
        if ups:
            line += f" · ⬆️ reached Lv {', '.join(ups)}"
        elif nxt.get("date") and c["history"][-1]["d"] == d:
            line += f" · Lv {nxt['target']} ≈ {day(nxt['date'], year=nxt['date'][:4] != d[:4])}"
        fields.append((f"{md(c['name'])} · {level(now)}", line))
    if not fields:
        return embed(f"⚠️ No snapshot for {day(d, weekday=True)}", RED,
                     "The tracker recorded nothing that day: check the *Daily snapshot* runs in the Actions tab.")
    text = f"**{big(total)} EXP** on the account{change(total, before)}"
    if missing:
        text += f"\nNo snapshot: {', '.join(missing)}"
    return embed(f"☀️ Daily recap · {day(d, weekday=True)}", ORANGE, text, fields, url=site(),
                 footer="Change compared with the day before")


def weekly_recap(dash: dict, ws: str) -> dict | None:
    """The GMS week starting on Thursday `ws`, from snapshot to snapshot (same rules as the Recap tab)."""
    start = date.fromisoformat(ws)
    we, prev_end = (start + timedelta(days=6)).isoformat(), (start - timedelta(days=1)).isoformat()
    prev_start = (start - timedelta(days=8)).isoformat()
    fields, total, before, comparable, lvls, best = [], 0, 0, True, 0, None
    raiders, scores = 0, []
    for c in dash["characters"]:
        inside = [h for h in c["history"] if ws <= h["d"] <= we]
        if not inside:
            continue
        first, last = _at(c, prev_end) or inside[0], inside[-1]
        exp = last["total"] - first["total"]
        p0 = _at(c, prev_start)
        prev_exp = first["total"] - p0["total"] if p0 and first["d"] < ws else None
        comparable &= prev_exp is not None
        total, before, lvls = total + exp, before + (prev_exp or 0), lvls + last["lvl"] - first["lvl"]
        for h in inside:
            if h["d"] > first["d"] and h["gained"] and (best is None or h["gained"] > best[1]):
                best = (c["name"], h["gained"], h["d"])
        line = f"**+{big(exp)} EXP**{change(exp, prev_exp)}"
        if last["r_job"]:
            line += f"\n#{last['r_job']}{moves(last['r_job'], first['r_job'])} {md(c['job'])}"
        if not c.get("culvert_ignored"):
            raiders += 1
            by_week = {w["week_start"]: w["culvert"] for w in c["weekly"] if w["culvert"] is not None}
            score = by_week.get(ws)
            if score is not None:
                scores.append(score)
            line += " · Culvert " + (f"{score:,}{change(score, by_week.get((start - timedelta(days=7)).isoformat()))}"
                                     if score is not None else "not entered")
        up = f"Lv {first['lvl']} → {level(last)}" if last["lvl"] > first["lvl"] else level(last)
        fields.append((f"{md(c['name'])} · {up}", line))
    if not fields:
        return None
    text = f"**{big(total)} EXP** on the account{change(total, before) if comparable else ''}" \
           f"\nLevels gained: **{lvls}**"
    if raiders:
        text += f" · Culvert: **{sum(scores):,}** ({len(scores)} of {raiders} entered)"
    if best:
        text += f"\nBest day: **{md(best[0])}**, {big(best[1])} EXP on {day(best[2], weekday=True)}"
    return embed(f"📅 Weekly recap · {start.day if ws[:7] == we[:7] else day(ws)} – {day(we)}", VIOLET, text, fields,
                 url=site(f"?view=recap&w={ws}"), footer="Change compared with the week before")


# ---------------------------------------------------------------- command
def run(what: str, db_path=db.DEFAULT_DB, force=False, url: str | None = None, state_path: Path = STATE,
        now: datetime | None = None, hook=None) -> int:
    """what = "events" (after a snapshot), "recap" (10:00 in Paris: daily, plus weekly on Thursdays) or "test"."""
    now = now or datetime.now(timezone.utc)
    url = (os.environ.get("DISCORD_WEBHOOK_URL", "") if url is None else url).strip()
    if hook is None:
        if not url:
            log.info("DISCORD_WEBHOOK_URL is not set: Discord alerts are off.")
            return 0
        try:
            hook = Webhook(url)
        except ValueError as exc:
            log.error("%s", exc)
            return 1
    if what == "test":
        ok = hook.send([embed("✅ Maple Tracker is connected", GREEN,
                              "Level-ups, rivals and recaps will be posted here.", url=site())])
        log.info("Test message sent." if ok else "Test message not sent.")
        return 0 if ok else 1

    dash = export.build_dashboard(db_path)
    state, sent, failed = load_state(state_path), 0, 0
    todo: list[tuple[list[str], dict]] = []
    if what == "events":
        todo = events(dash, export.load_frames(db_path)["peers"], snapshot_day(now),
                      () if force else state)
    else:
        local = now.astimezone(ZoneInfo(TZ))
        if local.hour < RECAP_FROM_HOUR and not force:
            log.info("%s in Paris: too early for the recap.", f"{local:%H:%M}")
            return 0
        yesterday = local.date() - timedelta(days=1)
        todo.append(([f"daily:{yesterday}"], daily_recap(dash, yesterday.isoformat())))
        this_week = db.week_start(local.date())
        # Thursday, or later in the week if Thursday's run never happened (only once the alerts are in use)
        if local.date() == this_week or state:
            ws = (this_week - timedelta(days=7)).isoformat()
            weekly = weekly_recap(dash, ws)
            if weekly and (local.date() - this_week).days <= 2:
                todo.append(([f"weekly:{ws}"], weekly))

    todo = [(keys, e) for keys, e in todo if force or any(k not in state for k in keys)]
    for i in range(0, len(todo), 5):
        batch = todo[i:i + 5]
        if hook.send([e for _, e in batch]):
            state.update({k: now.isoformat(timespec="seconds") for keys, _ in batch for k in keys})
            save_state(state, state_path, now)               # after each message: a later failure repeats nothing
            sent += len(batch)
        else:
            failed += len(batch)
    log.info("Discord: %s sent, %s failed%s.", sent, failed, "" if sent or failed else " (nothing new)")
    return 1 if failed else 0
