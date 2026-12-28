"""Exercise the offline report without a Docker daemon or a simulator."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runner"))
from report import legacy_descriptions, refresh
from report_html import FIELDS
from workloads import load_suite


def batch(name, index, fifo, vmt):
    def run(n, cycles):
        return dict(cycles=cycles, switches=0,
                    processes=[dict(program="test<file>", elf_sha256="dummy")] * n)
    return dict(workload=name, raw=f"raw/{index:03d}", errors={},
                runs=dict(smt2=run(2, 7), fifo4=run(4, fifo), vmt4=run(4, vmt)))


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def render(self, rows, **extra):
        source = self.root / "results.json"
        data = dict(settings=dict(sizes=[4]), results=rows, **extra)
        text = json.dumps(data)
        source.write_text(text, encoding="utf-8")
        csv = self.root / "pairs.csv"
        csv.write_bytes(b"original")
        refresh(self.root)
        page = self.root / "report.html"
        html = page.read_text(encoding="utf-8")
        refresh(self.root)
        self.assertEqual(html, page.read_text(encoding="utf-8"))
        self.assertEqual(source.read_text(encoding="utf-8"), text)
        self.assertEqual(csv.read_bytes(), b"original")
        return html

    def test_glossary_links_and_actual_values(self):
        page = self.render([batch("first", 1, 150, 100), batch("second", 2, 80, 200),
                            batch("tie", 3, 123, 123)])
        self.assertEqual(len(FIELDS), 10)
        self.assertEqual(len(re.findall(r'<(?:th|td)\b[^>]* title="', page)), 40)
        for key in FIELDS:
            self.assertIn(f'href="#field-{key}"', page)
            self.assertIn(f'id="field-{key}"', page)
        for anchor in re.findall(r'href="#([^"]+)"', page):
            self.assertIn(f'id="{anchor}"', page)
        self.assertIn('href="raw/001/smt2/stats.txt">7</a>', page)
        self.assertIn("50 ÷ 100 × 100% = +50.000%", page)
        self.assertIn("50 ÷ 150 × 100% = +33.333%", page)
        self.assertIn("-120 ÷ 80 × 100% = -150.000%", page)
        self.assertIn("时间增加 150.000%", page)
        self.assertIn("1 组加速，1 组持平，1 组回退", page)
        self.assertIn('class="same"', page)

    def test_failed_pair_has_no_example(self):
        row = batch("bad", 1, 150, 100)
        row["errors"]["pair4"] = "different <output>"
        page = self.render([row])
        self.assertIn("different &lt;output&gt;", page)
        self.assertIn("未通过", page)
        self.assertNotIn("1.50000×", page)
        self.assertNotIn('class="example ', page)

    def test_smt2_failure_does_not_invalidate_pair(self):
        row = batch("solo", 1, 100, 100)
        del row["runs"]["smt2"]
        row["errors"]["smt2"] = "timeout"
        page = self.render([row])
        self.assertIn("1.00000×", page)
        self.assertNotIn("/smt2/stats.txt", page)
        self.assertEqual(page.count('class="example same"'), 1)

    def test_custom_text_and_queue_are_escaped(self):
        label = 'a&b"{{rows}}'
        page = self.render([batch(label, 1, 150, 100)], descriptions={label: "<script>自定义</script>"})
        self.assertIn("a&amp;b&quot;{{rows}}", page)
        self.assertIn("&lt;script&gt;自定义&lt;/script&gt;", page)
        self.assertIn("test&lt;file&gt; × 4 个独立进程", page)
        self.assertNotIn("<script>自定义", page)

    def test_legacy_notes_require_matching_elf_queue(self):
        suite, notes = load_suite(ROOT / "workloads", 4)
        row = batch("mem", 1, 150, 100)
        for run in row["runs"].values():
            run["processes"] = [dict(program=p["label"], elf_sha256=p["sha256"])
                                for p in suite["mem"][:len(run["processes"])]]
        self.assertIn(notes["mem"], self.render([row]))
        self.assertNotIn(notes["mem"], self.render([row], descriptions={}))
        row["runs"]["vmt4"]["processes"][1]["elf_sha256"] = "changed"
        self.assertEqual(legacy_descriptions([row]), {})

    def test_descriptions_must_name_an_existing_workload(self):
        for notes in ({"other": "unused"}, {"test": "  "}, {"test": 2}, []):
            with self.subTest(notes=notes):
                manifest = dict(workloads={"test": ["program"]}, descriptions=notes)
                (self.root / "batches.json").write_text(json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, "descriptions"):
                    load_suite(self.root, 4)
