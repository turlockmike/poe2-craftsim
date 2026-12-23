"""Zero-dependency adapter converting poe2db.tw 1.0 / 1.0.1 ModsView JSON into a `poe2_craftsim.Pool`."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from .model import Pool, SANGUAR_ESSENCES, classify_item_slot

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
    (re.compile(r"FireDamagePercentage$", re.I), "fire_pct"),
    (re.compile(r"ColdDamagePercentage$", re.I), "cold_pct"),
    (re.compile(r"LightningDamagePercentage$", re.I), "ltng_pct"),
    (re.compile(r"IncreasedChaosDamage$", re.I), "chaos_pct"),
    (re.compile(r"SpellDamage$", re.I), "spelldamage"),
    (re.compile(r"LifeRegeneration$", re.I), "life_regen"),
]

_REPLACING_ESSENCE_PREFIXES = (
    "Perfect Essence",
    "Essence of Hysteria",
    "Essence of Horror",
    "Essence of Delirium",
    "Essence of Insanity",
    "Essence of the Abyss",
    "Essence of the Breach",
    *SANGUAR_ESSENCES.keys(),
)

# PoE 2 1.0.1 jewellery mod range buffs (old (lo, hi) -> new (lo, hi)) and weight multipliers.
_PATCH_1_0_1_RING_DMG_PCT_RANGES: dict[tuple[int, int], tuple[int, int]] = {
    (8, 12): (12, 14),    # T6 / Searing, Bitter, Charged, Impure
    (13, 17): (15, 18),   # T5 / Sizzling, Biting, Hissing, Tainted
    (18, 22): (19, 23),   # T4 / Blistering, Alpine, Bolting, Clouded
    (23, 28): (24, 28),   # T3 / Cauterising, Snowy, Coursing, Darkened
}

_PATCH_1_0_1_AMULET_SPELL_DMG_RANGES: dict[tuple[int, int], tuple[int, int]] = {
    (9, 14): (14, 18),    # Apprentice's
    (15, 20): (19, 23),   # Adept's
    (21, 26): (24, 28),   # Scholar's
    (27, 32): (29, 34),   # Professor's
    (33, 38): (35, 41),   # Occultist's
    (39, 45): (42, 48),   # Incanter's
}

_RING_ELE_CHAOS_PCT_FAMILIES = frozenset({
    "fire_pct", "cold_pct", "ltng_pct", "chaos_pct",
    "firedamagepercentage", "colddamagepercentage",
    "lightningdamagepercentage", "increasedchaosdamage",
})
_AMULET_SPELL_DMG_FAMILIES = frozenset({"spelldamage", "spell_damage"})
_CAST_SPEED_FAMILIES = frozenset({"cast_speed", "increasedcastspeed"})
_LIFE_REGEN_FAMILIES = frozenset({"life_regen", "liferegeneration"})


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
    if re.search(r"increased fire damage$", low):
        return "fire_pct"
    if re.search(r"increased cold damage$", low):
        return "cold_pct"
    if re.search(r"increased lightning damage$", low):
        return "ltng_pct"
    if re.search(r"increased chaos damage$", low):
        return "chaos_pct"
    if re.search(r"increased spell damage$", low):
        return "spelldamage"
    if "life regeneration per second" in low:
        return "life_regen"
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


def apply_patch_1_0_1_adjustments(
    pool_dict: dict[str, Any],
    slot_name: str | None = None,
) -> dict[str, Any]:
    """Return an idempotent copy of `pool_dict` with PoE 2 1.0.1 jewellery mod buffs applied.

    Applies verified 1.0.1 patch-note changes to pre-1.0.1 dynamic JSON pools (e.g. cached
    1.0 ``poe2db`` exports) without mutating the input dict or double-scaling if already
    applied (guarded by ``_patch_1_0_1_applied``):
    - **Ring:** ``% increased Fire/Cold/Lightning/Chaos Damage`` ranges buffed
      (``12-14``, ``15-18``, ``19-23``, ``24-28``) and weights ``+50%``; ``Cast Speed``
      weights ``+25%``; ``Life Regeneration`` weights ``-20%``.
    - **Amulet:** ``% increased Spell Damage`` ranges buffed (``14-18`` up to ``42-48``);
      ``Cast Speed`` weights ``+25%``; ``Life Regeneration`` weights ``-20%``.
    """
    out = copy.deepcopy(pool_dict)
    if out.get("_patch_1_0_1_applied"):
        return out

    slot = classify_item_slot(slot_name or out.get("slot") or "")
    if slot == "ring":
        for fam in out.get("prefixes", []):
            if fam.get("family") in _RING_ELE_CHAOS_PCT_FAMILIES:
                for t in fam.get("tiers", []):
                    key = (int(t[2]), int(t[3]))
                    if key in _PATCH_1_0_1_RING_DMG_PCT_RANGES:
                        t[2], t[3] = _PATCH_1_0_1_RING_DMG_PCT_RANGES[key]
                    if t[4] > 0:
                        t[4] = max(1, int(round(float(t[4]) * 1.5)))
        for fam in out.get("suffixes", []):
            fn = fam.get("family")
            if fn in _CAST_SPEED_FAMILIES:
                for t in fam.get("tiers", []):
                    if t[4] > 0:
                        t[4] = max(1, int(round(float(t[4]) * 1.25)))
            elif fn in _LIFE_REGEN_FAMILIES:
                for t in fam.get("tiers", []):
                    if t[4] > 0:
                        t[4] = max(1, int(round(float(t[4]) * 0.8)))
    elif slot == "amulet":
        for fam in out.get("prefixes", []):
            if fam.get("family") in _AMULET_SPELL_DMG_FAMILIES:
                for t in fam.get("tiers", []):
                    key = (int(t[2]), int(t[3]))
                    if key in _PATCH_1_0_1_AMULET_SPELL_DMG_RANGES:
                        t[2], t[3] = _PATCH_1_0_1_AMULET_SPELL_DMG_RANGES[key]
        for fam in out.get("suffixes", []):
            fn = fam.get("family")
            if fn in _CAST_SPEED_FAMILIES:
                for t in fam.get("tiers", []):
                    if t[4] > 0:
                        t[4] = max(1, int(round(float(t[4]) * 1.25)))
            elif fn in _LIFE_REGEN_FAMILIES:
                for t in fam.get("tiers", []):
                    if t[4] > 0:
                        t[4] = max(1, int(round(float(t[4]) * 0.8)))

    out["_patch_1_0_1_applied"] = True
    return out


def poe2db_slot_to_pool_dict(
    slot_data: dict[str, Any],
    slot_name: str = "PoE2 1.0.1 Slot",
    *,
    apply_1_0_1: bool = False,
) -> dict[str, Any]:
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
            # PoE 2 1.0 / 1.0.1: ALL Essences (Lesser/Normal/Greater/Perfect/Corrupted/Sanguar)
            # and Verisium Alloys stamp { Crafted } and consume the 1/1 Crafted mod cap.
            "crafted": True,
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
    return apply_patch_1_0_1_adjustments(out, slot_name) if apply_1_0_1 else out


def load_poe2db_pool(json_path: str, slot_name: str, *, apply_1_0_1: bool = False) -> Pool:
    """Load `slot_name` directly from a cached `poe2db_1_0.json` file into a `Pool`."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    if slot_name not in data:
        raise KeyError(f"slot {slot_name!r} not in {json_path}; available: {sorted(data)}")
    return Pool(poe2db_slot_to_pool_dict(data[slot_name], slot_name, apply_1_0_1=apply_1_0_1))
