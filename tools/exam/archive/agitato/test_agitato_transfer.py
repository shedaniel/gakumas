"""Check transfer inference boundaries without searching or using private captures."""
import unittest

import numpy as np

from agitato_transfer import SEEDS, interval, rank_summary, validate, weights


def blocks():
    return [dict(seed=seed, arm=arm, q=100, student=200, score=300,
                 rows=[dict(names=["rest", "unseen"], x=[[0.]*23,[1.]+[0.]*22], y=1)])
            for seed in SEEDS for arm in range(7)]


class TransferTests(unittest.TestCase):
    def test_disjoint_and_complete(self):
        self.assertTrue(set(SEEDS).isdisjoint(weights()["train_seeds"]))
        data = blocks()
        validate(data)
        for bad in (data[:-1], data[::-1], [data[1], *data[1:]]):
            with self.assertRaises(ValueError):
                validate(bad)

    def test_no_action_dependent_context_or_missing_fields(self):
        data = blocks()
        features = data[0]["rows"][0]["x"][1]
        for value in [1, np.nan]:
            features[-1] = value
            with self.assertRaises(ValueError):
                validate(data)
        features.pop()
        with self.assertRaises(ValueError):
            validate(data)

    def test_paired_menu_margins(self):
        matrix = np.arange(8.)[:,None,None]*1000 + np.arange(7.)[None,:,None]*np.array([-1.,1.,2.])
        menus, contrasts = rank_summary(matrix)
        self.assertEqual(len(contrasts), 9)
        for menu in menus:
            self.assertEqual(menu["top"], [0,2,2])
        self.assertEqual(contrasts[3]["search"], [6.,6.,6.])
        self.assertEqual(contrasts[-1]["bias"], [-1.,-1.,-1.])
        with self.assertRaises(ValueError):
            interval(np.zeros(56))
