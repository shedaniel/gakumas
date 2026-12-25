"""Build a temporary, instrumented copy of the redraw study's simulator. No game or service access."""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import ROOT, DATA, reconstruct
from gk.exam.stage import observed_turn_type

REVISION = "3854507"


def captured_orders():
    trace = next((DATA / "road/traces").glob("*Agitato*1797067443.jsonl"))
    stage = json.loads((DATA / "produce/reviews/20261212-175135.stage.json").read_text())
    with contextlib.redirect_stdout(io.StringIO()):
        deck = reconstruct(trace, stage)
    current = stage["turns"].copy()
    for line in trace.read_text().splitlines():
        row = json.loads(line)
        if row["t"] > stage["saved"] and row.get("play"):
            i = row["turn"] - 1
            current[i] = observed_turn_type(current[i], row["type"], row["mult"], stage["mults"])
    older = next((DATA / "road/traces").glob("*Agitato*1796990358.jsonl"))
    rows = [json.loads(line) for line in older.read_text().splitlines()]
    end = next(i for i, r in enumerate(rows) if r.get("kind") == "final" and r["turn"] == 12)
    start = max(i for i, r in enumerate(rows[:end]) if r.get("kind") == "final") + 1
    seen = {r["turn"]: r["type"] for r in rows[start:end] if r.get("type")}
    earlier = [seen[i] for i in range(1, 13)]
    assert Counter(current) == Counter(earlier) == {"vo": 3, "da": 4, "vi": 5}
    assert current[-3:] == earlier[-3:] == ["vo", "da", "vi"]
    assert len(deck) == 25
    return current, earlier, deck


MOVE = r"""
            let mut probe = None;
            if !is_lesson && self.week == self.env.master.final_week() {
                use gk_exam::Action;
                let name = |i| s.card(i).name.clone();
                let mut attacks = Vec::new();
                for &a in &acts {
                    let Action::Play(inst) = a else { continue };
                    let mut scoring = false;
                    gk_rules::walk_effects(&s.card(inst).effects, &mut |e| {
                        scoring |= matches!(e, Effect::Score { .. } | Effect::ScorePct { .. });
                    });
                    if !scoring { continue; }
                    let mut after = s.clone();
                    let mut trial_rng = Rng::seed_from_u64(battle_seed + s.turn as u64);
                    gk_exam::apply(&mut after, a, &mut trial_rng);
                    if after.score > s.score {
                        attacks.push((name(inst), after.score - s.score));
                    }
                }
                let play = match chosen_action {
                    Action::Play(inst) => name(inst),
                    Action::Drink(i) => format!("drink:{}", s.drinks[i].as_ref().unwrap().name),
                    Action::Rest => "rest".to_string(),
                };
                probe = Some(serde_json::json!({
                    "turn": s.turn, "hand": s.hand.iter().copied().map(name).collect::<Vec<_>>(),
                    "attacks": attacks, "play": play, "plays": s.plays_left, "good": s.good,
                    "focus": s.focus, "score": s.score, "hp": s.stamina, "pile": s.deck.len()+s.discard.len(),
                    "held": s.held.iter().copied().map(name).collect::<Vec<_>>(),
                    "kind": s.turn_types[s.turn-1].unwrap().as_str(), "mult": s.mults[s.turn-1],
                }));
            }
            s.forced = forced_choices;
            step(&mut s, chosen_action, &mut brng);
            if let Some(mut v) = probe {
                v["after"] = s.score.into();
                self.moves.push(v);
            }
"""


FORK = r"""
    fn execute_exam(&mut self, kind: &str) -> (i64, u8, ExamSpec) {
        if kind != "final" { return self.ordered_exam(kind, None) }
        let recorded = _CURRENT_;
        let earlier = _EARLIER_;
        if std::env::var_os("GK_AUDIT_CARDS").is_some() {
            self.stats = [1361, 928, 2422];
            self.stamina = 32;
            self.max_stamina = 45;
            self.held_items = vec!["ガラスはつみ（橙）".into(), "夢にあふれた大荷物".into()];
            self.triggers = ChallengeTriggers {slot1: 5, every3: 5, school_end: 3, cards_acquired: 15};
            self.drinks = vec!["初星スペシャル青汁".into(), "スタミナ爆発ドリンク".into(), "アイスコーヒー".into()];
            self.deck = _DECK_.map(String::from).to_vec();
            let mut swap = self.clone();
            swap.deck.retain(|c| c != "バズワード");
            swap.deck.push("静かな意志".into());
            let mut cut = swap.clone();
            cut.deck.retain(|c| c != "楽観的");
            assert_eq!((self.deck.len(), swap.deck.len(), cut.deck.len()), (25,25,24));
            let original = self.ordered_exam(kind, Some(recorded.clone()));
            for mut alt in [swap, cut] {
                alt.ordered_exam(kind, Some(recorded.clone()));
                self.exam_log.push(alt.exam_log.pop().unwrap());
            }
            return original;
        }
        let checkpoint = self.clone();
        let original = self.ordered_exam(kind, None);
        for order in [recorded, earlier] {
            let mut alt = checkpoint.clone();
            alt.ordered_exam(kind, Some(order));
            self.exam_log.push(alt.exam_log.pop().unwrap());
        }
        original
    }

    fn ordered_exam(&mut self, kind: &str, override_order: Option<Vec<TurnType>>) -> (i64, u8, ExamSpec) {
"""


