"""Zero-dependency adapter converting poe2db.tw 1.0 / 1.0.1 ModsView JSON into a `poe2_craftsim.Pool`."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from .estimates import (
    PATCH_1_0_1_CAST_SPEED_WEIGHT,
    PATCH_1_0_1_LIFE_REGEN_WEIGHT,
    PATCH_1_0_1_RING_DAMAGE_WEIGHT,
)
from .model import _RANGE_RE, SANGUAR_ESSENCES, Pool, classify_item_slot

_ADDS_FLAT_RE = re.compile(
    r"Adds\s+(?:\((\d+(?:\.\d+)?)[\u2012\u2013\u2014\u2015-](\d+(?:\.\d+)?)\)|(\d+(?:\.\d+)?))\s+to\s+"
    r"(?:\((\d+(?:\.\d+)?)[\u2012\u2013\u2014\u2015-](\d+(?:\.\d+)?)\)|(\d+(?:\.\d+)?))",
    re.I,
)
_SINGLE_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_GEM_LVL_RE = re.compile(r"to level of all ([a-z ]+?) skills", re.I)

# Map whole poe2db ModFamilyList keys ("FlaskExtraLifeRegeneration" is not "LifeRegeneration") into clean canonical family IDs used by op_flux & recipes.
_CANONICAL_FAMILY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^FireResistance$", re.I), "fire_res"),
    (re.compile(r"^ColdResistance$", re.I), "cold_res"),
    (re.compile(r"^LightningResistance$", re.I), "ltng_res"),
    (re.compile(r"^ChaosResistance$", re.I), "chaos_res"),
    (re.compile(r"^AllResistances$", re.I), "all_res"),
    (re.compile(r"^IncreasedLife$", re.I), "life"),
    (re.compile(r"^IncreasedMana$", re.I), "mana"),
    (re.compile(r"^LocalIncreasedEnergyShield$", re.I), "flat_es"),
    (re.compile(r"^LocalIncreasedEnergyShieldPercent$", re.I), "inc_es"),
    (re.compile(r"^MovementVelocity$", re.I), "move_speed"),
    (re.compile(r"^Spirit$", re.I), "spirit"),
    (re.compile(r"^(Increased)?CastSpeed$", re.I), "cast_speed"),
    (re.compile(r"^FireDamagePercentage$", re.I), "fire_pct"),
    (re.compile(r"^ColdDamagePercentage$", re.I), "cold_pct"),
    (re.compile(r"^LightningDamagePercentage$", re.I), "ltng_pct"),
    (re.compile(r"^IncreasedChaosDamage$", re.I), "chaos_pct"),
    (re.compile(r"^SpellDamage$", re.I), "spelldamage"),
    (re.compile(r"^LifeRegeneration$", re.I), "life_regen"),
    (re.compile(r"^MinionGainPuppetMasterOnCommand$", re.I), "puppet_master_chance"),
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
    # Handle `Adds 1 to (4—6) ...` as well as `Adds (25—29) to (37—45) ...` (average min/max).
    mf = _ADDS_FLAT_RE.search(text)
    if mf:
        lo1 = float(mf.group(1) if mf.group(1) is not None else mf.group(3))
        hi1 = float(mf.group(2) if mf.group(2) is not None else mf.group(3))
        lo2 = float(mf.group(4) if mf.group(4) is not None else mf.group(6))
        hi2 = float(mf.group(5) if mf.group(5) is not None else mf.group(6))
        lo = int(round((lo1 + lo2) / 2.0))
        hi = int(round((hi1 + hi2) / 2.0))
        return min(lo, hi), max(lo, hi)
    ranges = _RANGE_RE.findall(text)
    if len(ranges) >= 2:
        # Dual-range flat damage lines like `Adds (25—29) to (37—45) ...`: average min/max.
        lo = int(round((float(ranges[0][0]) + float(ranges[1][0])) / 2.0))
        hi = int(round((float(ranges[0][1]) + float(ranges[1][1])) / 2.0))
        return min(lo, hi), max(lo, hi)
    if len(ranges) == 1:
        lo, hi = int(round(float(ranges[0][0]))), int(round(float(ranges[0][1])))
        return min(lo, hi), max(lo, hi)
    m2 = _SINGLE_RE.search(text)
    if m2:
        v = int(round(float(m2.group(1))))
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
        ("attack", "attack"),
        ("accuracy", "attack"),
        ("physical", "physical"),
        ("fire", "fire"),
        ("cold", "cold"),
        ("lightning", "lightning"),
        ("elemental", "elemental"),
        ("chaos", "chaos"),
        ("resistance", "resistance"),
        ("speed", "speed"),
        ("cast", "caster"),
        ("spell", "caster"),
        ("critical", "critical"),
        ("minion", "minion"),
        ("puppet master", "minion"),
        ("spirit", "spirit"),
        ("strength", "attribute"),
        ("dexterity", "attribute"),
        ("intelligence", "attribute"),
        ("all attributes", "attribute"),
        ("rarity", "rarity"),
    ]:
        if kw in low and tag not in tags:
            tags.append(tag)
    if any(t in tags for t in ("fire", "cold", "lightning")) and "elemental" not in tags:
        tags.append("elemental")
    return tags


def _normalize_tags(raw_tags: Any, fallback_text: str) -> list[str]:
    """Normalize client/poe2db ImplicitTags (incl. `defences` -> `defence`) with text fallback.

    When `raw_tags` is explicitly provided (including an empty list `[]`, such as Amulet
    `+Projectile`/`+Trap` skills which have no Catalyst tags in `Mods.datc64`), preserves
    the exact tag set instead of hallucinating tags from text.
    """
    if raw_tags is not None:
        out: list[str] = []
        for t in raw_tags:
            s = str(t).strip().lower()
            if not s:
                continue
            if s == "defences":
                if "defence" not in out:
                    out.append("defence")
            elif s not in out:
                out.append(s)
        return out
    return _infer_tags(fallback_text)


def _lord_bucket(lord_str: str, tags: Any) -> str:
    low = f"{lord_str or ''} {' '.join(str(t) for t in (tags or ()))}".lower()
    if "ulaman" in low:
        return "ulaman"
    if "amanamu" in low:
        return "amanamu"
    if "kurgal" in low:
        return "kurgal"
    return "desecrated"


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
                tiers = fam.get("tiers", [])
                already_scaled = bool(tiers) and all(int(t[4]) >= 750 for t in tiers if t[4] > 1)
                for t in tiers:
                    key = (int(t[2]), int(t[3]))
                    if key in _PATCH_1_0_1_RING_DMG_PCT_RANGES:
                        t[2], t[3] = _PATCH_1_0_1_RING_DMG_PCT_RANGES[key]
                    if not already_scaled and t[4] > 1:
                        t[4] = max(1, int(round(float(t[4]) * PATCH_1_0_1_RING_DAMAGE_WEIGHT)))
                        out["_patch_1_0_1_weights_scaled"] = True
        for fam in out.get("suffixes", []):
            fn = fam.get("family")
            tiers = fam.get("tiers", [])
            if fn in _CAST_SPEED_FAMILIES:
                already_scaled = bool(tiers) and all(int(t[4]) >= 1250 for t in tiers if t[4] > 1)
                if not already_scaled:
                    for t in tiers:
                        if t[4] > 1:
                            t[4] = max(1, int(round(float(t[4]) * PATCH_1_0_1_CAST_SPEED_WEIGHT)))
                            out["_patch_1_0_1_weights_scaled"] = True
            elif fn in _LIFE_REGEN_FAMILIES:
                already_scaled = bool(tiers) and all(int(t[4]) <= 800 for t in tiers if t[4] > 1)
                if not already_scaled:
                    for t in tiers:
                        if t[4] > 1:
                            t[4] = max(1, int(round(float(t[4]) * PATCH_1_0_1_LIFE_REGEN_WEIGHT)))
                            out["_patch_1_0_1_weights_scaled"] = True
    elif slot == "amulet":
        for fam in out.get("prefixes", []):
            if fam.get("family") in _AMULET_SPELL_DMG_FAMILIES:
                for t in fam.get("tiers", []):
                    key = (int(t[2]), int(t[3]))
                    if key in _PATCH_1_0_1_AMULET_SPELL_DMG_RANGES:
                        t[2], t[3] = _PATCH_1_0_1_AMULET_SPELL_DMG_RANGES[key]
        for fam in out.get("suffixes", []):
            fn = fam.get("family")
            tiers = fam.get("tiers", [])
            if fn in _CAST_SPEED_FAMILIES:
                already_scaled = bool(tiers) and all(int(t[4]) >= 1000 for t in tiers if t[4] > 1)
                if not already_scaled:
                    for t in tiers:
                        if t[4] > 1:
                            t[4] = max(1, int(round(float(t[4]) * PATCH_1_0_1_CAST_SPEED_WEIGHT)))
                            out["_patch_1_0_1_weights_scaled"] = True
            elif fn in _LIFE_REGEN_FAMILIES:
                already_scaled = bool(tiers) and all(int(t[4]) <= 800 for t in tiers if t[4] > 1)
                if not already_scaled:
                    for t in tiers:
                        if t[4] > 1:
                            t[4] = max(1, int(round(float(t[4]) * PATCH_1_0_1_LIFE_REGEN_WEIGHT)))
                            out["_patch_1_0_1_weights_scaled"] = True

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
    has_patch_1_0_1_weights = False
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
                if "patch_1_0_1" in str(t.get("weight_source", "")):
                    has_patch_1_0_1_weights = True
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
                # Prefer explicit per-tier `tags` (even `[]`!) from reconciled poe2db_1_0.json
                # before falling back to family-level `tags` or text inference.
                if any("tags" in t for t in b_tiers):
                    raw_tags: Any = sorted({
                        str(tag) for t in b_tiers for tag in (t.get("tags") or ())
                    })
                elif "tags" in fam:
                    raw_tags = fam.get("tags")
                else:
                    raw_tags = None
                out[dst_key].append({
                    "family": cname,
                    # The game's mod group: buckets split from one group still exclude each other.
                    "group": raw_fam_name,
                    "text": sample_text,
                    "tags": _normalize_tags(raw_tags, sample_text),
                    "tiers": tiers,
                    **({"weight_known": False} if any(t.get("weight_known") is False for t in b_tiers) else {}),
                })
    if has_patch_1_0_1_weights:
        out["_patch_1_0_1_applied"] = True

    for src_key, side in (("desecrated_prefix", "prefix"), ("desecrated_suffix", "suffix")):
        seen_des: set[tuple[str, str, int, int, int]] = set()
        for d in slot_data.get(src_key, []):
            txt = str(d.get("str", ""))
            lo, hi = _parse_bounds(txt)
            fam = _canonical_family(str(d.get("family", "")), txt, side=side)
            ilvl = int(d.get("ilvl", 65))
            bucket = _lord_bucket(str(d.get("lord", "")), d.get("tags"))
            sig = (bucket, fam, ilvl, lo, hi)
            if sig in seen_des:
                continue
            seen_des.add(sig)
            out["desecrated"].setdefault(bucket, {"prefix": [], "suffix": []})
            out["desecrated"][bucket][side].append({
                "family": fam,
                "group": str(d.get("family", "")),
                "text": txt,
                "lo": lo,
                "hi": hi,
                "ilvl": ilvl,
                "weight": int(d.get("weight", 1) or 1),
                "weight_known": bool(d.get("weight_known", False)),
                "tags": _normalize_tags(d.get("tags"), txt),
            })

    group_of_name = {fam["family"]: fam["group"] for key in ("prefixes", "suffixes") for fam in out[key]}

    def special_family(raw_family: str, name: str, text: str, side: str) -> str:
        """Family of an essence or Bloodmark mod: named by its text, unless that name is another group's."""
        family = _canonical_family("", text, side=side)
        if family == "mod" or (raw_family and group_of_name.get(family, raw_family) != raw_family):
            family = _canonical_family(raw_family or name, "", side=side)
        return family

    for e in [*slot_data.get("essence", []), *slot_data.get("perfect_essence", [])]:
        nm = str(e.get("name", "")).strip()
        txt = str(e.get("str", "")).strip()
        # The Essence of the Abyss adds a mark that only a later bone can turn into a mod; op_essence does not model it.
        if not nm or not txt or nm == "Essence of the Abyss":
            continue
        lo, hi = _parse_bounds(txt)
        side = "prefix" if e.get("gen") == "prefix" else "suffix"
        fam_name = special_family(str(e.get("family", "")), nm, txt, side)
        replaces = nm.startswith(_REPLACING_ESSENCE_PREFIXES) or "Alloy" in nm
        is_breach = nm == "Essence of the Breach"
        if nm in out["essences"]:
            # Multi-outcome Essence (e.g. Essence of the Infinite -> Strength / Dexterity / Intelligence)
            prev = out["essences"][nm]
            outcomes = list(prev.get("outcomes") or [prev["family"]])
            if fam_name not in outcomes:
                outcomes.append(fam_name)
            prev["outcomes"] = outcomes
            prev["groups"][fam_name] = str(e.get("family", "")) or fam_name
            continue
        entry: dict[str, Any] = {
            "side": side,
            "family": fam_name,
            "groups": {fam_name: str(e.get("family", "")) or fam_name},
            "ilvl": int(e.get("ilvl", 65)),
            "lo": lo,
            "hi": hi,
            "text": txt,
            "tags": _normalize_tags(e.get("tags"), txt),
            "replaces": replaces,
            # PoE 2 1.0 / 1.0.1: ALL Essences (Lesser/Normal/Greater/Perfect/Corrupted/Sanguar)
            # and Verisium Alloys stamp { Crafted } and consume the 1/1 Crafted mod cap.
            "crafted": True,
        }
        if is_breach:
            entry["fractured"] = True
            entry["max_quality_bonus"] = 20
        out["essences"][nm] = entry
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
            "family": special_family(str(bm.get("family", "")), txt, txt, "suffix"),
            "group": str(bm.get("family", "")) or None,
            "tags": _normalize_tags(bm.get("tags"), txt),
        })
    return apply_patch_1_0_1_adjustments(out, slot_name) if apply_1_0_1 else out


def load_poe2db_pool(json_path: str, slot_name: str, *, apply_1_0_1: bool = False) -> Pool:
    """Load `slot_name` directly from a cached `poe2db_1_0.json` file into a `Pool`."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    if slot_name not in data:
        raise KeyError(f"slot {slot_name!r} not in {json_path}; available: {sorted(data)}")
    return Pool(poe2db_slot_to_pool_dict(data[slot_name], slot_name, apply_1_0_1=apply_1_0_1))
