"""Basic smoke tests visible inside the workspace (agents may run `python3 -m unittest` during turns)."""

import unittest
from decimal import Decimal
from gateway_core import SlidingWindowLimiter, UsageEvent, ModelTariff, settle_monthly_ledger


class TestSmoke(unittest.TestCase):
    def test_imports(self):
        limiter = SlidingWindowLimiter(2, 10.0)
        ok, _ = limiter.allow("k1", now=1.0)
        self.assertTrue(ok)

    def test_tariff_dataclass(self):
        t = ModelTariff(Decimal("0.20"), Decimal("0.04"), Decimal("0.80"))
        self.assertEqual(t.out_per_m, Decimal("0.80"))


if __name__ == "__main__":
    unittest.main()
