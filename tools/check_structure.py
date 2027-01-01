#!/usr/bin/env python3
"""Programmatic structural & low-entropy quality gate for poe2-craftsim.

Enforces the engineering contracts documented in CONTRIBUTING.md:
  1. Production .py file size budget (src/, tools/: <= 800 lines; legacy ratchet may only shrink)
  2. Test .py file size budget (tests/: <= 1,000 lines; legacy ratchet may only shrink)
  3. Production function length budget (AST-exact <= 100 lines; legacy ratchet may only shrink)
  4. Production function parameter budget (AST-exact <= 8 positional+keyword args; ratcheted)
  5. Zero external runtime dependencies in src/poe2_craftsim/ (stdlib + internal only)
  6. Undocumented `# noqa` ratchet (src/, tools/) and zero bare `except:` clauses
  7. Strict module layering boundaries (pure offline math decoupled from CLI and network)
  8. Public-repo hygiene across all tracked files (zero personal paths, LAN IPs, session cookies)

Usage:
    python tools/check_structure.py                 # Run all checks (exit 1 on any violation)
    python tools/check_structure.py --summary       # Print structural debt summary
    python tools/check_structure.py --tighten       # Ratchet down improved legacy entries
    python tools/check_structure.py --init-ratchet  # Bootstrap tools/structure-ratchet.json
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import pathlib
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
RATCHET_PATH = REPO_ROOT / "tools" / "structure-ratchet.json"

MAX_PROD_FILE_LINES = 800
MAX_TEST_FILE_LINES = 1000
MAX_PROD_FN_LINES = 100
MAX_PROD_FN_PARAMS = 8

INTERNAL_PKG = "poe2_craftsim"
STDLIB_MODULES: frozenset[str] = frozenset(sys.stdlib_module_names)

# Strict layering boundaries inside src/poe2_craftsim/ (module stem -> forbidden targets).
# Targets match internal submodule names (via relative or poe2_craftsim.* imports) or stdlib
# top-level modules (e.g. "urllib" keeps network IO strictly inside prices.py and coe2.py).
LAYER_FORBIDDEN_IMPORTS: dict[str, tuple[frozenset[str], str]] = {
    "estimates": (
        frozenset({
            "cli", "sim", "mdp", "prices", "coe2", "ops", "model",
            "markov", "well", "odds", "next_action", "sweetspot", "exact", "poe2db", "urllib",
        }),
        "estimates.py must remain a pure leaf module with zero domain/CLI/network imports",
    ),
    "model": (
        frozenset({"cli", "sim", "mdp", "prices", "coe2", "ops", "markov", "urllib"}),
        "model.py must remain pure offline domain state decoupled from ops/solvers/CLI/network",
    ),
    "ops": (
        frozenset({"cli", "prices", "coe2", "sim", "mdp", "urllib"}),
        "ops.py must remain pure offline crafting mechanics decoupled from CLI/network/solvers",
    ),
    "well": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "well.py must remain pure offline math decoupled from CLI/network",
    ),
    "odds": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "odds.py must remain pure offline math decoupled from CLI/network",
    ),
    "next_action": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "next_action.py must remain pure offline math decoupled from CLI/network",
    ),
    "sweetspot": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "sweetspot.py must remain pure offline math decoupled from CLI/network",
    ),
    "mdp": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "mdp.py must remain pure offline solver math decoupled from CLI/network",
    ),
    "mdp_alchemy": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "mdp_alchemy.py must remain pure offline solver math decoupled from CLI/network",
    ),
    "mdp_ssp": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "mdp_ssp.py must remain pure offline solver math decoupled from CLI/network",
    ),
    "markov": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "markov.py must remain pure offline solver math decoupled from CLI/network",
    ),
    "sim": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "sim.py must remain pure offline simulation decoupled from CLI/network",
    ),
    "exact": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "exact.py must remain pure offline math decoupled from CLI/network",
    ),
    "poe2db": (
        frozenset({"cli", "prices", "coe2", "urllib"}),
        "poe2db.py must remain a pure offline data adapter decoupled from CLI/network",
    ),
}

# Match noqa directives and check whether an inline explanation follows the optional code list.
NOQA_TOKEN_RE = re.compile(
    r"#\s*noqa\b(?:\s*:\s*[A-Za-z]+\d+(?:\s*,\s*[A-Za-z]+\d+)*)?(.*)$",
    re.IGNORECASE,
)
NOQA_REASON_PREFIX_RE = re.compile(r"#\s*(?:noqa-reason|allow)\s*:\s*\S", re.IGNORECASE)

# Built dynamically so this checker itself never embeds literal personal paths or cookie names.
HYGIENE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal user path", re.compile(r"[A-Za-z]:[/\\]Users[/\\]m" + r"icha\b", re.IGNORECASE)),
    ("personal workspace path", re.compile(r"[A-Za-z]:[/\\]work" + r"space\b", re.IGNORECASE)),
    ("private LAN IP", re.compile(r"\b192\.1" + r"68\.\d{1,3}\.")),
    ("session cookie", re.compile(r"\bPOESES" + r"SID\b", re.IGNORECASE)),
)

HYGIENE_FAST_RE = re.compile(
    "|".join(f"(?:{p.pattern})" for _, p in HYGIENE_PATTERNS),
    re.IGNORECASE,
)

SKIP_WALK_DIRS = frozenset({".git", "__pycache__", ".venv", ".pytest_cache", "dist", "build"})


@dataclass
class FileMetrics:
    rel_path: str
    is_test_file: bool
    is_pkg_src: bool
    total_lines: int
    long_fns: dict[str, int] = field(default_factory=dict)
    many_param_fns: dict[str, int] = field(default_factory=dict)
    undocumented_noqa: int = 0
    bare_excepts: list[str] = field(default_factory=list)
    external_imports: list[str] = field(default_factory=list)
    layer_violations: list[str] = field(default_factory=list)


def _count_params(args: ast.arguments, is_method: bool) -> int:
    """Count caller-visible positional + keyword parameters (excluding self/cls on methods)."""
    positional = list(args.posonlyargs) + list(args.args)
    if is_method and positional and positional[0].arg in ("self", "cls"):
        positional = positional[1:]
    return len(positional) + len(args.kwonlyargs)


def _collect_fn_metrics(tree: ast.AST) -> tuple[dict[str, int], dict[str, int]]:
    """Collect AST-exact function lengths (> budget) and parameter counts (> budget)."""
    long_fns: dict[str, int] = {}
    many_params: dict[str, int] = {}
    seen_names: dict[str, int] = {}

    def visit(node: ast.AST, scope: tuple[str, ...], in_class: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, scope + (child.name,), True)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                base_name = ".".join(scope + (child.name,))
                seen_names[base_name] = seen_names.get(base_name, 0) + 1
                qual = base_name if seen_names[base_name] == 1 else f"{base_name}#{seen_names[base_name]}"

                end_ln = child.end_lineno or child.lineno
                length = end_ln - child.lineno + 1
                if length > MAX_PROD_FN_LINES:
                    long_fns[qual] = length

                n_params = _count_params(child.args, is_method=in_class)
                if n_params > MAX_PROD_FN_PARAMS:
                    many_params[qual] = n_params

                visit(child, scope + (child.name,), False)
            else:
                visit(child, scope, in_class)

    visit(tree, (), False)
    return long_fns, many_params


def _count_undocumented_noqa(text: str, lines: list[str]) -> int:
    """Count `# noqa` comments lacking an inline reason or preceding `# noqa-reason:`/`# allow:` line."""
    if "noqa" not in text.lower():
        return 0
    count = 0
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except tokenize.TokenError:
        return 0

    for tok in tokens:
        if tok.type != tokenize.COMMENT:
            continue
        m = NOQA_TOKEN_RE.search(tok.string)
        if not m:
            continue
        tail = m.group(1).strip()
        # Documented inline forms: `# noqa: E402 -- reason`, `# noqa: E402 # reason`, `# noqa: E402 (reason)`.
        has_inline_reason = bool(tail) and any(ch.isalnum() for ch in tail)
        prev_line = lines[tok.start[0] - 2] if tok.start[0] >= 2 else ""
        has_prev_reason = bool(NOQA_REASON_PREFIX_RE.search(prev_line))
        if not has_inline_reason and not has_prev_reason:
            count += 1
    return count


def _iter_import_targets(tree: ast.AST) -> list[tuple[int, str, str | None]]:
    """Return `(lineno, top_level_or_pkg, internal_submodule)` for every import in AST."""
    results: list[tuple[int, str, str | None]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                top = parts[0]
                sub = parts[1] if top == INTERNAL_PKG and len(parts) > 1 else None
                results.append((node.lineno, top, sub))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    sub = node.module.split(".")[0]
                    results.append((node.lineno, INTERNAL_PKG, sub))
                else:
                    for alias in node.names:
                        results.append((node.lineno, INTERNAL_PKG, alias.name.split(".")[0]))
            elif node.module:
                parts = node.module.split(".")
                top = parts[0]
                sub = parts[1] if top == INTERNAL_PKG and len(parts) > 1 else None
                if top == INTERNAL_PKG and sub is None:
                    for alias in node.names:
                        results.append((node.lineno, INTERNAL_PKG, alias.name.split(".")[0]))
                else:
                    results.append((node.lineno, top, sub))
    return results


def analyze_python_file(path: pathlib.Path, repo_root: pathlib.Path) -> FileMetrics:
    rel = path.relative_to(repo_root).as_posix()
    parts = pathlib.PurePosixPath(rel).parts
    is_test = bool(parts) and parts[0] == "tests"
    is_pkg_src = len(parts) >= 2 and parts[0] == "src" and parts[1] == INTERNAL_PKG

    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    metrics = FileMetrics(
        rel_path=rel,
        is_test_file=is_test,
        is_pkg_src=is_pkg_src,
        total_lines=len(lines),
    )
    if is_test:
        return metrics

    tree = ast.parse(text, filename=rel)
    metrics.long_fns, metrics.many_param_fns = _collect_fn_metrics(tree)
    metrics.undocumented_noqa = _count_undocumented_noqa(text, lines)

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            metrics.bare_excepts.append(f"{rel}:{node.lineno}: bare `except:` is forbidden; catch a specific exception")

    if is_pkg_src:
        mod_stem = path.stem
        layer_rule = LAYER_FORBIDDEN_IMPORTS.get(mod_stem)
        for lineno, top, sub in _iter_import_targets(tree):
            if top != INTERNAL_PKG and top not in STDLIB_MODULES:
                metrics.external_imports.append(
                    f"{rel}:{lineno}: external dependency `{top}` is forbidden in {INTERNAL_PKG} (stdlib only)"
                )
            if layer_rule is not None:
                forbidden, reason = layer_rule
                if top in forbidden or (sub is not None and sub in forbidden):
                    bad = sub if (sub is not None and sub in forbidden) else top
                    metrics.layer_violations.append(
                        f"{rel}:{lineno}: forbidden import `{bad}` ({reason})"
                    )

    return metrics


def _tracked_files(repo_root: pathlib.Path) -> list[pathlib.Path]:
    if (repo_root / ".git").exists():
        done = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            capture_output=True,
        )
        if done.returncode == 0:
            raw = done.stdout.decode("utf-8", errors="replace")
            return [repo_root / p for p in raw.split("\0") if p and (repo_root / p).is_file()]

    files: list[pathlib.Path] = []
    for p in sorted(repo_root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(repo_root).parts
        if any(part in SKIP_WALK_DIRS for part in rel_parts):
            continue
        if p.name == "AGENTS.md":
            continue
        files.append(p)
    return files


def check_hygiene(repo_root: pathlib.Path) -> list[str]:
    """Ensure tracked files contain zero personal paths, LAN IPs, or session cookies."""
    errors: list[str] = []
    for path in _tracked_files(repo_root):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if not HYGIENE_FAST_RE.search(text):
            continue
        rel = path.relative_to(repo_root).as_posix()
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pattern in HYGIENE_PATTERNS:
                if pattern.search(line):
                    errors.append(f"HYGIENE: {rel}:{lineno}: forbidden {label} in tracked file")
    return errors


def discover_python_files(repo_root: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for folder in ("src", "tools", "tests"):
        base = repo_root / folder
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            if any(part in SKIP_WALK_DIRS for part in p.relative_to(repo_root).parts):
                continue
            files.append(p)
    return files


def build_ratchet_from_metrics(all_metrics: list[FileMetrics]) -> dict[str, Any]:
    prod_files: dict[str, int] = {}
    test_files: dict[str, int] = {}
    long_fns: dict[str, dict[str, int]] = {}
    many_params: dict[str, dict[str, int]] = {}
    undoc_noqa: dict[str, int] = {}

    for m in sorted(all_metrics, key=lambda x: x.rel_path):
        if m.is_test_file:
            if m.total_lines > MAX_TEST_FILE_LINES:
                test_files[m.rel_path] = m.total_lines
            continue
        if m.total_lines > MAX_PROD_FILE_LINES:
            prod_files[m.rel_path] = m.total_lines
        if m.long_fns:
            long_fns[m.rel_path] = dict(sorted(m.long_fns.items()))
        if m.many_param_fns:
            many_params[m.rel_path] = dict(sorted(m.many_param_fns.items()))
        if m.undocumented_noqa > 0:
            undoc_noqa[m.rel_path] = m.undocumented_noqa

    return {
        "schema_version": 1,
        "budgets": {
            "max_prod_file_lines": MAX_PROD_FILE_LINES,
            "max_test_file_lines": MAX_TEST_FILE_LINES,
            "max_prod_fn_lines": MAX_PROD_FN_LINES,
            "max_prod_fn_params": MAX_PROD_FN_PARAMS,
        },
        "legacy_prod_file_lines": prod_files,
        "legacy_test_file_lines": test_files,
        "legacy_long_fns": long_fns,
        "legacy_many_param_fns": many_params,
        "legacy_undocumented_noqa": undoc_noqa,
    }


def _tighten_int_map(old_m: dict[str, int], cur_m: dict[str, int]) -> dict[str, int]:
    """Keep only keys present in both old and current, taking min (never raises or adds caps)."""
    res: dict[str, int] = {}
    for k, cur_v in cur_m.items():
        if k in old_m:
            res[k] = min(old_m[k], cur_v)
    return dict(sorted(res.items()))


def _tighten_nested_map(
    old_m: dict[str, dict[str, int]],
    cur_m: dict[str, dict[str, int]],
) -> dict[str, dict[str, int]]:
    res: dict[str, dict[str, int]] = {}
    for rel, cur_inner in cur_m.items():
        if rel not in old_m:
            continue
        tight = _tighten_int_map(old_m[rel], cur_inner)
        if tight:
            res[rel] = tight
    return dict(sorted(res.items()))


def tighten_ratchet(existing: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Never raise a cap or add new legacy entries; only shrink or drop resolved debt."""
    return {
        "schema_version": 1,
        "budgets": dict(current["budgets"]),
        "legacy_prod_file_lines": _tighten_int_map(
            existing.get("legacy_prod_file_lines", {}),
            current["legacy_prod_file_lines"],
        ),
        "legacy_test_file_lines": _tighten_int_map(
            existing.get("legacy_test_file_lines", {}),
            current["legacy_test_file_lines"],
        ),
        "legacy_long_fns": _tighten_nested_map(
            existing.get("legacy_long_fns", {}),
            current["legacy_long_fns"],
        ),
        "legacy_many_param_fns": _tighten_nested_map(
            existing.get("legacy_many_param_fns", {}),
            current["legacy_many_param_fns"],
        ),
        "legacy_undocumented_noqa": _tighten_int_map(
            existing.get("legacy_undocumented_noqa", {}),
            current["legacy_undocumented_noqa"],
        ),
    }


