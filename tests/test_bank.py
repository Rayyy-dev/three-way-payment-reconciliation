import tempfile
import unittest
from pathlib import Path

from helpers import PAYERS
from reconcile.bank import read_deposits

HEADER = "deposit_id,date,amount,description,trace\n"


class BankTest(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "bank.csv")
            path.write_text(text)
            return read_deposits(path, PAYERS)

    def test_reads_deposits(self):
        first, second = self.read(HEADER + 'd1,2026-11-02,"1,085.50",ALPHA HP PAYMENT,77\nd2,2026-11-03,5,CARD,\n')
        self.assertEqual((first.payer, first.amount, first.trace), ("alpha", 108550, "77"))
        self.assertEqual((second.payer, second.amount, second.trace), (None, 500, ""))

    def test_rejects_unclear_rows(self):
        rows = ("d1,2026-11-02,,ALPHA HP,1", 'd1,2026-11-02,"85,00",ALPHA HP,1', "d1,2026-11-02,5",
                "d1,11/02/2026,5,ALPHA HP,1", "d1,2026-11-02,5,ALPHA HP,1\nd1,2026-11-02,5,ALPHA HP,1")
        for row in rows:
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.read(HEADER + row + "\n")
        with self.assertRaisesRegex(ValueError, "trace"):
            self.read("deposit_id,date,amount,description\n")


if __name__ == "__main__":
    unittest.main()
