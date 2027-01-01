"""Build data/ring_pool.json from a poe2db.tw mod export.

    python tools/build_ring_pool.py path/to/poe2db_1_0.json

Tiers, weights, tags, mod groups, essences, bone mods and Bloodmarks all come from the export. Only three
things are kept by hand: the short family names below, which targets and recipes use, the order of the bone
mods (the order of NAMES), and the `bases` table, which is copied from the current file because the export
has no item bases. The export is the one the golden cases use, so a test rebuilds the mod tables from those.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from poe2_craftsim.model import _RANGE_RE  # noqa: E402 -- sys.path bootstrap for standalone tool
from poe2_craftsim.poe2db import poe2db_slot_to_pool_dict  # noqa: E402 -- sys.path bootstrap for standalone tool

OUT = ROOT / "data" / "ring_pool.json"
SOURCE = (
    "PoE 2 1.0.1 ring mods, essences, bone mods and Bloodmarks from poe2db.tw, written by tools/build_ring_pool.py. "
    "`bases` is maintained by hand."
)

# Game mod group -> short family name. Groups not listed keep the name the poe2db adapter gives them.
NAMES = {
    "IncreasedEvasionRating": "evasion",
    "PhysicalDamage": "phys_att",
    "FireDamage": "fire_att",
    "ColdDamage": "cold_att",
    "LightningDamage": "ltng_att",
    "IncreasedAccuracy": "accuracy",
    "Strength": "str",
    "Dexterity": "dex",
    "Intelligence": "int",
    "AllAttributes": "all_attr",
    "ManaRegeneration": "mana_regen",
    "LifeLeech": "life_leech",
    "ManaLeech": "mana_leech",
    "LifeGainedFromEnemyDeath": "life_kill",
    "ManaGainedFromEnemyDeath": "mana_kill",
    "LightRadiusAndManaRegeneration": "light_radius",
    # Essences and Alloys
    "LocalMaximumQuality": "breach_max_quality",
    "BaseRunicWard": "runic_ward",
    "EnchantmentHeistArmour": "resistance_mod_effect",
    "IncreasedCastSpeed|IncreasedAttackSpeed": "attack_speed",
    # Bloodmarks
    "IncreaseSocketedGemLevel": "gem_level_wind",
    "EnemyElementalResistanceInStorms": "enemy_ele_res_in_storms",
    "IncreasedSkillSpeed": "skill_speed_in_storms",
    "ArmourBreak": "armour_break_heavy_stun",
    "ReducedManaReservationsCost": "spirit_reservation_efficiency",
}
# The same for Desecrated-only mods, by Lord: one group can hold a different mod for each Lord.
BONE_NAMES = {
    "ulaman": {
        "LightningAndChaosDamageResistance": "hyb_ltng_chaos",
        "Strength|Dexterity": "str_dex",
        "IncreasedSpeed": "skill_speed",
        "RecoverPercentMaxLifeOnKill": "life_on_kill_pct",
        "AttackDamage": "atk_low_life",
        "ElementalAilmentEffect": "shock_mag",
    },
    "amanamu": {
        "FireAndChaosDamageResistance": "hyb_fire_chaos",
        "Strength|Intelligence": "str_int",
        "SkillEffectDuration": "skill_dur",
        "RemnantPickupRadius": "remnant_range",
        "LifeLeech": "life_leech_amt",
        "RemnantEffect": "remnant_eff",
        "IncreasedMinionDamageIfYouHitEnemy": "minion_dmg_hit",
        "ElementalAilmentEffect": "ignite_mag",
    },
    "kurgal": {
        "ColdAndChaosDamageResistance": "hyb_cold_chaos",
        "Dexterity|Intelligence": "dex_int",
        "ExposureEffect": "exposure",
        "CooldownRecovery": "cdr",
        "ManaGainedOnKillPercentage": "mana_on_kill_pct",
        "ManaLeechAmount": "mana_leech_amt",
        "IncreasedSpellDamageOnFullEnergyShield": "spell_full_es",
        "ElementalAilmentEffect": "freeze_buildup",
    },
}


def template(text: str) -> str:
    """Mod text with `#` for its roll: "Adds (12-19) to (22-32) Physical" becomes "Adds # Physical"."""
    text = re.sub(r"(?<=[a-z])(?=\d)", " / ", text)  # poe2db.tw drops the line break in two-line mods
    return re.sub(r"\d+(?:\.\d+)?", "#", _RANGE_RE.sub("#", text)).replace("# to #", "#")


def build_ring_pool(slot_data: dict[str, Any], bases: dict[str, Any]) -> dict[str, Any]:
    pool = poe2db_slot_to_pool_dict(slot_data, "Ring")

    def short(family: str, group: str) -> str:
        return NAMES.get(group, family)

    for side in ("prefixes", "suffixes"):
        pool[side] = [
            {**fam, "family": short(fam["family"], fam["group"]), "text": template(fam["text"])} for fam in pool[side]
        ]
    usual = {fam["family"] for side in ("prefixes", "suffixes") for fam in pool[side]}

    essences = {}
    for name, e in pool["essences"].items():
        groups = {short(family, group): group for family, group in e["groups"].items()}
        entry = {**e, "family": next(iter(groups)), "groups": groups, "text": template(e["text"])}
        if len(groups) > 1:
            entry["outcomes"] = list(groups)
        if set(groups) <= usual:  # the mod is in the tables above, text and tags included
            del entry["text"], entry["tags"]
        essences[name] = entry

    desecrated = {}
    for lord, names in BONE_NAMES.items():
        order = list(names)
        desecrated[lord] = {
            side: [
                [names[r["group"]], template(r["text"]), r["lo"], r["hi"], r["ilvl"],
                 r["weight"] if r["weight_known"] else 0, r["tags"], r["group"]]
                for r in sorted(pool["desecrated"].get(lord, {}).get(side, []), key=lambda r: order.index(r["group"]))
            ]
            for side in ("suffix", "prefix")
        }
    unknown = [lord for lord, sides in pool["desecrated"].items() if lord not in BONE_NAMES and any(sides.values())]
    if unknown:
        raise SystemExit(f"bone mods without a known Lord: {unknown}")

    return {
        "_source": SOURCE,
        "_patch_1_0_1_applied": bool(pool.get("_patch_1_0_1_applied")),
        "prefixes": pool["prefixes"],
        "suffixes": pool["suffixes"],
        "essences": essences,
        "desecrated": desecrated,
        "bloodmarks": [
            {**b, "family": short(b["family"], b["group"]), "text": template(b["text"])} for b in pool["bloodmarks"]
        ],
        "bases": bases,
    }


def render(pool: dict[str, Any]) -> str:
    """JSON with one mod, essence or base per line, so a change is easy to review."""
    def compact(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False)

    def block(x: Any, pad: str, depth: int) -> str:
        if depth == 0 or not isinstance(x, (dict, list)) or not x:
            return compact(x)
        inner = pad + " "
        if isinstance(x, dict):
            return "{\n" + ",\n".join(f"{inner}{compact(k)}: {block(v, inner, depth - 1)}" for k, v in x.items()) + f"\n{pad}}}"
        return "[\n" + ",\n".join(inner + compact(v) for v in x) + f"\n{pad}]"

    parts = [f" {compact(k)}: {block(v, ' ', 3 if k == 'desecrated' else 1)}" for k, v in pool.items()]
    return "{\n" + ",\n".join(parts) + "\n}\n"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    bases = json.loads(OUT.read_text(encoding="utf-8"))["bases"]
    pool = build_ring_pool(data["Ring"], bases)
    if not pool["_patch_1_0_1_applied"]:
        raise SystemExit("this export is older than patch 1.0.1")
    text = render(pool)
    assert json.loads(text) == pool
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.name}: {len(pool['prefixes'])} prefixes, {len(pool['suffixes'])} suffixes, {len(pool['essences'])} essences")


if __name__ == "__main__":
    main()
