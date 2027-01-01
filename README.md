# poe2-craftsim

**Exact Path of Exile 2 (1.0.1 — Conquerors of Wraeclast) single-craft MDP optimizer and profit-craft batch funnel simulator.**

Zero external dependencies (pure Python 3.11+ stdlib). Built for two jobs that most crafting tools separate:

1. **Single-craft optimization (`odds`, `solve`):** Zero-noise exact next-step hit odds and a Bellman value-iteration **Markov Decision Process (MDP)** solver that finds the cheapest recovery/crafting policy at every state—including Catalysts, `Omen of Catalysing Exaltation`, `Greater`/`Perfect` orbs, Essences, Desecration + `Abyssal Echoes`, `Omen of Light`, and Restart—plus a **Craft vs. Buy** comparison and `p10/p50/p90/p95` cost percentiles.
2. **Profit-craft batch funnels (`run`, `compare`, `sensitivity`, `trace`):** Monte Carlo simulation of multi-item crafting funnels (like Day 3–5 20-ring attack ring batches) with **MID-sell triage**, **BRICK early-stop**, dual **`floor` (instant buyout) vs. `patient` (list-high)** sale valuation, per-gate survival and revenue share, **`p90` bankroll needed**, and currency price sensitivity sweeps.

---

## Quickstart

```bash
git clone https://github.com/turlockmike/poe2-craftsim.git
cd poe2-craftsim
pip install -e .
```

Or run directly without installing: `PYTHONPATH=src python -m poe2_craftsim ...`

### 1. Simulate a Day 3–5 profit-craft batch funnel

```bash
poe2-craftsim compare recipes/keyson_day3_*.json --n 20000 --batch 20 --seed 42
poe2-craftsim run recipes/keyson_day3_attack_nolight.json --n 20000 --batch 20 --seed 42
```

Example output (`run`):

```text
== Keyson Day 3-5 Attack Ring (20-ring funnel, no Omen of Light)  (n=20000, 1 div = 120 ex)
  cost/ring           1.47 div   (p90 single cost 1.54 div)
  sale floor          0.64 div   EV  -0.83 div  (-57% ROI)  P(profit) 4%
  sale patient        1.49 div   EV       3 ex  (+2% ROI)  P(profit) 23%
  batch of  20 cash outlay      median  29.01 div  p90 bankroll needed  31.93 div
  batch of  20 floor    profit p5 -20.97 div  median -18.07 div  p95  -6.50 div  P(batch>0) 2%
  batch of  20 patient  profit p5 -10.10 div  median  -2.12 div  p95  23.46 div  P(batch>0) 40%
  funnel exits:
     37.6%  gate1_suffix:brick       avg cost  1.23 div  floor     19 ex ( 10% rev)  patient     53 ex ( 11% rev)
     21.4%  gate2_prefix:brick       avg cost  1.54 div  floor     44 ex ( 12% rev)  patient  0.98 div ( 14% rev)
     16.7%  gate1_suffix:mid         avg cost  1.23 div  floor     45 ex ( 10% rev)  patient  1.00 div ( 11% rev)
     16.6%  gate2_prefix:mid         avg cost  1.54 div  floor  0.86 div ( 23% rev)  patient  2.20 div ( 24% rev)
      7.6%  finished                 avg cost  2.80 div  floor  3.80 div ( 46% rev)  patient  7.67 div ( 39% rev)
  ...
  Based on estimates, not game data (see estimates.py):
  estimate well_split (likely): One Well of Souls choice is always a Desecrated-only mod and each other choice is one 8% of the time.
  ...
```

### 2. Solve a single craft with the exact MDP optimizer

```bash
poe2-craftsim solve targets/attack_ring_day3.json

# Include 3-to-1 Reforging Bench recycling (amortizes uncorrupted base restarts by 2/3)
# and/or off-meta partial-hit resale bailout in solve, markov, run, compare, or stops:
poe2-craftsim solve targets/attack_ring_day3.json --recycle-3-to-1 --bailout-value 25
poe2-craftsim run recipes/keyson_day3_attack_nolight.json --n 20000 --recycle-3-to-1 --bailout-value 25
```

Computes the optimal expected cost `V*`, compares against trade `buy_price`, prints the optimal move at every reachable state, and rolls out 10,000 crafts to report `p10 / median / p90 / p95` cost variance.

### 3. Check exact next-step odds (supports pasted `Ctrl+C` items)

```bash
poe2-craftsim odds \
  --mods "Adds 4 to 55 Lightning Damage to Attacks; +34% to Fire Resistance; 17% increased Rarity of Items found" \
  --target all_res,ltng_res,cold_res --max-tier 2 --side suffix --prices data/prices_day3.json

# Mod-blocking delta, 63%/80%/90% confidence tries, 50/50 side-split, and Omen of Greater Exaltation
poe2-craftsim odds --target all_res --max-tier 1 --side suffix --block accuracy,light_radius --prices data/prices_day3.json

# Find optimal item level minimizing mod-pool dilution traps on any pool
poe2-craftsim sweetspot --target all_res --max-tier 1 --side suffix
```

