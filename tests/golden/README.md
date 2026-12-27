# Golden crafting cases

These files are sets of Path of Exile 2 (1.0.1) crafting questions with exact answers.
Any crafting engine, in any language, can replay them to check itself. This repo does so in
`tests/test_golden_crafting.py`.

| File | Cases | Covers |
|---|---|---|
| `crafting_golden_v1.json` | 36 | Exalts, mod groups, level floors, catalysts, bones, Annulment, Chaos and Whittling |
| `crafting_golden_v2.json` | 10 | Mods in two groups, Lord omens with exactly 3 mods left, more currencies on Corrupted items |

Replay both: v2 adds to v1 and does not replace it. A published file never changes.

The answers do not come from this library. `generate_crafting_golden_v1.py` and `..._v2.py` work each one out twice
from raw mod data, by hand arithmetic and by brute force over every draw, and stop if they differ.
They never import `poe2_craftsim`.

## File layout

| Key | Meaning |
|---|---|
| `format`, `version` | `poe2-crafting-golden`, and `1` or `2`. Both versions have the same fields. |
| `source` | Name and SHA-256 of the full mod export the pools were cut from. |
| `pools` | The mod data the cases use, one entry per slot, embedded so nothing else is needed. |
| `cases` | The questions and answers. |

### Pools

Each pool keeps the layout of `poe2db_1_0.json`: `prefix`, `suffix`, `desecrated_prefix`, `desecrated_suffix`.
A row in `prefix` or `suffix` is one mod group: `family` is the group name and `tiers` lists its mods,
each with `ilvl` (modifier level), `weight` and `str` (mod text). A tier's own `tags`, when present,
replace the group's `tags`, even when empty.

`sha256` is the hash of the other four keys, written as compact JSON with sorted keys, UTF-8, no ASCII escaping.

### Cases

| Key | Meaning |
|---|---|
| `id` | Stable name. |
| `pool` | Which pool the item rolls from. |
| `item` | `base`, `rarity`, `item_level`, `corrupted`, `quality` (catalyst, its tag, percent) and `mods`. |
| `item.mods[]` | `side`, `group`, `ilvl` and `text` find the mod in the pool. Also `fractured` and `desecrated`. |
| `action` | `currency` (in v2 also `Orb of Alchemy`, `Divine Orb` and catalysts), `omens`, and `min_modifier_level`, the currency's floor (0 for none). |
| `event`, `query` | What is counted; see below. |
| `expect` | Either `probability` (exact fraction) with `value` (the same as a float), or `legal`. |
| `arithmetic` | The sum behind the probability. Its weights can be added up from the pool. |
| `rule`, `source` | The game rule in one line, and where the rule or the weights come from. |

`event` is one of:

- `adds`: at least one mod added by the currency matches `query`.
- `offers`: at least one of the three Well of Souls choices matches `query`.
- `removes`: the mod the currency removes matches `query`.

A mod matches `query` when its group is in `groups`, its level is at least `min_ilvl` (if given) and its
text contains `text_contains` (if given).

A `group` such as `Strength|Dexterity` means the mod is in both groups. No v1 case holds or rolls one.

With `"legal": false` the currency cannot be used on the item and must change nothing.

## Rules used

- A mod's chance is its weight over the total weight of every mod that can roll.
- A mod can roll when its level is at most the item level and the item holds no mod from its group.
- A mod in two groups blocks both, and nothing more: `Strength|Dexterity` leaves `Intelligence` alone.
- With a floor, only mods at or above it roll. A group with none keeps its highest rollable tier.
- Two mods are drawn one after another. The first one's whole group is gone for the second.
- A catalyst multiplies the weight of mods with its tag by `1 + 0.2 * q` up to 20% quality, then `+ 0.12` per extra 1%.
- A normal Rare has 3 prefixes and 3 suffixes.

The catalyst multiplier is Craft of Exile 2's published formula, the same source this library uses. Those
three cases check the arithmetic around it; they are not separate proof of the multiplier.
The two-group cases in v2 rest on a rule that is likely rather than proven; their `source` gives the evidence.

## Left out on purpose

- A plain Exalt with both sides open. How the game picks the side is not in the data, so every Exalt case fixes the side.
- Plain bones at item level 65 or more. The game hides the weights of Desecrated mods. Lord cases either
  show every mod, so weights do not matter, or say that they assume equal weights.
- What fills the empty Well choices when a Lord has fewer than 3 mods.

## Rebuilding

    python tests/golden/generate_crafting_golden_v2.py path/to/poe2db_1_0.json

For new cases, copy the newest generator to the next version, replace the cases in `build`, and run the
tests. Do not edit the JSON by hand: a test compares it with the generator.
