"""Unit tests for the programmatic structural & low-entropy quality gate (tools/check_structure.py)."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOL_PATH = REPO_ROOT / "tools" / "check_structure.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_structure_under_test", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


cs = _load_checker()


def _empty_ratchet() -> dict:
    return {
        "schema_version": 1,
        "budgets": {
            "max_prod_file_lines": cs.MAX_PROD_FILE_LINES,
            "max_test_file_lines": cs.MAX_TEST_FILE_LINES,
            "max_prod_fn_lines": cs.MAX_PROD_FN_LINES,
            "max_prod_fn_params": cs.MAX_PROD_FN_PARAMS,
        },
        "legacy_prod_file_lines": {},
        "legacy_test_file_lines": {},
        "legacy_long_fns": {},
        "legacy_many_param_fns": {},
        "legacy_undocumented_noqa": {},
    }


def _write(root: pathlib.Path, rel: str, content: str) -> pathlib.Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


class CheckStructureTests(unittest.TestCase):
    def test_clean_repo_passes_with_zero_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root, "src/poe2_craftsim/estimates.py", "X = 1\n")
            _write(root, "src/poe2_craftsim/model.py", "from .estimates import X\n\ndef ok(a, b):\n    return a + b + X\n")
            _write(root, "src/poe2_craftsim/ops.py", "from .model import ok\n\ndef step(x):\n    return ok(x, 1)\n")
            _write(root, "tools/helper.py", "import os  # noqa: F401 -- intentional re-export\n")
            _write(root, "tests/test_ok.py", "def test_one():\n    assert True\n")

            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertEqual(errors, [])

    def test_prod_and_test_file_size_budgets_and_ratchet_enforcement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root, "src/poe2_craftsim/big.py", "x = 1\n" * (cs.MAX_PROD_FILE_LINES + 5))
            _write(root, "tests/test_big.py", "x = 1\n" * (cs.MAX_TEST_FILE_LINES + 5))

            _, current, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertTrue(any("FILE SIZE: src/poe2_craftsim/big.py" in e for e in errors))
            self.assertTrue(any("FILE SIZE: tests/test_big.py" in e for e in errors))

            # Ratcheted at current size passes, but growing by even 1 line fails.
            _, _, errors_ratcheted, _ = cs.verify_repo(root, current)
            self.assertEqual(errors_ratcheted, [])

            _write(root, "src/poe2_craftsim/big.py", "x = 1\n" * (cs.MAX_PROD_FILE_LINES + 6))
            _, _, errors_grown, _ = cs.verify_repo(root, current)
            self.assertTrue(any("FILE SIZE: src/poe2_craftsim/big.py" in e for e in errors_grown))

    def test_long_function_and_parameter_bloat_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            body = "".join("    x += 1\n" for _ in range(cs.MAX_PROD_FN_LINES + 2))
            _write(
                root,
                "src/poe2_craftsim/sample.py",
                (
                    f"def too_long():\n    x = 0\n{body}    return x\n\n"
                    "def too_many(a, b, c, d, e, f, g, h, i):\n    return a\n\n"
                    "class Box:\n"
                    "    def ok_method(self, a, b, c, d, e, f, g, h):\n        return a\n"
                    "    def bad_method(self, a, b, c, d, e, f, g, h, i):\n        return a\n"
                ),
            )

            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertTrue(any("FN LENGTH: src/poe2_craftsim/sample.py::too_long" in e for e in errors))
            self.assertTrue(any("PARAM BLOAT: src/poe2_craftsim/sample.py::too_many" in e for e in errors))
            self.assertTrue(any("PARAM BLOAT: src/poe2_craftsim/sample.py::Box.bad_method" in e for e in errors))
            self.assertFalse(any("ok_method" in e for e in errors))

    def test_external_dependency_ban_in_src(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root,
                "src/poe2_craftsim/bad_dep.py",
                "import json\nimport numpy\nfrom requests import get\n",
            )
            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertTrue(any("EXTERNAL IMPORT" in e and "`numpy`" in e for e in errors))
            self.assertTrue(any("EXTERNAL IMPORT" in e and "`requests`" in e for e in errors))
            self.assertFalse(any("`json`" in e for e in errors))

    def test_bare_except_and_undocumented_noqa(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root,
                "src/poe2_craftsim/sloppy.py",
                (
                    "import os  # noqa: F401\n"
                    "import sys  # noqa: F401 -- documented reason\n"
                    "def f():\n"
                    "    try:\n"
                    "        return 1\n"
                    "    except:\n"
                    "        return 0\n"
                ),
            )
            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertTrue(any("BARE EXCEPT: src/poe2_craftsim/sloppy.py:6" in e for e in errors))
            self.assertTrue(any("UNDOCUMENTED NOQA: src/poe2_craftsim/sloppy.py has 1" in e for e in errors))

    def test_layer_boundaries_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root, "src/poe2_craftsim/estimates.py", "from . import prices\n")
            _write(root, "src/poe2_craftsim/model.py", "from .cli import main\n")
            _write(root, "src/poe2_craftsim/ops.py", "import poe2_craftsim.prices\nimport urllib.request\n")

            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertTrue(any("LAYER BOUNDARY: src/poe2_craftsim/estimates.py" in e and "`prices`" in e for e in errors))
            self.assertTrue(any("LAYER BOUNDARY: src/poe2_craftsim/model.py" in e and "`cli`" in e for e in errors))
            self.assertTrue(any("LAYER BOUNDARY: src/poe2_craftsim/ops.py" in e and "`prices`" in e for e in errors))
            self.assertTrue(any("LAYER BOUNDARY: src/poe2_craftsim/ops.py" in e and "`urllib`" in e for e in errors))

    def test_public_repo_hygiene_ban(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # Construct forbidden strings dynamically so this test file itself stays hygiene-clean.
            bad_user = "C:" + "\\Users\\" + "micha\\secret.txt"
            bad_ws = "C:" + "\\work" + "space\\notes.md"
            bad_ip = "192." + "168.1.84"
            bad_cookie = "POESES" + "SID=abc123"
            _write(root, "README.md", f"{bad_user}\n{bad_ws}\n{bad_ip}\n{bad_cookie}\n")

            _, _, errors, _ = cs.verify_repo(root, _empty_ratchet())
            self.assertEqual(len(errors), 4)
            self.assertTrue(any("personal user path" in e for e in errors))
            self.assertTrue(any("personal workspace path" in e for e in errors))
            self.assertTrue(any("private LAN IP" in e for e in errors))
            self.assertTrue(any("session cookie" in e for e in errors))

    def test_tighten_ratchet_shrinks_and_never_raises_or_adds(self):
        old = {
            "schema_version": 1,
            "budgets": _empty_ratchet()["budgets"],
            "legacy_prod_file_lines": {"src/poe2_craftsim/a.py": 1000, "src/poe2_craftsim/b.py": 900},
            "legacy_test_file_lines": {},
            "legacy_long_fns": {"src/poe2_craftsim/a.py": {"f": 150, "g": 120}},
            "legacy_many_param_fns": {},
            "legacy_undocumented_noqa": {},
        }
        cur = {
            "schema_version": 1,
            "budgets": _empty_ratchet()["budgets"],
            "legacy_prod_file_lines": {
                "src/poe2_craftsim/a.py": 850,   # shrunk -> tightened
                "src/poe2_craftsim/b.py": 950,   # grew -> cap must NOT rise
                "src/poe2_craftsim/new.py": 900, # new violation -> must NOT be added
            },
            "legacy_test_file_lines": {},
            "legacy_long_fns": {
                "src/poe2_craftsim/a.py": {"f": 110}, # shrunk, and g resolved -> dropped
            },
            "legacy_many_param_fns": {},
            "legacy_undocumented_noqa": {},
        }
        tight = cs.tighten_ratchet(old, cur)
        self.assertEqual(tight["legacy_prod_file_lines"], {"src/poe2_craftsim/a.py": 850, "src/poe2_craftsim/b.py": 900})
        self.assertEqual(tight["legacy_long_fns"], {"src/poe2_craftsim/a.py": {"f": 110}})


if __name__ == "__main__":
    unittest.main()
