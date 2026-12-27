"""Craft of Exile 2 (CoE2) upstream multi-slot data fetcher and pool ingester.

Ported from poe2-crafting-calculator's CoE2 data layer into pure Python stdlib.
Allows refreshing mod weights, tiers, tags, and bases for ANY PoE 2 item slot
(rings, amulets, belts, wands, bows, gloves, body armour, jewels, focuses, etc.)
directly into poe2-craftsim's native `*_pool.json` format.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any

COE2_DATA_URL = "https://www.craftofexile.com/json/poe2/main/poec_data.json"
COE2_PRICES_URL = "https://www.craftofexile.com/json/poe2/prices/poec_prices.json"
HEADERS = {"User-Agent": "poe2-craftsim/0.2 (+https://github.com/turlockmike/poe2-craftsim)"}


def strip_js_wrapper(text: str, wrapper: str) -> str:
    """Strip CoE2's JS variable assignment wrapper (e.g. `poecd=...;`)."""
    t = text.lstrip()
    if t.startswith(wrapper):
        t = t[len(wrapper):]
    t = t.rstrip()
    if t.endswith(";"):
        t = t[:-1]
    return t


def parse_coe2_json(text: str, wrapper: str = "poecd=") -> dict[str, Any]:
    return json.loads(strip_js_wrapper(text, wrapper))


def fetch_coe2_data(out_path: str, url: str = COE2_DATA_URL, timeout: int = 30) -> dict[str, Any]:
    """Download Craft of Exile 2's `poec_data.json`, unwrap it, and save clean JSON."""
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw_text = resp.read().decode("utf-8", errors="replace")
    parsed = parse_coe2_json(raw_text, "poecd=")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(parsed, f)
    return parsed


