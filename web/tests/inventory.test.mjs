import assert from "node:assert/strict";
import test from "node:test";
import { deckRows, drinkUsed, itemUses, spentSlots } from "../src/lib/inventory.ts";
import { RuleDb } from "../src/lib/rules.ts";

test("deck counts keep first appearance and separate upgraded copies", () => {
  assert.deepEqual(deckRows(["A+", "B", "A", "A+", "A"]), [
    { name: "A+", count: 2 }, { name: "B", count: 1 }, { name: "A", count: 2 },
  ]);
  assert.deepEqual(deckRows([]), []);
});

test("only a confirmed drink action with the same slot and name is spent", () => {
  const history = [
    { action: "drink:1", name: "A", pending: false },
    { action: "drink:0", name: "A", pending: true },
  ];
  assert.equal(drinkUsed(history, 0, "A"), false);
  assert.equal(drinkUsed(history, 1, "A"), true);
  assert.equal(drinkUsed(history, 1, "B"), false);
  assert.equal(drinkUsed([], 1, "A"), false);
});

test("stage uses follow limited triggers in rule order and unknown counts stay unknown", () => {
  const rules = [{ do: "trigger" }, { do: "trigger", limit: 3 }, { do: "gain" }];
  const item = uses_left => itemUses({ rules, uses_left });
  assert.deepEqual(item([2]), { spent: false, left: "2", limit: 3 });
  rules.push({ do: "trigger", limit: 1 });
  assert.equal(item([0, 0]).spent, true);
  assert.equal(item([0, 1]).spent, false);
  assert.equal(item([0, null]), null);
  assert.equal(item([0]), null);
  assert.equal(item([]), null);
});

test("rule catalogues retain drink effects and icons alongside same-name items and legacy feeds", () => {
  const items = { A: { icon: "items/a.png", source_text: ["item"] } };
  const drinks = { A: { icon: "drinks/a.png", rules: [{ do: "gain", res: "genki", amount: 7 }] } };
  const db = RuleDb.parse({ items, drinks });
  assert.equal(db.items.A.icon, "items/a.png");
  assert.equal(db.drinks.A.icon, "drinks/a.png");
  assert.deepEqual(db.drinks.A.rules, drinks.A.rules);
  assert.deepEqual(RuleDb.parse({ items }).drinks, {});
});

test("only the active Produce battle marks matching inventory slots used", () => {
  const names = ["A", "A"];
  const history = [{ action: "drink:0", name: "A", pending: false }];
  const exam = { active: true, source: "produce", history };
  assert.deepEqual(spentSlots(names, exam), [true, false]);
  assert.deepEqual(spentSlots(names, { ...exam, active: false }), [false, false]);
  assert.deepEqual(spentSlots(names, { ...exam, source: "road" }), [false, false]);
  assert.deepEqual(spentSlots(names, null), [false, false]);
});
