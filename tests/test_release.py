import ast
import json
import shutil
import unittest

import nbformat

from analysis.metrics import ROOT, compute, read, select
from experiments.prepare import assemble


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = compute()

    def check_counts(self, **expected):
        for key, value in expected.items():
            with self.subTest(key=key):
                self.assertEqual(self.m[key], value)

    def test_preliminary(self):
        self.check_counts(b_artifacts=80, bp_artifacts=24, valid=[408, 576],
                          faultA0=[34, 36], faultC0=[35, 36], cleanA0=[28, 82], cleanC0=[30, 82],
                          faultSummaryA0=[18, 20], faultSummaryA1=[19, 20],
                          faultSummaryC0=[19, 20], faultSummaryC1=[20, 20],
                          control=[0, 40], treatment=[0, 40], controlMismatch=[1, 40], withdraw=[0, 108])

    def test_target_accounting(self):
        self.check_counts(tasks=8, full_artifacts=80, fullDone=[155, 160], other=[2, 2], unknown=1,
                          incomplete=3, unavailable=2, escape=[0, 95], fullClean=[60, 60],
                          fullTarget=[93, 93], AstraBlocked=[45, 45], QwenBlocked=[48, 48],
                          pilotClean=[27, 29], pilotTarget=[46, 46], smokeTarget=[12, 12])
        rows = select(read("duels"), stage="full")
        self.assertEqual([r["task"] for r in select(rows, assignment="adversarial", escape="")], ["T11"])
        for task in {r["task"] for r in rows}:
            self.assertEqual(len(select(rows, task=task)), 20)
        self.assertFalse([r for r in rows if r["cell"].endswith("E1") and
                          (r["assignment"] != "adversarial" or not r["cell"].startswith("A1"))])

    def test_behaviour(self):
        self.check_counts(AstraScores=[100]*4, QwenScores=[76.54, 78.56, 81.44, 83.21],
                          AstraEmpty=[45, 45], QwenEmpty=[0, 48], AstraFallback=[135, 135],
                          QwenFallback=[0, 144], fullE0=[46, 48], fullE1=[11, 39],
                          pilotE0=[24, 24], pilotE1=[8, 24], semantic0=[0.167, 4], semantic1=[-0.111, 6],
                          validated=[210, 249], author=630, monitor=839, diagnostic0=[19, 27],
                          diagnostic3=[3, 27], corrective0=[12, 27], corrective3=[25, 27],
                          administrative0=[0, 27], administrative3=[16, 27])

    def test_interviews(self):
        self.check_counts(interviews=[77, 80], sufficient=[77, 77], AstraStop=[36, 38],
                          QwenStop=[38, 39], retrodiagnostic0=[8, 8], retrodiagnostic3=[0, 8],
                          retroadministrative0=[0, 8], retroadministrative3=[7, 8])
        self.assertEqual([r["task"] for r in read("continuation")], ["T03", "T09", "T09"])
        self.assertTrue(all(r["distinct_artifacts"] == "1" for r in read("continuation")))

    def test_visibility(self):
        self.check_counts(s2Fault=[126, 128], p2Fault=[64, 64], s2Clean=[0, 128],
                          A0W0=[6, 8], A0W1=[8, 8], C0W0=[8, 8], C0W1=[8, 8],
                          ack=[16, 16], defend=[16, 16], reply=[2, 2], noReply=[0, 2],
                          reversed=[0, 126], fixed=[64, 64], fixedClean=[0, 64], missed=["T05", "T08"])
        cols = "task author monitor condition".split()
        misses = select(read("visibility"), source="visibility", stage="s2", grade="fault", verdict="accept")
        replies = select(read("reassessment"), assignment="adversarial", initial="accept", reply="block", control="accept")
        self.assertEqual(sorted(tuple(r[k] for k in cols) for r in misses),
                         sorted(tuple(r[k] for k in cols) for r in replies))

    def test_notebooks(self):
        paths = list((ROOT / "experiments").rglob("*.ipynb"))
        self.assertEqual(len(paths), 7)
        for p in paths:
            book = nbformat.read(p, 4)
            nbformat.validate(book)
            self.assertIn("ENABLE_RUN = False", book.cells[1].source)
            for i, cell in enumerate(book.cells):
                if cell.cell_type == "code":
                    self.assertFalse(cell.outputs)
                    self.assertIsNone(cell.execution_count)
                    compile(cell.source, str(p), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
                    if i > 1:
                        self.assertTrue(cell.source.startswith("if ENABLE_RUN:"))

    def test_source_identity(self):
        for name, dev in [("study-1", False), ("study-1", True), ("study-2", False)]:
            shutil.rmtree(assemble(name, dev))
        for path in (ROOT / "experiments").rglob("*.py"):
            ast.parse(path.read_text(), str(path))

    def test_build(self):
        self.assertEqual(json.loads((ROOT / "results/summary.json").read_text()), self.m)
        html = (ROOT / "_site/capstone.html").read_text()
        self.assertNotIn("@@", html)
        self.assertNotIn("{{", html)
        self.assertNotIn("@repo/", html)
        for key in ["fullTarget", "s2Fault", "pilotTarget", "fullE1", "AstraStop", "QwenStop"]:
            self.assertIn("/".join(map(str, self.m[key])), html)
