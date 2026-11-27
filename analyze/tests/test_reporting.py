import json
import pathlib
import unittest

from analyze.core import analyze_data, render_report


FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "sample" / "dataset.json"


class ReportingTests(unittest.TestCase):
    def test_report_labels_raw_minutes_not_paid_or_multiplied(self):
        metrics = analyze_data(json.loads(FIXTURE.read_text(encoding="utf-8")))
        report = render_report(metrics)
        self.assertIn("Raw rounded hosted runner time", report)
        self.assertIn("sum(ceil(job seconds / 60))", report)
        self.assertIn("Windows ×2 and macOS ×10", report)
        self.assertIn("paid overage are not calculated", report)
        self.assertNotIn("Estimated billed time", report)
        self.assertNotIn("Billed minutes", report)


if __name__ == "__main__":
    unittest.main()
