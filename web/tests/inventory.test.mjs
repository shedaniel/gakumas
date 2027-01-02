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

test("catalog and stage keep the album's produce limit separate from battle uses", async () => {
  const { StageItem } = await import("../src/lib/rules.ts");
  const items = {
    "仲良しアルバム": {
      status: "ok",
      icon: "items/album.png",
      rules: [],
      item_spec: {
        domain: "map",
        event: "活動支給・差し入れ選択時",
        hard: false,
        condition: { field: "stat_total", cmp: ">=", value: 400, text: "パラメータ400以上" },
        effects: [
          { op: "stat", target: "all", amount: 20, text: "全パラメータ+20" },
          { op: "heal", target: "stamina", amount: 3, text: "体力回復3" },
        ],
        limit: 2,
        limit_scope: "produce",
        map_trigger: true,
      },
    },
    "夏を編んだ影+": {
      status: "ok",
      icon: "items/shadow.png",
      rules: [{ do: "trigger", limit: 1 }],
      item_spec: {
        domain: "battle",
        event: "ターン開始時",
        hard: false,
        condition: null,
        effects: [{ op: "score", target: "param", amount: 12, text: "パラメータ+12" }],
        limit: 1,
        limit_scope: "lesson",
        map_trigger: false,
      },
    },
  };
  const db = RuleDb.parse({ items });
  assert.equal(Object.keys(db.items).length, Object.keys(items).length);
  const album = db.items["仲良しアルバム"];
  const spec = album.item_spec;
  assert.equal(spec.event, "活動支給・差し入れ選択時");
  assert.equal(spec.condition.value, 400);
  assert.equal(spec.limit_scope, "produce");
  assert.equal(spec.limit, 2);
  assert.equal(spec.map_trigger, true);
  assert.deepEqual(spec.effects.map(e => [e.op, e.amount]), [["stat", 20], ["heal", 3]]);
  const stage = StageItem.parse({ ...album, uses_left: [] });
  assert.deepEqual(stage.item_spec, spec);
  assert.equal(itemUses(stage), null);
  assert.equal(db.items["夏を編んだ影+"].item_spec.map_trigger, false);
});

test("Challenge items without generic map triggers retain their separate simulator route", () => {
  const mkChallenge = (status, challenge_path) => ({
    status,
    rules: [],
    item_spec: {
      domain: "map",
      event: "レッスン終了時",
      hard: false,
      condition: null,
      effects: [{ op: "stat", target: "vo", amount: 15, text: "ボーカル+15" }],
      limit: null,
      limit_scope: null,
      map_trigger: false,
      ...(challenge_path ? { challenge_path } : {}),
    },
  });
  const fixture = {
    "メイクアップミラー": mkChallenge("ok", "deck"),
    "はつぼし手鏡（紫）": mkChallenge("ok", "school"),
    "初星名刺ケース（橙）": mkChallenge("ok", "every3"),
    "初星ネクタイ（橙）": mkChallenge("partial", undefined),
  };
  const { items } = RuleDb.parse({ items: fixture });
  for (const [name, route] of [["メイクアップミラー", "deck"], ["はつぼし手鏡（紫）", "school"], ["初星名刺ケース（橙）", "every3"]]) {
    assert.equal(items[name].item_spec.map_trigger, false);
    assert.equal(items[name].item_spec.challenge_path, route);
    assert.equal(items[name].status, "ok");
  }
  assert.equal(items["初星ネクタイ（橙）"].item_spec.challenge_path, undefined);
  assert.equal(items["初星ネクタイ（橙）"].status, "partial");
});
