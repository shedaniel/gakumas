"""Check formation comparison archives without private inventory or simulation."""
import contextlib
import copy
import io
import json
import unittest

import agitato_formation_confirmation as confirmation
import agitato_formations as study


class Screening(unittest.TestCase):
    def setUp(self):
        self.rows = [json.loads(line) for line in study.ARCHIVE.read_text().splitlines()]

    def test_checked_in_arithmetic(self):
        with contextlib.redirect_stdout(io.StringIO()):
            study.report(self.rows)

    def test_mixed_or_selected_holdout(self):
        for key, bad in (("seed_start", 13711000), ("memories", [174, 4, 54, 81]),
                         ("rental", "s_card-3-0099"), ("evaluation", [0] * 48)):
            rows = copy.deepcopy(self.rows)
            rows[-1][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
                study.report(rows)


class Confirmation(unittest.TestCase):
    def setUp(self):
        self.control, self.rows = confirmation.load_baseline()
        with confirmation.ARCHIVE.open() as f:
            self.candidate = json.loads(next(f))["candidate"]

    def test_same_world_and_only_formation_changes(self):
        confirmation.check_config(self.control, self.candidate)
        for key, value in (("exam_rollouts", 64), ("opening_deck", ["眠気"]), ("offer_rerolls", 0)):
            changed = copy.deepcopy(self.candidate)
            changed["config"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                confirmation.check_config(self.control, changed)
        self.candidate["config"]["support"]["battle_upgrades"].pop()
        with self.assertRaises(ValueError):
            confirmation.check_config(self.control, self.candidate)

    def test_rival_scaling(self):
        def trial(mult, score):
            return dict(run=dict(exams=[dict(kind="midterm", rival_mult=mult, rivals=[score])]))
        confirmation.compare_trials(trial(1, 12000), trial(1.5, 18000))
        with self.assertRaises(ValueError):
            confirmation.compare_trials(trial(1, 12000), trial(1.5, 18002))

    def test_archive(self):
        result = confirmation.replay(confirmation.ARCHIVE)
        self.assertEqual(result[confirmation.ARM]["starts"], 512)
        with self.assertRaises(ValueError):
            confirmation.summarize(self.rows, self.rows[:-1])


if __name__ == "__main__":
    unittest.main()
