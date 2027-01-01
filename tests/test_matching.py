import unittest

from helpers import deposit, remittance
from reconcile.matching import MatchConfig, match


class MatchingTest(unittest.TestCase):
    def kinds(self, result):
        return {item.record_id: item.kind for item in result.exceptions}

    def test_trace_match_ignores_padding(self):
        result = match([remittance("r", 100, trace="00123")], [deposit("d", 100, day=12, trace="123")])
        self.assertEqual([(link.rule, link.status) for link in result.links], [("trace", "auto")])

    def test_same_trace_with_other_amount_is_an_exception(self):
        result = match([remittance("r", 100, trace="1")], [deposit("d", 90, trace="1")])
        self.assertEqual(result.links, [])
        self.assertEqual(self.kinds(result), {"r": "amount_mismatch", "d": "amount_mismatch"})

    def test_same_trace_from_another_payer_does_not_match(self):
        result = match([remittance("r", 100, trace="1")], [deposit("d", 100, trace="1", payer="beta")])
        self.assertEqual(result.links, [])

    def test_unique_payer_and_amount_is_accepted(self):
        result = match([remittance("r", 100)], [deposit("d", 100, day=13)])
        self.assertEqual([(link.rule, link.status) for link in result.links], [("unique_keys", "auto")])

    def test_two_equal_remittances_are_only_suggested(self):
        result = match([remittance("r1", 100), remittance("r2", 100)], [deposit("d", 100)])
        [link] = result.links
        self.assertEqual(link.status, "suggested")
        self.assertIn("could also involve r2", link.explanation)
        self.assertEqual(len(result.exceptions), 1)

    def test_bulk_deposit_is_suggested(self):
        result = match([remittance("r1", 100), remittance("r2", 250)], [deposit("d", 350, day=11)])
        [link] = result.links
        self.assertEqual((set(link.remit_ids), link.status), ({"r1", "r2"}, "suggested"))

    def test_bulk_deposit_after_a_weekend_is_suggested(self):
        remits = [remittance(f"r{n}", 100 * n) for n in (1, 2, 4, 8)]
        [link] = match(remits, [deposit("d", 1500, day=15)]).links
        self.assertEqual(len(link.remit_ids), 4)

    def test_similar_trace_prevents_an_automatic_match(self):
        result = match([remittance("r", 100, trace="1234567890")],
                       [deposit("other", 100, day=12), deposit("right", 100, trace="12345678")])
        [link] = result.links
        self.assertEqual((link.deposit_ids, link.status), (("right",), "suggested"))

    def test_split_payment_is_suggested(self):
        result = match([remittance("r", 350)], [deposit("d1", 100), deposit("d2", 250, day=11)])
        self.assertEqual(set(result.links[0].deposit_ids), {"d1", "d2"})

    def test_contradicting_trace_blocks_a_suggestion(self):
        result = match([remittance("r", 100, trace="1111111111")], [deposit("d", 100, trace="9999999999")])
        self.assertEqual(result.links, [])

    def test_leftovers_are_explained(self):
        result = match([remittance("early", 100, day=3), remittance("late", 200, day=28), remittance("zero", 0)],
                       [deposit("d", 999), deposit("card", 50, payer=None)])
        self.assertEqual(self.kinds(result), {
            "early": "missing_deposit", "late": "timing_difference",
            "d": "missing_remittance", "card": "not_a_payer_deposit"})

    def test_deposit_outside_the_window_is_not_used(self):
        result = match([remittance("r", 100, day=3)], [deposit("d", 100, day=20)],
                       MatchConfig(days_after=5))
        self.assertEqual(result.links, [])


if __name__ == "__main__":
    unittest.main()
