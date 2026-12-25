"""Offline invariance checks for the search student. No private archive required."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from agitato_student import check, fit, holdout, logits, softmax


def final(seed, deck):
    x = [[-1.] + [0.]*22, [1.] + [0.]*22]
    return dict(seed=seed, deck=deck, score=100, rows=[
        dict(names=["card", "rest"], x=x, y=0, turn=1, teacher_ns=10)])


class StudentTests(unittest.TestCase):
    def test_excludes_outcomes_and_identifiers(self):
        run = final(1, 0)
        model = fit([run])
        run.update(seed=999, score=-5000)
        run["rows"][0].update(teacher_ns=1, turn=7)
        other = fit([run])
        self.assertEqual(model["weights"], other["weights"])
        self.assertEqual(model["temperature_inverse"], other["temperature_inverse"])
        w = np.array(model["weights"])
        row = run["rows"][0]
        values = logits([row], model["names"], w)
        self.assertGreater(values[0], values[1])
        row["names"][0] = "unseen"
        self.assertAlmostEqual(logits([row], model["names"], w)[0], -w[0, 0])

    def test_split_and_schema(self):
        with self.assertRaises(ValueError):
            check([final(1, 0), final(1, 1)], "train")
        with self.assertRaises(ValueError):
            check([final(2, 2)], "train")
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            runs = [final(1, 2), final(2, 4)]
            (out / "test").write_text("\n".join(map(json.dumps, runs)))
            with self.assertRaisesRegex(ValueError, "overlap"):
                holdout(out, fit([final(1, 0)]))
        runs[0]["rows"][0]["x"][1][-1] = 99.
        with self.assertRaises(ValueError):
            check(runs, "test")

    def test_choice_probabilities_are_local(self):
        p = softmax(np.array([900., 900., -900., -900., -900.]),
                    np.array([0, 2]), np.array([0, 0, 1, 1, 1]))
        np.testing.assert_allclose(p, [.5, .5, 1/3, 1/3, 1/3])
