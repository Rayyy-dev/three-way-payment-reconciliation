import tempfile
import unittest
from datetime import date
from pathlib import Path

from helpers import PAYERS, PAYMENT, edi
from reconcile.edi835 import EdiError, parse_835, read_folder
from reconcile.records import Adjustment


class ParserTest(unittest.TestCase):
    def test_reads_one_payment(self):
        [payment] = parse_835(edi(*PAYMENT), PAYERS)
        self.assertEqual((payment.remit_id, payment.payer, payment.trace, payment.amount, payment.paid_on),
                         ("alpha-7-1-0001", "alpha", "000123456", 8500, date(2026, 11, 2)))
        self.assertEqual(payment.claims[0].adjustments,
                         [Adjustment("CO", "45", 4000, ("N115",)), Adjustment("PR", "2", 1000, ("N115",))])
        self.assertEqual(payment.provider_adjustments, [1500])
        self.assertEqual(payment.warnings, [])

    def test_patient_data_is_not_kept(self):
        text = repr(parse_835(edi(*PAYMENT), PAYERS))
        for secret in ("DOE", "JANE", "MEMBER77", "SECRETREF"):
            self.assertNotIn(secret, text)

    def test_other_delimiters(self):
        text = edi(*PAYMENT).translate(str.maketrans("*:~", "|>\n"))
        self.assertEqual(parse_835(text, PAYERS)[0].amount, 8500)

    def test_repeated_adjustments_in_one_segment(self):
        segments = [s for s in PAYMENT if not s.startswith("CAS")]
        segments.insert(11, "CAS*CO*45*40**253*10")
        [payment] = parse_835(edi(*segments), PAYERS)
        self.assertEqual([a.reason for a in payment.claims[0].adjustments], ["45", "253"])
        self.assertEqual(payment.warnings, [])

    def test_claim_remarks_stay_on_the_claim(self):
        [payment] = parse_835(edi(*PAYMENT[:8], "MOA***MA04", *PAYMENT[8:]), PAYERS)
        self.assertEqual(payment.claims[0].remarks, ("MA04",))

    def test_reports_payment_that_does_not_balance(self):
        [payment] = parse_835(edi(PAYMENT[0].replace("*85*", "*86*"), *PAYMENT[1:]), PAYERS)
        self.assertEqual(payment.warnings,
                         ["claims less provider adjustments are 85.00, payment is 86.00"])

    def test_reports_wrong_segment_count(self):
        [payment] = parse_835(edi(*PAYMENT).replace("SE*17*", "SE*99*"), PAYERS)
        self.assertEqual(payment.warnings, ["segment count is 17, trailer says 99"])

    def test_rejects_damaged_files(self):
        for text in ("", "hello", edi(*PAYMENT).split("SE*")[0], edi(*PAYMENT[1:]),
                     edi(PAYMENT[0].replace("*85*", "*8.555*"), *PAYMENT[1:])):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                parse_835(text, PAYERS)
        with self.assertRaises(EdiError):
            parse_835(edi(*PAYMENT).replace("ST*835", "ST*837"), PAYERS)


class FolderTest(unittest.TestCase):
    def test_payers_may_use_the_same_control_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.835").write_text(edi(*PAYMENT))
            Path(folder, "b.835").write_text(edi(*PAYMENT).replace("ALPHA HEALTH PLAN", "BETA INSURANCE"))
            self.assertEqual(len(read_folder(folder, PAYERS)), 2)
            Path(folder, "c.835").write_text(edi(*PAYMENT))
            with self.assertRaisesRegex(EdiError, "already imported"):
                read_folder(folder, PAYERS)

    def test_empty_folder_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(EdiError):
            read_folder(folder, PAYERS)


if __name__ == "__main__":
    unittest.main()
