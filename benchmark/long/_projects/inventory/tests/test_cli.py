import io
import tempfile
import unittest

from inventory.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = folder.name

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = main(["--data-dir", self.data_dir, "--currency", "EUR", "--tax-region", "ES", *argv], out, err)
        return code, out.getvalue(), err.getvalue()

    def test_order_from_the_command_line(self):
        self.run_cli("add-product", "MUG", "Mug", "8.50", "--stock", "5")
        self.run_cli("add-customer", "Ada", "ada@example.invalid")
        code, out, _ = self.run_cli("order", "C0001", "--item", "MUG:2")
        self.assertEqual((code, out), (0, "order O0001: total EUR 25.07\n"))
        self.assertIn("available=3", self.run_cli("stock")[1])

    def test_errors_are_reported_without_a_traceback(self):
        code, _, err = self.run_cli("receive", "NOPE", "1")
        self.assertEqual((code, err), (1, "error: unknown product: NOPE\n"))


if __name__ == "__main__":
    unittest.main()