def load_coe2_file(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        txt = f.read()
    return parse_coe2_json(txt, "poecd=")


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "mod"


def _parse_roll_bounds(nvalues_raw: Any) -> tuple[int, int]:
    """Extract representative integer (lo, hi) from CoE2's `nvalues` JSON string."""
    if isinstance(nvalues_raw, str):
        try:
            vals = json.loads(nvalues_raw)
        except Exception:
            return (1, 1)
    else:
        vals = nvalues_raw
    if not isinstance(vals, list) or not vals:
        return (1, 1)
    # Single stat: [[lo, hi]] or [lo, hi]; two-part flat dmg: [[lo1, hi1], [lo2, hi2]]
    if isinstance(vals[0], list):
        if len(vals) >= 2 and all(isinstance(v, list) and len(v) >= 2 for v in vals[:2]):
            lo = int(round((float(vals[0][0]) + float(vals[1][0])) / 2.0))
            hi = int(round((float(vals[0][1]) + float(vals[1][1])) / 2.0))
            return (min(lo, hi), max(lo, hi))
        if len(vals[0]) >= 2:
            lo, hi = int(round(float(vals[0][0]))), int(round(float(vals[0][1])))
            return (min(lo, hi), max(lo, hi))
        v = int(round(float(vals[0][0])))
        return (v, v)
    if len(vals) >= 2 and isinstance(vals[0], (int, float)):
        lo, hi = int(round(float(vals[0]))), int(round(float(vals[1])))
        return (min(lo, hi), max(lo, hi))
    return (1, 1)


class Coe2Database:
    """Indexed query wrapper over Craft of Exile 2's `poec_data.json`."""

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.mods_by_id = {str(m["id_modifier"]): m for m in data.get("modifiers", {}).get("seq", [])}
        self.bases_by_id = {str(b["id_base"]): b for b in data.get("bases", {}).get("seq", [])}
        self.bitems_by_id = {str(b["id_bitem"]): b for b in data.get("bitems", {}).get("seq", [])}
        self.mgroups_by_id = {str(g["id_mgroup"]): g for g in data.get("mgroups", {}).get("seq", [])}
        self.mtypes_by_id = {str(t["id_mtype"]): t for t in data.get("mtypes", {}).get("seq", [])}
        self.tiers_map = data.get("tiers", {})
        self.modbases_map = data.get("modbases", {})
        self.tags_by_id = {
            str(t.get("id_tag", t.get("id", ""))): str(t.get("name_tag", t.get("key", ""))).lower()
            for t in data.get("tags", {}).get("seq", [])
        }

    def list_bases(self, query: str | None = None) -> list[dict[str, str]]:
        q = (query or "").lower()
        out = []
        for bid, b in self.bases_by_id.items():
            name = str(b.get("name_base", ""))
            if not q or q in name.lower() or q == bid:
                out.append({"id_base": bid, "name": name})
        out.sort(key=lambda x: x["name"])
        return out

    def resolve_base(self, name_or_id: str) -> tuple[str, str]:
        """Resolve a base class name, base item name (e.g. 'Solar Amulet'), or id to `(id_base, base_name)`."""
        s = str(name_or_id).strip()
        if s in self.bases_by_id:
            return s, str(self.bases_by_id[s].get("name_base", s))
        low = s.lower()
        # Exact base class match
        for bid, b in self.bases_by_id.items():
            if str(b.get("name_base", "")).lower() == low:
                return bid, str(b["name_base"])
        # Exact bitem match (e.g. "Breach Ring", "Solar Amulet", "Attuned Wand")
        for bitem in self.bitems_by_id.values():
            if str(bitem.get("name_bitem", "")).lower() == low:
                bid = str(bitem["id_base"])
                return bid, str(self.bases_by_id.get(bid, {}).get("name_base", bid))
        # Substring fallback on base class then bitem
        for bid, b in self.bases_by_id.items():
            if low in str(b.get("name_base", "")).lower():
                return bid, str(b["name_base"])
        for bitem in self.bitems_by_id.values():
            if low in str(bitem.get("name_bitem", "")).lower():
                bid = str(bitem["id_base"])
                return bid, str(self.bases_by_id.get(bid, {}).get("name_base", bid))
        raise KeyError(f"Could not find CoE2 base or item matching {name_or_id!r}")

    def _mod_tags(self, mod: dict[str, Any]) -> list[str]:
        tags: set[str] = set()
        raw_mtypes = mod.get("mtypes") or ""
        if isinstance(raw_mtypes, str):
            ids = [x for x in raw_mtypes.strip("|").split("|") if x]
        elif isinstance(raw_mtypes, list):
            ids = [str(x) for x in raw_mtypes]
        else:
            ids = []
        for mid in ids:
            mt = self.mtypes_by_id.get(mid)
            if mt:
                tname = str(mt.get("name_mtype", "")).lower().strip()
                if tname:
                    tags.add(tname)
        raw_tags = mod.get("tags") or []
        if isinstance(raw_tags, list):
            for t in raw_tags:
                if str(t) in self.tags_by_id:
                    tags.add(self.tags_by_id[str(t)])
                elif isinstance(t, str):
                    tags.add(t.lower())
        return sorted(tags)

    def export_slot_pool(
        self,
        base_or_item: str,
        max_ilvl: int = 82,
    ) -> dict[str, Any]:
        """Slice ANY PoE 2 base class from CoE2 into poe2-craftsim's `*_pool.json` format."""
        base_id, base_name = self.resolve_base(base_or_item)
        prefixes: list[dict[str, Any]] = []
        suffixes: list[dict[str, Any]] = []
        seen_families: set[str] = set()

        for mod in self.data.get("modifiers", {}).get("seq", []):
            affix = str(mod.get("affix", "")).lower()
            if affix not in ("prefix", "suffix"):
                continue
            mid = str(mod["id_modifier"])
            eligible_bases = self.modbases_map.get(mid)
            if not isinstance(eligible_bases, list) or base_id not in [str(x) for x in eligible_bases]:
                continue
            ladder = (self.tiers_map.get(mid) or {}).get(base_id)
            if not isinstance(ladder, list):
                continue

            usable = [r for r in ladder if int(r.get("ilvl", 0)) <= max_ilvl and float(r.get("weighting", 0)) > 0]
            if not usable:
                continue
            usable.sort(key=lambda r: int(r.get("ilvl", 0)))
            n = len(usable)
            tiers = []
            for idx, rung in enumerate(usable):
                tier_rank = n - idx  # 1 = highest/best tier at max_ilvl
                ilvl = int(rung.get("ilvl", 1))
                weight = int(round(float(rung.get("weighting", 0))))
                lo, hi = _parse_roll_bounds(rung.get("nvalues"))
                tiers.append([tier_rank, ilvl, lo, hi, weight])

            raw_group = str(mod.get("modgroup") or mod.get("name_modifier") or f"mod_{mid}")
            fam_slug = _slugify(raw_group)
            if fam_slug in seen_families:
                fam_slug = f"{fam_slug}_{mid}"
            seen_families.add(fam_slug)

            entry = {
                "family": fam_slug,
                "group": raw_group,
                "coe2_mod_id": mid,
                "text": str(mod.get("name_modifier", raw_group)),
                "tags": self._mod_tags(mod),
                "tiers": tiers,
            }
            if affix == "prefix":
                prefixes.append(entry)
            else:
                suffixes.append(entry)

        bases_out: dict[str, dict[str, Any]] = {}
        for bitem in self.bitems_by_id.values():
            if str(bitem.get("id_base")) != base_id:
                continue
            bname = str(bitem.get("name_bitem", "")).strip()
            if not bname:
                continue
            info: dict[str, Any] = {"max_quality": 40 if "breach" in bname.lower() else 20}
            if "dusk ring" in bname.lower():
                info["max_prefix"] = 4
                info["max_suffix"] = 2
            elif "penumbra ring" in bname.lower():
                info["max_prefix"] = 5
                info["max_suffix"] = 1
            elif "gloam ring" in bname.lower():
                info["max_prefix"] = 2
                info["max_suffix"] = 4
            bases_out[bname] = info

        if not bases_out:
            bases_out[base_name] = {"max_quality": 20}

        return {
            "_source": f"Craft of Exile 2 (poec_data.json) slice for {base_name} (id_base={base_id}, max_ilvl={max_ilvl})",
            "prefixes": prefixes,
            "suffixes": suffixes,
            "essences": {},
            "desecrated": {},
            "bases": bases_out,
        }
