"""Archive checks for the joint Dance early study, with no private account files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agitato_dance_validation import freeze
from agitato_joint import ARCHIVE, ARMS, SIZES, checked_row, metrics, report, schedule, winner
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_validation import SIZES as PRIOR, seeds


class JointStudy(unittest.TestCase):
    def test_separation(self):
        fresh = [s for p in SIZES for s in schedule(p)]
        self.assertEqual(len(set(fresh)), len(fresh))
        self.assertTrue(set(fresh).isdisjoint(s for p in PRIOR for s in seeds(p)))
        self.assertTrue(set(fresh).isdisjoint(s for phase in freeze().values() for s in phase))
        self.assertEqual(len(set(ARMS)), 18)
        self.assertEqual(len({a for a in ARMS if all(x != y for x, y in zip(a, ARMS[0]))}), 4)

    def test_failure_and_tie(self):
        self.assertEqual(metrics([19000, 18, 1]), {"evaluation": 19000, "pass": 0, "SS+": 0})
        self.assertEqual(metrics([18000, None, 2])["SS+"], 100)
        outcomes = [[19000, None, 2]] + [[16000, None, 2]] * (len(ARMS)-1)
        self.assertEqual(winner([{"outcomes": outcomes}]), 1)

    @patch("agitato_joint.compact", return_value={"evaluation": 18000, "failed_week": None})
    def test_memory_substitutions(self, _compact):
        def grant(week, name):
            return dict(source="memory", week=week, card=name, upgraded=True)

        grants = [grant(0, "存在感"), grant(0, "シュプレヒコール"), grant(10, "国民的アイドル")]
        mid = ["魅惑のパフォーマンス+"]
        final = ["魅惑のパフォーマンス+", "国民的アイドル+"]
        trial = {"run": dict(acquisitions=grants, exams=[dict(deck=mid), dict(deck=final)])}
        arm = ARMS.index(("s_card-3-0025", 46, "メイクアップミラー"))
        self.assertEqual(checked_row(trial, 1, arm)[2], 1)
        with self.assertRaises(ValueError):
            checked_row(trial, 1, 0)  # #81 cannot stand in for #46.
        grants.append(grant(10, "魅惑のパフォーマンス"))
        with self.assertRaises(ValueError):
            checked_row(trial, 1, arm)  # Already upgraded at W10.
        mid[0] = "魅惑のパフォーマンス"
        self.assertEqual(checked_row(trial, 1, arm)[2], 2)
        final.append(mid[0])
        with self.assertRaises(ValueError):
            checked_row(trial, 1, arm)  # Upgrading must replace the base.

    def test_replay(self):
        results = report(ARCHIVE)
        self.assertEqual(len(results["screen"]), len(ARMS))
        self.assertEqual(results["holdout"][0]["arm"], 0)
        self.assertEqual(results["holdout"][1]["pass"]["n"], 64)

    def test_reject_changes(self):
        for key, value in [("arms", [0, 0]), ("seed", schedule("screen")[0]),
                           ("outcomes", [[18000, 10, 2], [18000, None, 2]])]:
            with self.subTest(key=key), TemporaryDirectory() as folder:
                path = Path(folder) / "altered.jsonl"
                lines = ARCHIVE.read_text().splitlines()
                lines[-1] = json.dumps({**json.loads(lines[-1]), key: value})
                path.write_text("\n".join(lines))
                with self.assertRaises(ValueError):
                    report(path)