```text
action                                                  P(hit)    1/P   63/80/90%      step    EV hit  90% cost  basis
Greater Exalted Orb + Dextral                          13.95%    7.2     7/11/16      7 ex     50 ex  0.93 div  mod data
Exalted Orb + Dextral                                   6.92%   14.5    14/23/33      5 ex  0.60 div  1.38 div  mod data
Tul's Catalyst (20%) + Catalysing + Greater Exalted Or 28.67%    3.5       3/5/7  0.56 div  1.95 div  3.91 div  estimate
Preserved Collarbone (suffix) + Dextral Necro          13.02%    7.7     8/12/17  0.64 div  4.93 div 10.91 div  estimate
```

### 4. Exact absorbing Markov chains & stop-and-sell counterfactuals (`markov`, `stops`)

```bash
# Check whether stopping & selling at Gate #1 / Gate #2 beats pushing on any funnel recipe
poe2-craftsim stops recipes/keyson_day3_prefix_first.json --n 20000 --seed 42

# Solve an explicit (Q, R) absorbing Markov chain analytically (N = (I - Q)^-1)
poe2-craftsim markov chains/attack_ring_markov.json
```

### 5. Multi-slot Craft of Exile 2 pool ingester & live `poe.ninja` prices

```bash
# Pull CoE2 upstream data and slice ANY PoE 2 slot (amulets, wands, bows, gloves, jewels, focuses...)
poe2-craftsim fetch-coe2 --out data/coe2_data.json
poe2-craftsim ingest-slot --list
poe2-craftsim ingest-slot "Solar Amulet" --ilvl 82 --out data/amulet_pool.json

# Sweep a single currency across 0.5x..3.0x to find exact breakeven
poe2-craftsim sensitivity recipes/keyson_day3_attack_nolight.json --currency "Greater Essence of Opulence"

# Fetch live PoE 2 1.0 exchange rates (Currency, Expedition Fluxes, Forgemarks, Ritual omens, Abyss bones, Breach catalysts, Essences)
poe2-craftsim fetch-prices --league "Conquerors of Wraeclast" --out data/prices_live.json
poe2-craftsim run recipes/keyson_day3_attack_nolight.json --prices data/prices_live.json
```

---

## What is exact and what is an estimate

The maths is exact, but some of its inputs are not in the game files. The `basis` column says which kind a row is:

- **mod data**: only mod tiers, groups and limits from the game, with the mod weights that poe2db.tw and Craft of Exile publish.
- **estimate**: also uses a number that players or other tools worked out, such as the Well of Souls split,
  the catalyst multiplier, or which side a plain Exalt picks. A footer names each one and says how sure it is.

All of these numbers are in [`estimates.py`](src/poe2_craftsim/estimates.py), each with its source and confidence,
so a better measurement means changing one line. Built-in fallback prices are there too.

---

## PoE 2 (1.0.1) Mechanics Modeled

