"""Zero-dependency adapter converting poe2db.tw 1.0 ModsView JSON into a `poe2_craftsim.Pool`."""
from __future__ import annotations

import json
import re
from typing import Any

from .model import Pool

_RANGE_RE = re.compile(r"\(([+-]?\d+(?:\.\d+)?)[\u2012\u2013\u2014\u2015-]([+-]?\d+(?:\.\d+)?)\)")
_SINGLE_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_GEM_LVL_RE = re.compile(r"to level of all ([a-z ]+?) skills", re.I)

# Map verbose poe2db ModFamilyList keys into clean canonical family IDs used by op_flux & recipes.
_CANONICAL_FAMILY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"FireResistance$", re.I), "fire_res"),
    (re.compile(r"ColdResistance$", re.I), "cold_res"),
    (re.compile(r"LightningResistance$", re.I), "ltng_res"),
    (re.compile(r"ChaosResistance$", re.I), "chaos_res"),
    (re.compile(r"AllResistances$", re.I), "all_res"),
    (re.compile(r"IncreasedLife$", re.I), "life"),
    (re.compile(r"IncreasedMana$", re.I), "mana"),
    (re.compile(r"LocalIncreasedEnergyShield$", re.I), "flat_es"),
    (re.compile(r"LocalIncreasedEnergyShieldPercent$", re.I), "inc_es"),
    (re.compile(r"MovementVelocity$", re.I), "move_speed"),
    (re.compile(r"Spirit$", re.I), "spirit"),
    (re.compile(r"CastSpeed$", re.I), "cast_speed"),
]

_REPLACING_ESSENCE_PREFIXES = (
    "Perfect Essence",
    "Essence of Hysteria",
    "Essence of Horror",
    "Essence of Delirium",
    "Essence of Insanity",
    "Essence of the Abyss",
    "Essence of the Breach",
)


def _parse_bounds(text: str) -> tuple[int, int]:
    ranges = _RANGE_RE.findall(text)
    if len(ranges) >= 2:
        # Dual-range flat damage lines like `Adds (25—29) to (37—45) ...`: average min/max.
        lo = int(round((float(ranges[0][0]) + float(ranges[1][0])) / 2.0))
        hi = int(round((float(ranges[0][1]) + float(ranges[1][1])) / 2.0))
        return min(lo, hi), max(lo, hi)
    if len(ranges) == 1:
        lo, hi = int(float(ranges[0][0])), int(float(ranges[0][1]))
        return min(lo, hi), max(lo, hi)
    m2 = _SINGLE_RE.search(text)
    if m2:
        v = int(float(m2.group(1)))
        return v, v
    return 1, 1


def _normalize_template(text: str) -> str:
    """Strip numeric rolls so distinct stat templates inside one poe2db group can be partitioned."""
    s = _RANGE_RE.sub("#", text.lower())
    s = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", s)
    return re.sub(r"\s+", " ", s).strip()


def _canonical_family(raw_family: str, text: str, side: str | None = None) -> str:
    low = text.lower().strip()
    # Explicit text-based canonical IDs first (works for both normal mods AND Essences!)
    if "to fire resistance" in low and "and" not in low:
        return "fire_res"
    if "to cold resistance" in low and "and" not in low:
        return "cold_res"
    if "to lightning resistance" in low and "and" not in low:
        return "ltng_res"
    if "to chaos resistance" in low and "and" not in low:
        return "chaos_res"
    if "to all elemental resistances" in low:
        return "all_res"
    mg = _GEM_LVL_RE.search(low)
    if mg:
        kind = re.sub(r"[^a-z0-9]+", "_", mg.group(1).strip()).strip("_")
        return f"gem_level_{kind}"
    if re.search(r"to maximum life$", low) and "increased" not in low and "energy shield" not in low and "armour" not in low and "evasion" not in low:
        return "life"
    if re.search(r"to maximum mana$", low) and "increased" not in low and "energy shield" not in low:
        return "mana"
    if re.search(r"to maximum energy shield$", low) and "increased" not in low and "life" not in low and "mana" not in low:
        return "flat_es"
    if re.search(r"increased energy shield$", low) and "mana" not in low and "armour" not in low and "evasion" not in low and "stun" not in low:
        return "inc_es"
    if "increased movement speed" in low:
        return "move_speed"
    if re.search(r"to spirit$", low) and "increased" not in low:
        return "spirit"
    if re.search(r"increased cast speed$", low):
        return "cast_speed"
    if "increased rarity of items found" in low:
        if side == "prefix" or "prefix" in raw_family.lower():
            return "rarity_p"
        return "rarity_s"

    for pat, name in _CANONICAL_FAMILY_PATTERNS:
        if pat.search(raw_family):
            return name
    slug = re.sub(r"[^a-z0-9]+", "_", raw_family.lower()).strip("_")
    return slug or "mod"


def _infer_tags(text: str) -> list[str]:
    low = text.lower()
    tags: list[str] = []
    for kw, tag in [
        ("life", "life"),
        ("mana", "mana"),
        ("energy shield", "defence"),
        ("armour", "defence"),
        ("evasion", "defence"),
        ("fire", "fire"),
        ("cold", "cold"),
        ("lightning", "lightning"),
        ("chaos", "chaos"),
        ("resistance", "resistance"),
        ("speed", "speed"),
        ("cast", "caster"),
        ("spell", "caster"),
        ("minion", "minion"),
        ("spirit", "spirit"),
        ("strength", "attribute"),
        ("dexterity", "attribute"),
        ("intelligence", "attribute"),
    ]:
        if kw in low and tag not in tags:
            tags.append(tag)
    return tags


