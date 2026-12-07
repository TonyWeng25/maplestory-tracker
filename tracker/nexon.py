# Maple Tracker — © 2026 TonyWeng25. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Client for Nexon's public GMS ranking API (the one behind nexon.com/maplestory/rankings).

Undocumented, no key, no CORS (call it server-side: Python, GitHub Actions).
Verified on 2026-12-06:

    GET https://www.nexon.com/api/maplestory/ranking/v1/no-auth/{region}/{board}
        ?id=...&reboot_index=...&page_index=<start rank>[&character_name=<IGN>]

    -> {"totalCount": N, "pageIndex": ..., "ranks": [{
          "characterName", "exp", "gap", "level", "rank", "worldID",
          "characterImgURL", "jobName", "legionLevel", "raidPower", "tierID", "starSum"}]}

`page_index` is a *start rank*, not a page number: page_index=491 returns ranks 491-500.
Every call returns 10 rows, so any slice of a leaderboard costs one request.

Meaning of fields per board:

    board        id           reboot_index  rank            gap                 extra
    overall      legendary    0 (all)       region rank     rank change (<0 = up)        level/exp/job/world/img
    overall      weekly       0             weekly rank     EXP gained (week)
    overall      monthly      0             monthly rank    EXP gained (month)
    world        <worldID>    -             world rank      rank change
    job          <jobName>    0             class rank      rank change
    job          <jobName>    1 / 2         class rank in Heroic / Interactive worlds (EU: Solis / Luna)
    legion       <worldID>    -             legion rank     -                   legionLevel, raidPower
    achievement  -            0             achiev. rank    rank change         starSum (score), tierID
    fame         weekly       0             fame rank       -                   exp = fame value
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import requests

BASE_URL = "https://www.nexon.com/api/maplestory/ranking/v1/no-auth"
PAGE_SIZE = 10
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 maple-tracker/2.0"
    ),
    "Accept": "application/json",
    "Referer": "https://www.nexon.com/maplestory/rankings",
}

def world_name(world_id: int | None) -> str | None:
    if world_id is None:
        return None
    return WORLDS.get(int(world_id), f"World {world_id}")


# Known GMS worlds (worldID -> name). Unknown IDs fall back to "World <id>".
WORLDS = {1: "Bera", 19: "Scania", 45: "Kronos", 70: "Hyperion", 30: "Luna", 46: "Solis"}
REGION_WORLDS = {"eu": [30, 46], "na": [1, 19, 45, 70]}
# World type, as the job board filters it: reboot_index 1 = Heroic worlds, 2 = Interactive worlds.
# EU has exactly one world of each type, so "class rank in Solis" = class rank among Heroic worlds.
HEROIC_WORLDS = {45, 46, 70}


def world_type_index(world_id: int | None) -> int | None:
    if world_id is None:
        return None
    return 1 if int(world_id) in HEROIC_WORLDS else 2


def world_scope_label(region: str, world_id: int | None) -> str | None:
    """Label of the class-in-world leaderboard: the world itself in EU, the world type in NA."""
    if world_id is None:
        return None
    if region == "eu":
        return world_name(world_id)
    return "Heroic worlds" if int(world_id) in HEROIC_WORLDS else "Interactive worlds"

# Final (4th job / main) class names as listed by /ranking/v1/no-auth/jobs.
# Intermediate job names (Assassin, Hermit, Page...) are left out: no Lv 260+ character has them.
FINAL_JOBS = [
    "Hoyoung", "Lara", "Ren",
    "Blaze Wizard", "Dawn Warrior", "Mihile", "Night Walker", "Thunder Breaker", "Wind Archer",
    "Demon Avenger", "Demon Slayer", "Lethe",
    "Arch Mage (F/P)", "Arch Mage (I/L)", "Bishop", "Blade Master", "Bow Master", "Buccaneer",
    "Cannon Master", "Corsair", "Dark Knight", "Hero", "Marksman", "Night Lord", "Paladin",
    "Pathfinder", "Shadower",
    "Adele", "Ark", "Illium", "Khali", "Kinesis",
    "Aran", "Evan", "Luminous", "Mercedes", "Phantom", "Shade",
    "Lynn", "Mo Xuan",
    "Angelic Buster", "Cadena", "Kain", "Kaiser",
    "Battle Mage", "Blaster", "Mechanic", "Wild Hunter", "Xenon",
    "Hayato", "Kanna", "Erel Light", "Sia Astelle", "Zero",
]


class NexonError(RuntimeError):
    pass


@dataclass
class NexonClient:
    region: str = "eu"
    delay: float = 0.6          # seconds between calls — stay far below Nexon's rate limit
    retries: int = 4
    backoff: float = 2.0        # first wait after a refused call; doubles each retry
    timeout: float = 20.0
    calls: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def _get(self, board: str, params: dict) -> dict:
        url = f"{BASE_URL}/{self.region}/{board}"
        last = None
        for attempt in range(1, self.retries + 1):
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
                self.calls += 1
                if r.status_code == 200:
                    time.sleep(self.delay)
                    return r.json()
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code in (403, 429, 500, 502, 503, 504):
                    # Rate limited (observed after ~600 fast calls): back off hard, up to ~2 min
                    time.sleep(min(120, self.backoff * 2 ** (attempt - 1)))
                    continue
                break                                       # 404 etc.: no point retrying
            except requests.RequestException as exc:
                last = repr(exc)
                time.sleep(min(120, self.backoff * 2 ** (attempt - 1)))
        raise NexonError(f"{board} {params} -> {last}")

    def search(self, board: str, name: str, **params) -> dict | None:
        """Return the ranking row of `name` on a board, or None if absent."""
        q = {"page_index": 1, "character_name": name, **params}
        data = self._get(board, q)
        for row in data.get("ranks") or []:
            if str(row.get("characterName", "")).lower() == name.lower():
                return row
        return None

    def slice(self, board: str, start_rank: int, **params) -> tuple[int, list[dict]]:
        """Ranks start_rank .. start_rank+9 of a leaderboard -> (totalCount, rows)."""
        data = self._get(board, {"page_index": max(1, int(start_rank)), **params})
        return int(data.get("totalCount") or 0), list(data.get("ranks") or [])

    # ---- one method per board -------------------------------------------------
    def overall(self, name, period="legendary", reboot_index=0):
        return self.search("overall", name, id=period, reboot_index=reboot_index)

    def world(self, name, world_id):
        return self.search("world", name, id=world_id)

    def job(self, name, job_name, reboot_index=0):
        return self.search("job", name, id=job_name, reboot_index=reboot_index)

    def legion(self, name, world_id):
        return self.search("legion", name, id=world_id)

    def achievement(self, name):
        return self.search("achievement", name, reboot_index=0)

    def fame(self, name):
        return self.search("fame", name, id="weekly", reboot_index=0)