| Mechanic | Implementation |
|---|---|
| **PoE 2 1.0 Resistance Fluxes (`op_flux`)** | Models `Blazing`, `Chilling`, `Crackling`, and `Void Flux` resistance swaps with exact 1.0.1 8→6 Elemental-to-Chaos tier mapping, duplicate-family guard, fractured guard, `(crafted)` ignore guard, `corrupted` guard, and `ilvl` cap enforcement. |
| **PoE 2 1.0 / 1.0.1 Forgemarks (`op_forgemark`, `op_reveal_forgemark`)** | Models `Scarlet/Incurable/Undying Hide`, `Vermilion/Auric/Eternal Gold`, `Crimson/Sanguine/Sovereign Iron`, `Raw Bloodstone` (Jewels), and Upgrading Forgemarks (`Sanguar Thread/Oil/Resin`, `ilvl <= 35`, `+1` tier upgrade). Enforces exact slot eligibility, base `ilvl <= 64` ceiling, Greater/Perfect `min_ilvl` 35/50, Desecrated-tag clearing, multi-veil stacking (Forgemarks + up to 1 Bloodvial), and single simultaneous Fractured Reveal. |
| **PoE 2 1.0.1 Bloodvials (`op_bloodvial`)** | Models `Bloodvial of Eldra / Rithva / Sevira / Komaki` and `Bloodstone of Sevira` (Jewels), swapping a non-fractured suffix for a Fractured Bloodmark via 3-option distinct-family Reforging Bench reveal with strict 1.0.1 slot, faction-tag (`conquerors_*_mod`), and `ilvl` guards: **Eldra** (`ilvl >= 65`, Armour + **Shield, Focus, Buckler** added in 1.0.1), **Rithva** (`ilvl >= 65`, Amulets & Rings), **Sevira** (`ilvl >= 65`, drop level 75, Amulets & Belts), **Komaki** (`ilvl >= 65`, Weapons including Sceptres), and **Bloodstone of Sevira** (Jewels). |
| **poe2db 1.0 / 1.0.1 Multi-Slot Adapter (`poe2db.py`)** | Zero-dep `load_poe2db_pool` / `poe2db_slot_to_pool_dict` converts all PoE 2 slots directly into `Pool` objects preserving exact per-tier Catalyst `ImplicitTags`, Desecrated Abyssal Lord factions (`ulaman`/`amanamu`/`kurgal`), Bloodmark faction tags, multi-outcome Essences, and Sceptre `Puppet Master`, plus double-scale-safe `apply_patch_1_0_1_adjustments(...)` for 1.0.1 jewellery mod buffs (Ring `% inc Fire/Cold/Lightning/Chaos Damage` 6 tiers `12-14`..`35-40` & `+50%` weight; Amulet `% inc Spell Damage` `14-18`..`42-48`; Ring/Amulet `Cast Speed` `+25%` weight & `Life Regeneration` `-20%` weight). |
| **Mod Groups** | An item never holds two mods from one game mod group, whatever the pool calls them. A mod in two groups, such as `+# to Strength and Dexterity`, excludes every mod in either one. |
| **Corrupted & Fractured Items** | No orb, omen, bone, essence or catalyst changes a Corrupted item. Divine Orbs skip Fractured mods. |
| **Minimum Modifier Level** | Verified PoE 2 1.0 / 1.0.1 floors: `Greater/Perfect Transmute & Augment = 44 / 70`, `Greater/Perfect Regal / Exalt / Chaos / Forgemark = 35 / 50`, `Ancient Bone = 40` (requires `ilvl >= 40`), `Gnawed Bone / Base Forgemark max_ilvl = 64`, `Sanguar Upgrading Forgemark max_ilvl = 35`, with PoE 2's **Family Retention rule** (if no tier of a family meets the floor, the highest rollable tier stays in the pool). |
| **Catalysts & `Omen of Catalysing Exaltation`** | All 13 Jewellery Catalysts (incl. `Necrotic Catalyst` for Minions) and 13 `Refined` Jewel Catalysts; per-orb quality gain `round(clamp(30 * e^(-ilvl/30) - 0.3, 1, 20))` (20% chance `1→2`); weight boost `1 + 0.2*q` up to 20% (`5.0×`), `+0.12/%` above 20% (`7.4×` at 40%); floor-rounded quality stat scaling; freely combines with `Greater`/`Perfect Exalt` and `Sinistral`/`Dextral Exaltation`. |
| **Desecration (Well of Souls)** | One model (`well.py`) for the engine, the odds and the solver: 3 choices drawn by weight that never share a mod group. A plain bone always offers 1 Desecrated-only mod, and each other choice is one 8% of the time (estimate). Lord omens (`Sovereign`/Ulaman, `Liege`/Amanamu, `Blackblooded`/Kurgal) offer that Lord's mods first; if he has fewer than 3, ordinary mods fill the rest (estimate). They work on Preserved/Ancient Collarbone & Jawbone (Jewellery, Quivers, and Weapons including Swords, Traps, and Daggers fixed in 1.0.1 — never Rib, Cranium or Gnawed bones). `Omen of Abyssal Echoes` is always consumed upfront on reveal once activated; `Omen of Light` retries remove only the desecrated mod. Note: Atlas `Armaments of Evil` (1.0.1) adds a multichoice drop option for Tier 5 Abyssal Rares with normal maximum sockets (`1S` Gloves/Boots/Helms, `2S` Body Armour — NOT Exceptional `+1`-socket `2S`/`3S` bases) so players who want non-Desecrated T5 rares can opt out of forced Desecration. |
| **Essences & Alloys** | **ALL Essences** (Lesser, Normal, Greater, Perfect, Corrupted, and 1.0.1 Sanguar-exclusive `Essence of the Sanguar` [Wands & Staves, Suffix i63 `20-30%`] / `Bloodbound Essence` [14 Martial Weapons incl. Traps, Suffix i63 `21-27%`]) & Verisium Alloys stamp `{ Crafted }` and consume the 1/1 Crafted mod cap (expandable to 2 via `Astrid's Creativity`). Lesser/Normal/Greater upgrade Normal/Magic→Rare; Perfect/Corrupted/Sanguar/Alloy swap one mod on a Rare item respecting `Sinistral`/`Dextral Crystallisation`. `Essence of the Breach` (Rings & Amulets, Prefix i72) adds `{ Fractured, Crafted }` `+20% to Maximum Quality` (self-fracturing; unlocks 40% on standard bases and 60% on Breach Ring). |
| **Alchemy, Chaos, Annul, Whittling, Fracturing** | Patch 0.5 `Orb of Alchemy` upgrades Normal or wipes Magic → 4-mod Rare (`Sinistral`/`Dextral Alchemy` supported). `Omen of Whittling` pairs with Chaos Orb (removes lowest-ilvl non-fractured mod + rolls replacement). `Fracturing Orb` enforces `>= 4` fracturable (non-desecrated, non-unrevealed) explicit mods. Legacy `homogenise=True` (removed in Patch 0.4) emits a deprecation warning. |
| **3-to-1 Reforging Recovery & Bailout** | `effective_restart_cost_with_3_to_1` amortizes uncorrupted bricked base restarts by `2/3` (every 3 bricks of the same base & ilvl reforge into 1 fresh base, saving up to 33.3% on expensive `i82+` / Breach / Ancestral bases; corrupted bricks are guarded as ineligible). `effective_bailout_value` takes the better of 3-to-1 salvage vs. off-meta partial-hit trade resale (`--recycle-3-to-1`, `--bailout-value`, and `partial_hit_resale`) across `solve_mdp`, `evaluate_markov_recipe`, and `simulate`. |
| **Special Ring, Jewel & 1.0.1 Bases** | `Gold`, `Prismatic`, `Amethyst`, `Breach` (40% cap), `Refined Breach` (45% cap), `Dusk` (4P/2S), `Gloam` (2P/4S), `Penumbra` (5P/1S), `Tenebrous` (1P/5S), `Kinetic`, `Two-Stone`, `Lament Amulet` (2P/3S), Jewels (2P/2S, `Preserved Cranium`), plus 1.0.1 `Enriched Crimson Amulet` (`1.5–3%` Life Regen/s), `Enriched Bloodstone Amulet` (`5–7%` inc Max Life), and `Bat Idol` (`Limited to: 1`, Boots/Sceptre) metadata (`PATCH_1_0_1_ITEMS`). |

