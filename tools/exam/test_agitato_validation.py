"""Independent validation bookkeeping. These tests need no simulator or account data."""
import copy
import tempfile
import unittest
from pathlib import Path

import agitato_validation as av


def fixture(seed, failed=None):
    reached = failed != 10
    exams = [{"kind": name, "score": 10, "rank": 6 if failed == week else 1, "deck": ["R"] * 21}
             for name, week in [("midterm", 10), ("final", 18)] if week <= (failed or 18)]
    return dict(trial={"policy": "Current"}, seconds=1, reward=av.MEDAL if reached else None,
                threshold=21 if reached else None, final_rare=21 if reached else None,
                run=dict(seed=seed, failed_week=failed, exams=exams, midterm_rank=exams[0]["rank"],
                         final_rank=exams[-1]["rank"] if reached else 6, midterm_score=10,
                         final_score=10 if reached else 0, eval_score=23000, eval_breakdown={"total": 23000},
                         trace=[dict(week=i, detail=f"midterm_item={av.MEDAL}" if i == 10 and reached else "")
                                for i in range(1, (failed or 18) + 1)]))


class ValidationTest(unittest.TestCase):
    def test_unique_independent_seeds(self):
        all_seeds = [seed for phase in av.SIZES for seed in av.seeds(phase)]
        self.assertEqual(len(all_seeds), len(set(all_seeds)))
        self.assertGreaterEqual(av.SIZES["baseline"], 500)

    def test_failures_never_inflate_thresholds(self):
        rows = [av.compact(fixture(i, fail), "Current", i) for i, fail in enumerate((10, 18, None))]
        report = av.summary(rows)
        self.assertEqual(report["all_starts"]["SSS+"], av.rate(1, 3))
        self.assertEqual(report["all_starts"]["medal"], av.rate(2, 3))
        self.assertEqual(report["medal_given_final"], av.rate(2, 2))
        self.assertIsNone(av.summary(rows[:1])["medal_given_final"])
        self.assertEqual(report["SSS_plus_seeds"], [2])

    def test_audit(self):
        report = fixture(7)
        for key, val in [("threshold", 20), ("reward", None), ("final_rare", 22)]:
            with self.assertRaises(ValueError):
                av.compact({**report, key: val}, "Current", 7)
        for key in ("trace", "exams"):
            corrupt = copy.deepcopy(report)
            corrupt["run"][key].pop()
            with self.assertRaises(ValueError):
                av.compact(corrupt, "Current", 7)

    def test_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            seeds = av.seeds("smoke")
            config = dict(idol="葛城リーリヤ【Agitato】", producer_level=60, midterm_item=av.MEDAL,
                          start_choice="Whey", offer_rerolls=5, reward_policy="observed", deals=2,
                          lesson_rollouts=8, exam_rollouts=128, rank_by_evaluation=False, inner_workers=1,
                          legacy_mechanics=False, record_trace=True, use_battle_utility=True, opening_deck=["R"]*7)
            av.publish(folder / "design.json", dict(phase="smoke", arm="Current", seeds=seeds, config=config))
            file = folder / f"trial-{seeds[0]}.json"
            av.publish(file, fixture(seeds[0]))
            with self.assertRaises(FileExistsError):
                av.publish(file, {})
            self.assertEqual(len(av.read_trials(folder, complete=False)[1]), 1)
            with self.assertRaises(ValueError):
                av.read_trials(folder)
            for seed in seeds[1:]:
                av.publish(folder / f"trial-{seed}.json", fixture(seed))
            self.assertEqual(len(av.read_trials(folder)[1]), len(seeds))
            archive = folder / "smoke.jsonl"
            av.export(archive, [av.read_trials(folder)])
            self.assertEqual(av.replay(archive)["Current"]["starts"], 5)
            archive.write_text("\n".join(archive.read_text().splitlines()[:-1]))
            with self.assertRaises(ValueError):
                av.replay(archive)
            av.publish(folder / "trial-1.json", fixture(1))
            with self.assertRaises(ValueError):
                av.read_trials(folder)

    def test_matched_screening_rule(self):
        base = [av.compact(fixture(i, 18), "Current", i) for i in range(2)]
        self.assertFalse(av.paired(base, base, screen=True)["advance_to_confirmation"])
        alt = [{**row, "failed_week": None, "evaluation": 23001} for row in base]
        self.assertTrue(av.paired(base, alt, screen=True)["advance_to_confirmation"])
        self.assertNotIn("advance_to_confirmation", av.paired(base, alt))
        alt[0]["rare"] = 20
        self.assertFalse(av.paired(base, alt, screen=True)["advance_to_confirmation"])
        with self.assertRaises(ValueError):
            av.paired(base, alt[::-1])
