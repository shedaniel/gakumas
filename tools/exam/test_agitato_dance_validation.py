"""Offline checks for the Dance validation design and paired evidence."""
import copy
import hashlib
import json
import unittest

import agitato_dance_validation as dv
from test_agitato_validation import fixture


class DanceStudyTest(unittest.TestCase):
    def test_frozen_primary(self):
        schedule = dv.freeze()
        self.assertEqual(len(schedule["confirmation"]), 512)
        self.assertEqual(hashlib.sha256(json.dumps(schedule["confirmation"]).encode()).hexdigest(),
                         "917df6dce06147855aa06945b7af09311ed080e9aa35d746aa3cac038a9ddb55")
        self.assertEqual(hashlib.sha256(json.dumps(schedule["deck-confirmation"]).encode()).hexdigest(),
                         "ee23d3b5dcc7b1e1f559daac683f1eb9a9fbb0cb69a1454d18355719a5787956")
        self.assertEqual(dv.policies("deck-confirmation"), ["Control", "Deck"])
        self.assertEqual(dv.policies("confirmation"), ["Control", "Weekly"])
        self.assertEqual(dv.policies("pilot"), ["Control", "Deck"])
        self.assertEqual(dv.policies("combined-pilot"), ["Control", "Combined"])

    def test_activation(self):
        run = fixture(1)
        run["run"].update(deck_decisions=2, deck_overrides=1)
        self.assertEqual(dv.validated(run, "Deck", 1)["deck_changes"], 1)
        for arm in ("Control", "Weekly"):
            with self.assertRaises(ValueError):
                dv.validated(run, arm, 1)
        run["run"].update(deck_failures=1)
        with self.assertRaises(ValueError):
            dv.validated(run, "Deck", 1)
        run = fixture(1)
        activity = dict(heuristic="rest", chosen="consult",
                        screen=[dict(venue=v, grades=[10, 20]) for v in ("rest", "consult")],
                        validation=[dict(venue=v, grades=[10]*4) for v in ("rest", "consult")])
        run["run"]["trace"][10]["activity"] = activity
        self.assertEqual(dv.validated(run, "Weekly", 1)["weekly_changes"], 1)
        run["run"]["trace"][9]["activity"] = activity
        with self.assertRaises(ValueError):
            dv.validated(run, "Weekly", 1)
        del run["run"]["trace"][9]["activity"]
        activity["screen"][0]["grades"].pop()
        with self.assertRaises(ValueError):
            dv.validated(run, "Weekly", 1)

    def test_paired_evidence(self):
        arms = dv.policies("pilot")
        seeds = dv.seeds("pilot")
        design = dict(phase="pilot", arms=arms, seeds=seeds, hashes=dv.baseline()["hashes"],
                      configs=list(map(dv.settings, arms)), reference=dv.CONTROL_SHA, workers=4)
        rows = []
        for seed in seeds:
            base = dv.validated(fixture(seed), "Control", seed)
            rows.append([base, dict(base, deck=1)])
        result = dv.analyze(design, rows)
        self.assertIsNone(result["Deck minus Control"]["SS+"]["approx95"])
        for bad in (rows[:1], rows[::-1], [[a, a] for a, _ in rows]):
            with self.assertRaises(ValueError):
                dv.analyze(design, bad)
        drift = copy.deepcopy(design)
        drift["configs"][1]["exam_rollouts"] = 16
        with self.assertRaises(ValueError):
            dv.analyze(drift, rows)

    def test_conditional_denominators(self):
        a = [dict(rare=x) for x in (21, 20, None)]
        b = [dict(rare=x) for x in (21, None, None)]
        self.assertEqual(dv.conditional_medal(a, b)["delta"], 50)
        self.assertEqual(dv.conditional_medal(a, a)["se"], 0)
        self.assertIsNone(dv.conditional_medal(a, [dict(rare=None)]*3))


if __name__ == "__main__":
    unittest.main()
