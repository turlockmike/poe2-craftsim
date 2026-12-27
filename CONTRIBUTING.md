# Working on poe2-craftsim

Run `python tools/check.py` before every commit. It is everything CI runs.

## Rules

- **PoE 2 1.0 is the only supported version.** Remove code for older versions instead of keeping both.
- **Derive mods, odds and limits from game data.** Never write mod lists or hit rates into the code.
- **A number that is not in the game data goes in `estimates.py`**, with its source and confidence. Results that use it
  carry its key in `estimates`, which makes the command line print "estimate". There is no other place for such numbers.
- **One model per mechanic.** The engine (`ops.py`), the odds and the solver must share it, as they share `well.Well`.
- **Mod groups decide what can roll together**, not family names. Use `Item.excluded_families()` and `mod_groups()`.
- Fix a bug with a test that fails without the fix.
- This repo is public: no personal paths, account names or addresses.

## Data

`data/ring_pool.json` is written by a tool. Change the tool, not the file:

    python tools/build_ring_pool.py path/to/poe2db_1_0.json

The input is a poe2db.tw export with one entry per item slot. Only the `bases` table in the output is edited by hand.
Other slots need no file: `load_poe2db_pool(path, "Amulet")` reads them straight from the export.

## Golden cases

`tests/golden` holds crafting questions with exact answers that other projects replay too. Their format and rules are in
[its README](tests/golden/README.md). A published file never changes: add a new version for new cases. Only add a case
when the rule is settled; anything that depends on an estimate stays out.
