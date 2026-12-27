"""Put this checkout's `src` first on the path, so the tests run without installing the package.

Every test module imports this before `poe2_craftsim`.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
