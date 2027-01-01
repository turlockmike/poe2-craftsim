# Working on poe2-craftsim

Run `python tools/check.py` before every commit. It is everything CI runs (ruff lint, structural & hygiene gate, full test suite with warnings as errors, and CLI examples).

## Rules

- **PoE 2 1.0 is the only supported version.** Remove code for older versions instead of keeping both.
- **Derive mods, odds and limits from game data.** Never write mod lists or hit rates into the code.
- **A number that is not in the game data goes in `estimates.py`**, with its source and confidence. Results that use it
  carry its key in `estimates`, which makes the command line print "estimate". There is no other place for such numbers.
- **One model per mechanic.** The engine (`ops.py`), the odds and the solver must share it, as they share `well.Well`.
- **Mod groups decide what can roll together**, not family names. Use `Item.excluded_families()` and `mod_groups()`.
- Fix a bug with a test that fails without the fix.
- This repo is public: no personal paths, account names, LAN addresses, or session cookies.

## Code Structure & Low-Entropy Engineering Standards

Structural discipline is programmatically enforced in CI and locally via `python tools/check_structure.py` (wired into `tools/check.py`).

### Hard Budgets & Extract-Before-Extending Law

| Scope | Budget | Policy |
|---|---|---|
| Production `.py` files (`src/`, `tools/`) | `<= 800` lines | Legacy files in `tools/structure-ratchet.json` may **only shrink** |
| Test `.py` files (`tests/`) | `<= 1,000` lines | Legacy files in `tools/structure-ratchet.json` may **only shrink** |
| Production `def` / `async def` (`src/`, `tools/`) | `<= 100` lines (AST-exact) | Legacy functions in ratchet may **only shrink** |
| Production function parameters | `<= 8` positional + keyword args (excl. `self`/`cls`) | Legacy signatures in ratchet may **only shrink**; group new args into typed dataclasses |
| Undocumented `# noqa` (`src/`, `tools/`) | `0` new | Explain any suppression inline (`# noqa: E402 -- <reason>`) or remove it |

- **Extract-Before-Extending:** Never add lines to a ratcheted monolith (`src/poe2_craftsim/model.py`, `src/poe2_craftsim/ops.py`, `tests/test_patch_1_0_1.py`) or a ratcheted long function. Extract a cohesive helper or submodule first, then run `python tools/check_structure.py --tighten` to lock in the improvement permanently.
- Inspect current structural debt any time with `python tools/check_structure.py --summary`.

### Hard Architectural Invariants (Zero Ratchet)

1. **Zero external runtime dependencies in `src/poe2_craftsim/`:** Every import inside `src/poe2_craftsim/` must be Python 3.11+ stdlib (`sys.stdlib_module_names`) or internal `poe2_craftsim`.
2. **Zero bare `except:` clauses** in `src/` and `tools/`. Catch specific exception types.
3. **Strict layer boundaries:** Pure offline math stays decoupled from CLI and network IO:
   - `estimates.py` is a pure leaf module (no domain, solver, CLI, or network imports).
   - `model.py` never imports `ops`, `sim`, `mdp`, `markov`, `cli`, `prices`, `coe2`, or `urllib`.
   - `ops.py` never imports `sim`, `mdp`, `cli`, `prices`, `coe2`, or `urllib`.
   - Offline math & data modules (`well`, `odds`, `next_action`, `sweetspot`, `mdp`, `markov`, `sim`, `exact`, `poe2db`) never import `cli`, `prices`, `coe2`, or `urllib` (network IO lives strictly in `prices.py` and `coe2.py`).
4. **Public-repo hygiene:** Zero personal paths, private LAN IPs, or session cookies anywhere in tracked files.

## Data

`data/ring_pool.json` is written by a tool. Change the tool, not the file:

    python tools/build_ring_pool.py path/to/poe2db_1_0.json

The input is a poe2db.tw export with one entry per item slot. Only the `bases` table in the output is edited by hand.
Other slots need no file: `load_poe2db_pool(path, "Amulet")` reads them straight from the export.

## Golden cases

`tests/golden` holds crafting questions with exact answers that other projects replay too. Their format and rules are in
[its README](tests/golden/README.md). A published file never changes: add a new version for new cases. Only add a case
when the rule is settled, or when the case itself says what it assumes.