def build(out, *, final_budget=False, retry_seeds=(), memory_grants=(), mandatory=False):
    if out.exists():
        raise FileExistsError("Use a fresh directory so an existing study is never replaced")
    out.mkdir(parents=True)
    deps = ROOT / "target/release/deps"
    src = "crates/gk-produce/src"
    sources = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", REVISION, src], cwd=ROOT, text=True)
    for path in sources.splitlines():
        target = out / Path(path).relative_to(src)
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(subprocess.check_output(["git", "show", f"{REVISION}:{path}"], cwd=ROOT))
    def literal(order):
        return "vec![" + ",".join(f"TurnType::{i.title()}" for i in order) + "]"
    fork = ""
    if not final_budget and not retry_seeds:
        current, earlier, deck = captured_orders()
        print("Corrected orders", current, earlier, flush=True)
        fork = FORK.replace("_CURRENT_", literal(current)).replace("_EARLIER_", literal(earlier))
        fork = fork.replace("_DECK_", json.dumps(deck, ensure_ascii=False))
    source = (out/"sim.rs").read_text()
    edits = [
        ("pub struct ExamTrace {", "pub struct ExamTrace {\n    pub moves: Vec<serde_json::Value>,"),
        ("    exam_log: Vec<ExamTrace>,", "    exam_log: Vec<ExamTrace>,\n    moves: Vec<serde_json::Value>,"),
        ("        exam_log: Vec::new(),", "        exam_log: Vec::new(),\n        moves: vec![],"),
        ("            s.forced = forced_choices;\n            step(&mut s, chosen_action, &mut brng);", MOVE),
        ("        self.exam_log.push(rec);", "        rec.moves = std::mem::take(&mut self.moves);\n        self.exam_log.push(rec);"),
        ("    fn execute_exam(&mut self, kind: &str) -> (i64, u8, ExamSpec) {", fork),
        ("let turn_types = exam_turns(ex.weights, ex.turns as usize);",
         "let turn_types = override_order.unwrap_or_else(|| exam_turns(ex.weights, ex.turns as usize));"),
        ("        sim.begin_week(week);",
         '        if std::env::var_os("GK_AUDIT_CARDS").is_some() && week < total_weeks { continue; }\n        sim.begin_week(week);'),
    ]
    if final_budget:
        # Clone before recovery, item activation, card draws or rival randomness.
        # Only the final search budget changes. Retain the original 128 run as
        # the top-level result so the analyzer can enforce exact field parity.
        edits = [(
            '            let (sc, rk, ex) = sim.execute_exam("final");',
            '''            let mut alt = sim.clone();
            let (sc, rk, ex) = sim.execute_exam("final");
            alt.exam_rollouts = Some(512);
            alt.execute_exam("final");
            sim.exam_log.push(alt.exam_log.pop().unwrap());'''
        )]
    if retry_seeds:
        # Save exactly the information available to the retry forecaster.
        # New RNG domains for the realized outcome never enter the quote.
        edits = [
            ("pub struct ExamTrace {", "pub struct ExamTrace {\n    pub entry: Option<serde_json::Value>,"),
            ("struct SimState<'a> {", "struct SimState<'a> {\n    retry_order: bool,"),
            ("    let mut sim = SimState {", "    let mut sim = SimState {\n        retry_order: false,"),
            ("let turn_types = exam_turns(ex.weights, ex.turns as usize);",
             '''let mut turn_types = exam_turns(ex.weights, ex.turns as usize);
        if self.retry_order {
            let mut rr = Rng::seed_from_u64(mix_seed(self.seed, 18, 313));
            let end = turn_types.len()-3;
            rr.shuffle(&mut turn_types[..end]);
        }'''),
            ("        let (score, _, end_stamina) = self.run_battle(",
             '''        if kind == "final" {
            rec.entry = Some(serde_json::json!({
                "idol": self.info.full_name, "plan": self.info.plan, "exam_kind": kind,
                "week": week, "deck": self.deck, "drinks": self.drinks, "mults": mults,
                "turns": rec.turn_types, "stamina": self.stamina, "max_stamina": self.max_stamina,
                "rules": {"items": items, "events": events, "custom": self.custom_rules},
            }));
        }
        let (score, _, end_stamina) = self.run_battle('''),
            ('            let (sc, rk, ex) = sim.execute_exam("final");',
             '''            let mut restored = sim.clone();
            let (sc, rk, ex) = sim.execute_exam("final");
            restored.seed = mix_seed(seed, 18, 311);
            restored.rng = Rng::seed_from_u64(mix_seed(seed, 18, 312));
            for shuffled in [false, true] {
                let mut fresh = restored.clone();
                fresh.retry_order = shuffled;
                fresh.execute_exam("final");
                sim.exam_log.push(fresh.exam_log.pop().unwrap());
            }'''),
        ]
    if memory_grants:
        # The recorded grant popups precede the item and the Legend card.
        # Keep the ordinary acquisition/collision machinery and all other RNG.
        grant = '''                for mc in sim.support.memory_cards_after_midterm.clone() {
                    if env.cards.contains_key(&mc) {
                        sim.acquire_card_from(&mc, "memory");
                    }
                }
'''
        before_item = "                if let Some(name) = reward {"
        edits.extend([(grant, ""), (before_item, grant + before_item)])
    for old, new in edits:
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    (out/"sim.rs").write_text(source)
    env = dict(os.environ, CARGO_PKG_VERSION="0.1.0")
    def compile_rust(args, libraries):
        flags = ["rustc", "--edition=2021", "-C", "opt-level=0", "-C", "codegen-units=3",
                 "-C", "debug-assertions=no", "-L", f"dependency={deps}"]
        for library in libraries:
            if library == "gk_produce":
                path = out / "libgk_produce.rlib"
            else:
                path, = deps.glob(f"lib{library}-*.rlib")
            flags += ["--extern", f"{library}={path}"]
        subprocess.run(flags+args, check=True, cwd=out, env=env, timeout=120)
    compile_rust(["--crate-name", "gk_produce", "--crate-type=rlib", "lib.rs"],
                 ["gk_exam", "gk_rules", "serde", "serde_json", "thiserror"])
    example = subprocess.check_output(
        ["git", "show", "6088828:crates/gk-produce/examples/agitato_pair.rs"], cwd=ROOT, text=True)

    # Fixed-deck controls run once per seed because no offer decisions precede them.
    pattern = "let runs = [0, 5].map(|offer_rerolls| {"
    assert pattern in example
    example = example.replace(pattern, '''let arms = if env::var_os("GK_AUDIT_CARDS").is_some() { vec![0] } else { vec![0,5] };
                                let runs: Vec<_> = arms.into_iter().map(|offer_rerolls| {''')
    example = example.replace("});\n                                let seconds", "}).collect();\n                                let seconds", 1)
    example = example.replace("runs[1].eval_score", "runs.last().unwrap().eval_score")
    if final_budget or retry_seeds or memory_grants:
        example = example.replace('if env::var_os("GK_AUDIT_CARDS").is_some() { vec![0] } else { vec![0,5] }',
                                  "vec![5]")
        assert "let arms = vec![5]" in example
    if retry_seeds:
        seed_list = json.dumps(list(retry_seeds))
        example = example.replace("seed + i", "AUDIT_SEEDS[i as usize]")
        example = example.replace("fn main()", f"const AUDIT_SEEDS: &[u64] = &{seed_list};\nfn main()")
    if memory_grants:
        grant = json.dumps(list(memory_grants), ensure_ascii=False)
        needle = "loadout.memory_cards = observed.confirmed_memory_cards.clone();"
        assert example.count(needle) == 1
        example = example.replace(needle, needle + f"\n            loadout.memory_cards_after_midterm = {grant}.map(String::from).to_vec();")
    if mandatory:
        assert memory_grants
        example = example.replace("let cfg = ProduceSimConfig {",
            "let cfg = ProduceSimConfig { reward_policy: gk_produce::sim::RewardPolicy::Mandatory,")
    (out/"example.rs").write_text(example)
    compile_rust(["example.rs", "-o", "probe"], ["gk_exam", "gk_produce", "serde", "serde_json"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--run", action="store_true", help="run the selected comparison after building its temporary probe")
    parser.add_argument("--final-budget", action="store_true", help="pair 128 and 512 only at the final on the redraw arm")
    args = parser.parse_args()
    out = args.output.resolve()
    build(out, final_budget=args.final_budget)
    if args.run:
        setup = (DATA / "produce/reviews/20261212-agitato-redraws/setup.json").read_bytes()

        def generate(label, seed, count, cards=False, jobs=4, limit=260):
            env = dict(os.environ)
            env.pop("GK_AUDIT_CARDS", None)
            if cards:
                env["GK_AUDIT_CARDS"] = "1"
            with (out / f"{label}.jsonl").open("wb") as file:
                subprocess.run([out / "probe", str(seed), "--reroll-pairs", str(count), str(jobs)],
                               input=setup, stdout=file, cwd=ROOT, env=env, check=True, timeout=limit)

        if args.final_budget:
            generate("pilot", 12200000, 32, jobs=3, limit=400)
            generate("replication", 12210000, 64, jobs=3, limit=750)
            raise SystemExit(0)
        generate("representative", 12210000, 16)
        for number in [12200000, 12200019, 12200031, 12210042]:
            generate(f"winner-{number}", number, 1)
        generate("cards", 12220000, 48, cards=True)
