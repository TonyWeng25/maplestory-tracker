# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Discord newspaper through a channel webhook: The Maple Daily every morning, The Maple Weekly on Thursdays
(contents: journal.py, pictures: frontpage.py).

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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import db, export, journal

log = logging.getLogger("tracker")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "notified.json"
TZ = "Europe/Paris"
RECAP_FROM_HOUR = 9          # the recap is planned at 10:00: an earlier start is a mistake, not a delay
KEEP_DAYS = 120
WEBHOOK_RE = re.compile(r"\Ahttps://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+\Z")


# ---------------------------------------------------------------- sending
class Webhook:
    """Posts messages; every failure is reported without the URL."""

    def __init__(self, url: str, session=None, sleep=time.sleep):
        if not WEBHOOK_RE.match(url):
            raise ValueError("DISCORD_WEBHOOK_URL is not a Discord webhook address "
                             "(https://discord.com/api/webhooks/…)")
        self._url, self._http, self._sleep = url, session or requests.Session(), sleep

    def send(self, embeds: list[dict], files: list[tuple] = ()) -> bool:
        """`files`: (name, content, description) of the pictures. One used by an embed (attachment://name) shows
        there, the others show above the embeds."""
        body = {"username": "Maple Tracker", "embeds": embeds[:10],
                "allowed_mentions": {"parse": []}}               # a name can never ping anyone
        if journal.site():
            body["avatar_url"] = journal.site("assets/apple-touch-icon.png")
        if files:
            body["attachments"] = [{"id": i, "filename": n, "description": alt} for i, (n, _, alt) in enumerate(files)]
            what = {"data": {"payload_json": json.dumps(body)},
                    "files": {f"files[{i}]": (n, content, "image/png") for i, (n, content, _) in enumerate(files)}}
        else:
            what = {"json": body}
        for attempt in range(3):
            try:
                r = self._http.post(self._url, **what, params={"wait": "true"}, timeout=60, allow_redirects=False)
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


# ---------------------------------------------------------------- printing
def print_edition(edition: dict, chars: list[dict], sprites: dict[int, object]) -> tuple[list[dict], list[tuple]]:
    """(embeds, files) of an edition. The pictures are a plus: without them, the same news go out as text."""
    page, files = edition["page"], []
    embeds = [dict(e) for e in edition["embeds"]]
    try:
        from . import frontpage                                  # Pillow is only needed here
        if page:
            files.append(("front.png", frontpage.png(frontpage.render(page, sprites.get(edition["hero"]))), edition["alt"]))
        for e in embeds:
            i = e.pop("who", None)
            if i is None:
                continue
            im = frontpage.portrait(sprites.get(i), journal.PALETTE[i][0], 256, "#25272d")
            files.append((f"c{i}.png", frontpage.png(im), chars[i]["name"]))
            e["thumbnail"] = {"url": f"attachment://c{i}.png"}
    except Exception as exc:
        log.warning("Pictures not drawn (%s): text only.", type(exc).__name__)
        files = []
        for e in embeds:
            e.pop("who", None)
            e.pop("thumbnail", None)
        if page:
            embeds.insert(0, journal.embed(f"{page['title']} · {page['right']}", page["accent"],
                                           f"**{journal.md(page['headline'])}**\n{journal.md(page['text'])}\n"
                                           + " · ".join(f"{label}: **{value}**" for value, label in page["numbers"])))
    return embeds[:10], files


def fetch_sprites(chars: list[dict]) -> dict[int, object]:
    try:
        from . import frontpage
        return {i: im for i, c in enumerate(chars) if (im := frontpage.fetch_sprite(c["img_url"]))}
    except ImportError:
        return {}


# ---------------------------------------------------------------- command
def run(what: str, db_path=db.DEFAULT_DB, force=False, url: str | None = None, state_path: Path = STATE,
        now: datetime | None = None, hook=None, fetch=None) -> int:
    """what = "recap" (10:00 in Paris: the daily, plus the weekly on Thursdays) or "test"."""
    now = now or datetime.now(timezone.utc)
    url = (os.environ.get("DISCORD_WEBHOOK_URL", "") if url is None else url).strip()
    if hook is None:
        if not url:
            log.info("DISCORD_WEBHOOK_URL is not set: the Discord newspaper is off.")
            return 0
        try:
            hook = Webhook(url)
        except ValueError as exc:
            log.error("%s", exc)
            return 1
    if what == "test":
        ok = hook.send([journal.embed("✅ Maple Tracker is connected", "#16a34a",
                                      "The Maple Daily comes out every morning at 10:00, The Maple Weekly on Thursdays.",
                                      url=journal.site())])
        log.info("Test message sent." if ok else "Test message not sent.")
        return 0 if ok else 1

    local = now.astimezone(ZoneInfo(TZ))
    if local.hour < RECAP_FROM_HOUR and not force:
        log.info("%s in Paris: too early for the recap.", f"{local:%H:%M}")
        return 0
    state = load_state(state_path)
    wanted = lambda key: force or key not in state               # noqa: E731
    yesterday, this_week = local.date() - timedelta(days=1), db.week_start(local.date())
    week = (this_week - timedelta(days=7)).isoformat()
    todo = [f"daily:{yesterday}"] if wanted(f"daily:{yesterday}") else []
    # Thursday, or up to Saturday if Thursday's run never happened (only once the alerts are in use)
    if (local.date() == this_week or state) and (local.date() - this_week).days <= 2 and wanted(f"weekly:{week}"):
        todo.append(f"weekly:{week}")
    sent = failed = 0
    if todo:
        dash, peers = export.build_dashboard(db_path), export.load_frames(db_path)["peers"]
        chars = dash["characters"][:journal.MAX_CHARS]
        sprites = fetch_sprites(chars) if fetch is None else fetch(chars)
    for key in todo:
        kind, d = key.split(":")
        edition = (journal.daily if kind == "daily" else journal.weekly)(dash, peers, d)
        if edition is None:
            continue
        if hook.send(*print_edition(edition, chars, sprites)):
            state[key] = now.isoformat(timespec="seconds")
            save_state(state, state_path, now)                   # after each message: a later failure repeats nothing
            sent += 1
        else:
            failed += 1
    log.info("Discord: %s sent, %s failed%s.", sent, failed, "" if sent or failed else " (nothing new)")
    return 1 if failed else 0