def poe2db_slot_to_pool_dict(slot_data: dict[str, Any], slot_name: str = "PoE2 1.0 Slot") -> dict[str, Any]:
    """Convert one slot entry from a `poe2db_1_0.json` ModsView cache into a `Pool` dict."""
    out: dict[str, Any] = {
        "slot": slot_name,
        "prefixes": [],
        "suffixes": [],
        "essences": {},
        # Match `Item.desecrated_candidates()` schema: `{faction: {"prefix": [[fam, txt, lo, hi]], "suffix": [...]}}`
        "desecrated": {"desecrated": {"prefix": [], "suffix": []}},
        "bloodmarks": [],
    }
    for src_key, dst_key in (("prefix", "prefixes"), ("suffix", "suffixes")):
        seen_fams: set[str] = set()
        for fam in slot_data.get(src_key, []):
            raw_tiers = fam.get("tiers", [])
            if not raw_tiers:
                continue
            raw_fam_name = str(fam.get("family", ""))
            # Partition multi-template groups (e.g. `IncreaseSocketedGemLevel` containing
            # +Minion / +Spell / +Melee / +Projectile / +Trap skills under one poe2db family).
            buckets: dict[str, list[dict[str, Any]]] = {}
            for t in raw_tiers:
                tmpl = _normalize_template(str(t.get("str", "")))
                buckets.setdefault(tmpl, []).append(t)
            for b_tiers in buckets.values():
                sample_text = str(b_tiers[0].get("str", ""))
                cname = _canonical_family(raw_fam_name, sample_text, side=src_key)
                if cname in seen_fams:
                    cname = f"{cname}_{len(seen_fams)}"
                seen_fams.add(cname)
                # Lowest ilvl first -> Tier 1 is highest ilvl at tiers[-1] (matching ring_pool.json & coe2.py).
                sorted_tiers = sorted(
                    b_tiers,
                    key=lambda t: (int(t.get("ilvl", 0)), _parse_bounds(str(t.get("str", "")))[1]),
                )
                n_tiers = len(sorted_tiers)
                tiers = []
                for idx, t in enumerate(sorted_tiers):
                    tier_rank = n_tiers - idx
                    lo, hi = _parse_bounds(str(t.get("str", "")))
                    tiers.append([tier_rank, int(t.get("ilvl", 1)), lo, hi, int(t.get("weight", 0) or 0)])
                out[dst_key].append({
                    "family": cname,
                    "text": sample_text,
                    "tags": _infer_tags(sample_text),
                    "tiers": tiers,
                })

    for src_key, side in (("desecrated_prefix", "prefix"), ("desecrated_suffix", "suffix")):
        seen_des: set[str] = set()
        for d in slot_data.get(src_key, []):
            txt = str(d.get("str", ""))
            lo, hi = _parse_bounds(txt)
            fam = _canonical_family(str(d.get("family", "")), txt, side=side)
            if fam in seen_des:
                continue
            seen_des.add(fam)
            out["desecrated"]["desecrated"][side].append([fam, txt, lo, hi])

    for e in slot_data.get("essence", []):
        nm = str(e.get("name", "")).strip()
        txt = str(e.get("str", "")).strip()
        if not nm or not txt:
            continue
        lo, hi = _parse_bounds(txt)
        side = "prefix" if e.get("gen") == "prefix" else "suffix"
        # Pass empty raw_family first so text-based canonical family matching wins over essence display name;
        # fall back to essence slug only when text has no canonical family match.
        fam_name = _canonical_family("", txt, side=side)
        if fam_name == "mod":
            fam_name = _canonical_family(nm, txt, side=side)
        replaces = nm.startswith(_REPLACING_ESSENCE_PREFIXES) or "Alloy" in nm
        out["essences"][nm] = {
            "side": side,
            "family": fam_name,
            "ilvl": int(e.get("ilvl", 65)),
            "lo": lo,
            "hi": hi,
            "text": txt,
            "tags": _infer_tags(txt),
            "replaces": replaces,
            # Only replacing Essences/Alloys occupy the 1-crafted-mod slot; Lesser/Normal/Greater
            # upgrade Magic->Rare without blocking subsequent Perfect/Corrupted Essences.
            "crafted": replaces,
        }
    for bm in slot_data.get("bloodmark", []):
        txt = str(bm.get("str", "")).strip()
        if not txt:
            continue
        lo, hi = _parse_bounds(txt)
        out["bloodmarks"].append({
            "side": "prefix" if bm.get("gen") == "prefix" else "suffix",
            "ilvl": int(bm.get("ilvl", 65)),
            "weight": int(bm.get("weight", 1) or 1),
            "text": txt,
            "lo": lo,
            "hi": hi,
            "family": _canonical_family(txt, txt, side="suffix"),
        })
    return out


def load_poe2db_pool(json_path: str, slot_name: str) -> Pool:
    """Load `slot_name` directly from a cached `poe2db_1_0.json` file into a `Pool`."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    if slot_name not in data:
        raise KeyError(f"slot {slot_name!r} not in {json_path}; available: {sorted(data)}")
    return Pool(poe2db_slot_to_pool_dict(data[slot_name], slot_name))