---

## Repo Layout

```text
src/poe2_craftsim/
  model.py    # Item, Mod, Pool, Valuer, exact catalyst & min-ilvl math, Ctrl+C parser
  estimates.py # Every number that is not in the game data, with source and confidence, and fallback prices
  well.py     # Well of Souls: what a bone offers, as exact odds and as random draws
  ops.py      # Full crafting engine (orbs, omens, essences/alloys, desecrate, gates)
  exact.py    # Public import path for well.py and the four exact-math modules below
  odds.py     # Exact single-step hit probabilities & mod-blocking maths
  next_action.py # Ranks the next crafting actions by exact odds and cost
  sweetspot.py # Cheapest item level for a target mod
  mdp.py      # Bellman MDP single-craft solver & policy rollout
  mdp_alchemy.py # Normal/Magic Transmutation & Patch 0.5/1.0 Orb of Alchemy MDP transitions
  mdp_ssp.py  # Exact SCC-decomposed Policy Iteration solver for single-craft MDPs
  markov.py   # Exact absorbing Markov chain (Q, R) solver & stop-point counterfactuals
  coe2.py     # Craft of Exile 2 upstream multi-slot fetcher & pool ingester
  sim.py      # Profit-craft Monte Carlo batch funnel runner & sensitivity sweeps
  poe2db.py   # Zero-dependency poe2db.tw 1.0 ModsView multi-slot adapter
  prices.py   # Zero-dependency poe.ninja PoE 2 1.0 exchange fetcher (incl. Expedition Fluxes & Forgemarks)
  cli.py      # Unified CLI (run, compare, trace, odds, sweetspot, solve, markov, stops, sensitivity, value, fetch-prices, fetch-coe2, ingest-slot)
tools/        # check.py runs every check; build_ring_pool.py writes data/ring_pool.json from mod data
data/         # PoE 2 ring mod pool, day-3 & mid-league prices, dual floor/patient value tables
recipes/      # Profit-craft funnel recipes (Keyson Day 3-5 attack rings, MF Gold Rings)
targets/      # Single-craft MDP target specs
chains/       # Explicit absorbing Markov chain (Q, R) state-machine recipes
tests/        # Unit, exact-vs-MC invariant, MDP-vs-rollout, Markov, CoE2, and CLI smoke tests
tests/golden/ # Crafting cases with exact answers that any engine can replay (see its README)
```

## Checks

```bash
python tools/check.py
```

This runs the linter, all tests and the example commands. CI runs the same file. It needs [uv](https://docs.astral.sh/uv/)
for the linter. See [CONTRIBUTING.md](CONTRIBUTING.md) before changing mechanics or data.

## License

MIT — see [LICENSE](LICENSE). Not affiliated with Grinding Gear Games.