def _check_file_budgets(
    m: FileMetrics,
    ratchet: dict[str, Any],
    errors: list[str],
    notes: list[str],
) -> None:
    if m.is_test_file:
        test_caps: dict[str, int] = ratchet.get("legacy_test_file_lines", {})
        cap = test_caps.get(m.rel_path, MAX_TEST_FILE_LINES)
        if m.total_lines > cap:
            kind = "legacy test ratchet" if m.rel_path in test_caps else f"max test file budget ({MAX_TEST_FILE_LINES})"
            errors.append(f"FILE SIZE: {m.rel_path} has {m.total_lines} lines > {cap} ({kind}). Split into focused tests!")
        elif m.rel_path in test_caps and cap - m.total_lines >= 50:
            notes.append(f"Ratchet improved: {m.rel_path} shrunk {cap} -> {m.total_lines} lines (run --tighten)")
        return

    prod_caps: dict[str, int] = ratchet.get("legacy_prod_file_lines", {})
    cap = prod_caps.get(m.rel_path, MAX_PROD_FILE_LINES)
    if m.total_lines > cap:
        kind = "legacy prod ratchet" if m.rel_path in prod_caps else f"max prod file budget ({MAX_PROD_FILE_LINES})"
        errors.append(f"FILE SIZE: {m.rel_path} has {m.total_lines} lines > {cap} ({kind}). Extract a cohesive submodule!")
    elif m.rel_path in prod_caps and cap - m.total_lines >= 50:
        notes.append(f"Ratchet improved: {m.rel_path} shrunk {cap} -> {m.total_lines} lines (run --tighten)")

    fn_caps: dict[str, int] = ratchet.get("legacy_long_fns", {}).get(m.rel_path, {})
    for fn_name, length in sorted(m.long_fns.items()):
        fcap = fn_caps.get(fn_name, MAX_PROD_FN_LINES)
        if length > fcap:
            kind = "legacy fn ratchet" if fn_name in fn_caps else f"max fn budget ({MAX_PROD_FN_LINES})"
            errors.append(f"FN LENGTH: {m.rel_path}::{fn_name} is {length} lines > {fcap} ({kind}). Decompose into helpers!")

    param_caps: dict[str, int] = ratchet.get("legacy_many_param_fns", {}).get(m.rel_path, {})
    for fn_name, count in sorted(m.many_param_fns.items()):
        pcap = param_caps.get(fn_name, MAX_PROD_FN_PARAMS)
        if count > pcap:
            kind = "legacy param ratchet" if fn_name in param_caps else f"max param budget ({MAX_PROD_FN_PARAMS})"
            errors.append(
                f"PARAM BLOAT: {m.rel_path}::{fn_name} has {count} params > {pcap} ({kind}). Group into a typed dataclass!"
            )

    noqa_cap = ratchet.get("legacy_undocumented_noqa", {}).get(m.rel_path, 0)
    if m.undocumented_noqa > noqa_cap:
        errors.append(
            f"UNDOCUMENTED NOQA: {m.rel_path} has {m.undocumented_noqa} undocumented `# noqa` > {noqa_cap}. "
            "Add `-- <reason>` or remove the suppression!"
        )


