import tempfile
import unittest
from pathlib import Path

from helpers import PAYERS, PAYMENT, edi
from reconcile.deidentify import Pseudonymiser, deidentify_folder
from reconcile.edi835 import parse_835

KEY = bytes(range(32))
SECRETS = ("DOE", "JANE", "MEMBER77", "ACCOUNT9", "PAYERCLAIM1", "SECRETREF", "REAL SUPPLIER",
           "1234567893", "MAIN ST", "123456", "20261102", "20261001", "SENDER", "1999",
           "000000007")


class DeidentifyTest(unittest.TestCase):
    def test_identifiers_are_gone_and_amounts_still_balance(self):
        output = Pseudonymiser(KEY, PAYERS).edi(edi(*PAYMENT), 1)
        for secret in SECRETS:
            self.assertNotIn(secret, output)
        [payment] = parse_835(output, PAYERS)
        self.assertEqual((payment.amount, payment.payer, payment.warnings), (8500, "alpha", []))

    def test_unexpected_values_are_neither_kept_nor_repeated(self):
        worker = Pseudonymiser(KEY, PAYERS)
        odd_separator = edi(*PAYMENT).replace("*T*:~", "*T*>~")
        self.assertNotIn("ACCOUNT9", worker.edi(odd_separator, 1))
        for old, new in (("CAS*CO*45", "CAS*CO*JANE DOE"), ("*20261102~TRN", "*JANE DOE~TRN")):
            with self.assertRaises(ValueError) as caught:
                worker.edi(edi(*PAYMENT).replace(old, new), 1)
            self.assertNotIn("JANE", str(caught.exception))

    def test_bank_trace_still_matches(self):
        worker = Pseudonymiser(KEY, PAYERS)
        self.assertEqual(worker.token("trace", "000123456"), worker.token("trace", "123-456"))
        self.assertEqual(worker.token("trace", "000"), "")

    def test_folder_hides_file_names_and_descriptions(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "in"), Path(folder, "out")
            source.mkdir()
            (source / "ANSI835_ACCOUNT9.DAT").write_text(edi(*PAYMENT))
            (source / "bank.csv").write_text(
                "deposit_id,date,amount,description,trace\nREALID,2026-11-02,85.00,ALPHA HP JANE DOE,123456\n")
            self.assertEqual(deidentify_folder(source, target, Path(folder, "key.txt"), PAYERS), 1)
            self.assertEqual(sorted(p.name for p in target.iterdir()), ["bank.csv", "remittance_001.835"])
            bank = (target / "bank.csv").read_text()
            for secret in ("JANE", "REALID", "123456", "2026-11-02"):
                self.assertNotIn(secret, bank)

    def test_unknown_payer_stops_the_run(self):
        with self.assertRaises(ValueError):
            Pseudonymiser(KEY, PAYERS).edi(edi(*PAYMENT).replace("ALPHA HEALTH PLAN", "GAMMA"), 1)


if __name__ == "__main__":
    unittest.main()
