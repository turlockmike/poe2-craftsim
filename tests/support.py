"""Shared fixtures: the shipped ring pool, prices and values."""
import os
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.model import (
    Pool,
    Valuer,
    load_json,
)
from poe2_craftsim.sim import load_prices

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RingPoolTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = Pool(load_json(os.path.join(ROOT, "data", "ring_pool.json")))
        cls.prices = load_prices(ROOT, {})
        cls.valuer = Valuer(load_json(os.path.join(ROOT, "data", "values_attack_ring_day3.json")))
