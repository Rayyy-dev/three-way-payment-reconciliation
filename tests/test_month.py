"""Runs a whole synthetic month through import, review and invoice."""
import re
import tempfile
import unittest
from pathlib import Path

from helpers import deposit, remittance
from reconcile.classification import RuleClassifier
from reconcile.evaluation import evaluate_month, load_month
from reconcile.matching import match
from reconcile.payers import PayerDirectory
from reconcile.storage import MonthStore
from reconcile.synthetic import generate_month
from reconcile.web import create_app

ROOT = Path(__file__).parent.parent


class MonthTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.payers = PayerDirectory.load(ROOT / "data/payers.json")

    def store(self, remittances, deposits):
        path = self.folder / "month.db"
        MonthStore.create(path, "2026-11", "6", remittances, deposits,
                          match(remittances, deposits), RuleClassifier())
        store = MonthStore(path)
        self.addCleanup(store.close)
        return path, store

    def test_generated_month_is_balanced_and_fully_routed(self):
        generate_month(self.folder, 2026, 11, seed=5)
        remittances, _ = load_month(self.folder, self.payers)
        self.assertEqual([r.warnings for r in remittances if r.warnings], [])
        score = evaluate_month(self.folder, self.payers)
        self.assertEqual(score.records_routed, score.records)

    def test_same_seed_gives_the_same_month(self):
        for name in ("a", "b"):
            generate_month(self.folder / name, 2026, 11, seed=5)
        for path in (self.folder / "a").iterdir():
            self.assertEqual(path.read_bytes(), (self.folder / "b" / path.name).read_bytes())

    def test_invoice_counts_only_accepted_matches(self):
        _, store = self.store(
            [remittance("r1", 10000, trace="1"), remittance("r2", 100), remittance("r3", 250)],
            [deposit("d1", 10000, trace="1"), deposit("d2", 350), deposit("d3", 777)])
        before = store.invoice()
        self.assertEqual((before.collected, before.fee, before.awaiting_confirmation), (10000, 600, 350))
        [link_id] = [key for key, link in store.links().items() if link.status == "suggested"]
        store.decide(link_id, accept=True)
        after = store.invoice()
        self.assertEqual((after.collected, after.awaiting_confirmation, after.unexplained), (10350, 0, 0))

    def test_rejected_suggestion_becomes_an_exception(self):
        _, store = self.store([remittance("r2", 100), remittance("r3", 250)], [deposit("d2", 350)])
        [link_id] = store.links()
        store.decide(link_id, accept=False)
        self.assertEqual({row["record_id"] for row in store.exceptions()}, {"r2", "r3", "d2"})
        self.assertEqual(store.invoice().unexplained, 0)
        with self.assertRaises(LookupError):
            store.decide(link_id, accept=True)

    def test_rejection_leads_to_the_next_best_suggestion(self):
        _, store = self.store([remittance("r1", 100), remittance("r2", 100)], [deposit("d", 100)])
        store.add_note("remittance", "r2", "asked the payer")
        [(first_id, first)] = store.links().items()
        store.decide(first_id, accept=False)
        [(second_id, second)] = store.links().items()
        self.assertEqual({first.remit_ids, second.remit_ids}, {("r1",), ("r2",)})
        store.decide(second_id, accept=False)
        self.assertEqual(store.links(), {})
        self.assertEqual(len(store.exceptions()), 3)

    def test_import_never_overwrites_decisions(self):
        path, _ = self.store([], [])
        with self.assertRaises(FileExistsError):
            MonthStore.create(path, "2026-11", "6", [], [], match([], []), RuleClassifier())

    def test_review_page(self):
        path, store = self.store([remittance("r2", 100), remittance("r3", 250)],
                                 [deposit("d2", 350), deposit("d3", 5)])
        client = create_app(path).test_client()
        page = client.get("/").get_data(as_text=True)
        token = re.search(r'name="token" value="([^"]+)"', page).group(1)
        [link_id] = store.links()
        self.assertEqual(client.post(f"/links/{link_id}", data={"decision": "confirm"}).status_code, 403)
        self.assertEqual(
            client.post(f"/links/{link_id}", data={"decision": "confirm", "token": token}).status_code, 302)
        self.assertEqual(
            client.post(f"/links/{link_id}", data={"decision": "reject", "token": token}).status_code, 404)
        client.post("/exceptions/deposit/d3", data={"note": "<script>", "token": token})
        page = client.get("/").get_data(as_text=True)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertEqual(client.get("/invoice").status_code, 200)
        self.assertEqual(client.get("/", headers={"Host": "evil.example"}).status_code, 400)
        self.assertEqual([entry["action"] for entry in store.audit_log()], ["note", "confirmed", "import"])


if __name__ == "__main__":
    unittest.main()
