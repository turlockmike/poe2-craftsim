"""Zero-dependency live PoE 2 exchange price fetcher from poe.ninja."""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from typing import Any

NINJA_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
CRAFT_TYPES = [
    "Currency",
    "Expedition",  # PoE 2 1.0 Resistance Fluxes (Blazing/Chilling/Crackling/Void Flux)
    "Forgemarks",  # PoE 2 1.0 Forgemarks & Bloodvials
    "Abyss",       # Abyssal bones
    "Ritual",      # Omens
    "Breach",      # Catalysts
    "Essences",    # Essences (incl. 1.0.1 Sanguar Essences)
    "Verisium",    # Verisium Alloys & Upgrades
    "Delirium",    # Liquid emotions
    "Runes",
    "Idols",       # Socketable Idols (incl. 1.0.1 Bat Idol)
    "SoulCores",
]
HEADERS = {"User-Agent": "poe2-craftsim/0.1 (+https://github.com/turlockmike/poe2-craftsim)"}


def _get_overview(league: str, kind: str, timeout: int = 20) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"league": league, "type": kind})
    req = urllib.request.Request(f"{NINJA_URL}?{qs}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_ninja_prices(
    league: str,
    types: list[str] | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch live PoE 2 currency/omen/bone/catalyst/essence prices in exalted orbs."""
    cats = types if types is not None else CRAFT_TYPES
    core = _get_overview(league, "Currency", timeout=timeout)
    rates = core["core"]["rates"]
    ex_per_div = float(rates["exalted"])
    chaos_per_div = float(rates["chaos"])

    out: dict[str, Any] = {
        "_league": league,
        "_rates": rates,
        "Exalted Orb": 1.0,
        "Divine Orb": round(ex_per_div, 2),
        "Chaos Orb": round(ex_per_div / chaos_per_div, 2) if chaos_per_div else 1.0,
    }

    for kind in cats:
        try:
            j = core if kind == "Currency" else _get_overview(league, kind, timeout=timeout)
            ex = float(j["core"]["rates"]["exalted"])
            names = {i["id"]: i["name"] for i in j.get("items", [])}
            for ln in j.get("lines", []):
                name = names.get(ln["id"], ln["id"])
                out[name] = round(float(ln["primaryValue"]) * ex, 2)
        except Exception as e:
            print(f"[warn] failed to fetch poe.ninja category {kind!r}: {e}", file=sys.stderr)

    # Ensure core anchors stay exact
    out["Exalted Orb"] = 1.0
    out["Divine Orb"] = round(ex_per_div, 2)
    return out