def verify_repo(
    repo_root: pathlib.Path,
    ratchet: dict[str, Any],
    precomputed: tuple[list[FileMetrics], dict[str, Any]] | None = None,
) -> tuple[list[FileMetrics], dict[str, Any], list[str], list[str]]:
    if precomputed is not None:
        all_metrics, current = precomputed
    else:
        py_files = discover_python_files(repo_root)
        all_metrics = [analyze_python_file(p, repo_root) for p in py_files]
        current = build_ratchet_from_metrics(all_metrics)

    errors: list[str] = []
    notes: list[str] = []
    for m in sorted(all_metrics, key=lambda x: x.rel_path):
        errors.extend(f"EXTERNAL IMPORT: {e}" for e in m.external_imports)
        errors.extend(f"BARE EXCEPT: {e}" for e in m.bare_excepts)
        errors.extend(f"LAYER BOUNDARY: {e}" for e in m.layer_violations)
        _check_file_budgets(m, ratchet, errors, notes)

    errors.extend(check_hygiene(repo_root))
    return all_metrics, current, errors, notes


def print_summary(all_metrics: list[FileMetrics], current: dict[str, Any]) -> None:
    print("=== Structural Debt Summary ===")
    print(f"  Python files scanned       : {len(all_metrics)}")
    print(f"  Prod files > {MAX_PROD_FILE_LINES} lines    : {len(current['legacy_prod_file_lines'])}")
    print(f"  Test files > {MAX_TEST_FILE_LINES} lines   : {len(current['legacy_test_file_lines'])}")
    print(f"  Prod fns   > {MAX_PROD_FN_LINES} lines    : {sum(len(v) for v in current['legacy_long_fns'].values())}")
    print(f"  Prod fns   > {MAX_PROD_FN_PARAMS} params     : {sum(len(v) for v in current['legacy_many_param_fns'].values())}")
    print(f"  Undocumented # noqa (prod) : {sum(current['legacy_undocumented_noqa'].values())}")
    oversized = sorted(current["legacy_prod_file_lines"].items(), key=lambda kv: -kv[1])
    if oversized:
        print("  Oversized production files:")
        for rel, ln in oversized:
            print(f"    {ln:6d}  {rel}")
    oversized_tests = sorted(current["legacy_test_file_lines"].items(), key=lambda kv: -kv[1])
    if oversized_tests:
        print("  Oversized test files:")
        for rel, ln in oversized_tests:
            print(f"    {ln:6d}  {rel}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Programmatic structural quality gate for poe2-craftsim")
    ap.add_argument("--init-ratchet", action="store_true", help="Write current baseline to tools/structure-ratchet.json")
    ap.add_argument("--tighten", action="store_true", help="Shrink tools/structure-ratchet.json to lock in improvements")
    ap.add_argument("--summary", action="store_true", help="Print structural debt summary")
    args = ap.parse_args(argv)

    py_files = discover_python_files(REPO_ROOT)
    all_metrics = [analyze_python_file(p, REPO_ROOT) for p in py_files]
    current = build_ratchet_from_metrics(all_metrics)

    if args.init_ratchet:
        RATCHET_PATH.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(
            f"Initialized {RATCHET_PATH.relative_to(REPO_ROOT).as_posix()}: "
            f"{len(current['legacy_prod_file_lines'])} oversized prod files, "
            f"{len(current['legacy_test_file_lines'])} oversized test files, "
            f"{sum(len(v) for v in current['legacy_long_fns'].values())} long prod fns, "
            f"{sum(len(v) for v in current['legacy_many_param_fns'].values())} many-param prod fns, "
            f"{sum(current['legacy_undocumented_noqa'].values())} undocumented # noqa."
        )
        return 0

    if not RATCHET_PATH.exists():
        print(f"FAIL: Missing {RATCHET_PATH.relative_to(REPO_ROOT).as_posix()}. Run with --init-ratchet once.", file=sys.stderr)
        return 1

    ratchet = json.loads(RATCHET_PATH.read_text(encoding="utf-8"))
    if args.tighten:
        ratchet = tighten_ratchet(ratchet, current)
        RATCHET_PATH.write_text(json.dumps(ratchet, indent=2) + "\n", encoding="utf-8")
        print(f"Tightened {RATCHET_PATH.relative_to(REPO_ROOT).as_posix()} cleanly.")

    all_metrics, current, errors, notes = verify_repo(REPO_ROOT, ratchet, precomputed=(all_metrics, current))

    if args.summary:
        print_summary(all_metrics, current)
    for note in notes:
        print(f"NOTE: {note}")

    if errors:
        print(f"FAIL: {len(errors)} structural violation(s) detected:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"PASS: Structural gate clean across {len(all_metrics)} Python files "
        f"(0 budget regressions, 0 external deps, 0 layer violations, 0 hygiene hits)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
