"""Client for Nexon's public GMS ranking API (the one behind nexon.com/maplestory/rankings).

Undocumented, no key, no CORS (so it must be called server-side: Python, GitHub Actions).
Verified on 2026-12-04:

    GET https://www.nexon.com/api/maplestory/ranking/v1/no-auth/{region}/{board}
        ?id=...&reboot_index=...&page_index=1&character_name=<IGN>

    -> {"totalCount": 1, "pageIndex": 1, "ranks": [{
          "characterName", "exp", "gap", "level", "rank", "worldID",
          "characterImgURL", "jobName", "legionLevel", "raidPower", "tierID", "starSum"}]}

Meaning of fields depends on the board:

    board        id           reboot_index  rank            gap                 extra
    overall      legendary    0 (all)       region rank     rank change         level/exp/job/world/img
    overall      weekly       0             weekly rank     EXP gained (week)
    overall      monthly      0             monthly rank    EXP gained (month)
    world        <worldID>    -             world rank      rank change
    job          <jobName>    0             class rank      rank change
    legion       <worldID>    -             legion rank     -                   legionLevel, raidPower
    achievement  -            0             achiev. rank    rank change         starSum (score), tierID
    fame         weekly       0             fame rank       -                   exp = fame value
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import requests

BASE_URL = "https://www.nexon.com/api/maplestory/ranking/v1/no-auth"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 maple-tracker/1.0"
    ),
    "Accept": "application/json",
    "Referer": "https://www.nexon.com/maplestory/rankings",
}

# Known GMS worlds (worldID -> name). Unknown IDs fall back to "World <id>".
WORLDS = {
    1: "Bera",
    19: "Scania",
    45: "Kronos",
    70: "Hyperion",
    30: "Luna",
    46: "Solis",
}


def world_name(world_id: int | None) -> str | None:
    if world_id is None:
        return None
    return WORLDS.get(int(world_id), f"World {world_id}")


class NexonError(RuntimeError):
    pass


@dataclass
class NexonClient:
    region: str = "eu"
    delay: float = 0.6          # seconds between calls — stay far below Nexon's rate limit
    retries: int = 4
    timeout: float = 20.0

    def __post_init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def _get(self, board: str, params: dict) -> dict:
        url = f"{BASE_URL}/{self.region}/{board}"
        last = None
        for attempt in range(1, self.retries + 1):
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
                if r.status_code == 200:
                    time.sleep(self.delay)
                    return r.json()
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code in (403, 429, 500, 502, 503, 504):
                    time.sleep(self.delay * 4 * attempt)   # back off and retry
                    continue
                break                                       # 404 etc.: no point retrying
            except requests.RequestException as exc:
                last = repr(exc)
                time.sleep(self.delay * 4 * attempt)
        raise NexonError(f"{board} {params} -> {last}")

    def search(self, board: str, name: str, **params) -> dict | None:
        """Return the ranking row of `name` on a board, or None if absent."""
        q = {"page_index": 1, "character_name": name, **params}
        data = self._get(board, q)
        for row in data.get("ranks") or []:
            if str(row.get("characterName", "")).lower() == name.lower():
                return row
        return None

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
