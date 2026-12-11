# Handoff — where we stopped (2026-12-11 ~21:50 JST)

Usage quota hit (Antigravity resets ~140 h). Everything that was finished is on `origin/main` (`dadecdb`). One piece of work is unfinished and parked on a branch.

## State of the live box

- Android ADB backend (`gk-gamehost-adb`, `gk-perception`, `gk-actions`, `gk-gateway`) is up. `gk-actions` runs `dadecdb`.
- **Last produce run** (`data/produce/runs/20261211-115758-初-legend-葛城リーリヤ_Agitato_.json`): reached the Week 18 Final Exam and **failed it (不合格)** with `Vo 938 / Da 532 / Vi 1941` (3,411 total, `stamina 15/36` at the end). Final needed top‑3 (rival 3rd ≈ 33k–87k; our score was far under). Not an SS+/SSS run.
- Closeout after the failed final (`再挑戦確認` → `プロデュース終了`) was fixed in `dadecdb` and re-queued twice, but I did **not** confirm the game is back on Home: `/api/scene` returned 0 elements and the last two `produce-play` runs only logged `unknown` screens at step 1–4. **First thing next session: look at `/api/frame.jpg`**, get the game to Home manually/by queue, and check whether a stray run state remains.
- Disk: `~/.t3/worktrees` is now a symlink to `/media/t3-worktrees` (146 stale worktrees deleted, `/` back to ~81 %). Re-check `df -h /` before spawning many worktrees; prune merged ones with `git worktree remove`.

## Merged this session (all on `origin/main`)

`eae1dfb` commu speaker/SKIP loop · `a51a30b` event_choice preview vs popup_reward · `a2f48ab` `gk-exam` `BattleUtility`/`ScoreCurve` · `d7f99a3` `gk-produce` `rating.rs` + `sim.rs` + `produce_sim` CLI · `dadecdb` Week 17 `再挑戦確認` OCR (`プロデース`).
Earlier in the same session (see `git log`): Lesson PERFECT end‑HP search, slot‑20-only guard, Challenge P‑item recommender, 特別指導, Android read_piles, ColorOS dead band, etc.

## Unfinished: BattleUtility + `v_hp` wiring

Branch **`t3/battle-utility-vhp-wiring`** (committed as WIP and pushed to origin; worktree `/media/t3-worktrees/gakumas/t3-bce67c6e-7e5d8846eaa05e49`). The delegate died on quota mid-way, so this is **WIP: `cargo check --workspace` passes, but tests/benchmarks were never run**: changes in `gk-produce` (`pick.rs`, `sim.rs`, `lib.rs`, `bin/produce_sim.rs`) and `gk-py` (`lib.rs`, `produce.rs`). Spec for what it should do:

1. `pick.rs`: `marginal_hp_eval(...)` and `battle_utility_for_week(...)` — Midterm uses `ScoreCurve::legend_midterm` (+ `clear_bonus` 504, zero recovery after W10), lessons W12/14/16 use `hp_weight` from `marginal_hp_eval` and `drink_weight=200`, Final uses `legend_final` with `hp_weight=drink_weight=0`.
2. `recommend_week_action`: use HP marginal value instead of ad‑hoc stamina floor; stop starving Vo/Da (sim baseline had Vo/Da ≈ 200–330 while Vi ≈ 1900 — and the live run had Da 532 vs Vi 1941).
3. `sim.rs` / `produce_sim`: `use_battle_utility` config, `--compare-hp-opt` (CRN A/B), `--preset agitato-live`.
4. Live: `gk-py` accepts an optional `battle_utility` dict; `produce.py::_run_battle_handoff` puts it in `battle_spec`; `road.py` forwards it.
5. Docs: `docs/architecture.md` + `about/` (emulator, `BattleUtility`, `produce_sim`).
Done‑when: `cargo test --workspace`, `cargo build --release -p gk-py`, `pytest tests/agent/test_produce.py tests/agent/test_road.py`, and a `produce_sim --runs 50 --deals 8 --seed 42 --compare-hp-opt` table for default and `agitato-live` presets.

## Emulator baseline (`d7f99a3`, 50 runs, `q_v2.npz`, deals 8)

With the three Challenge P‑items: Midterm pass 82 %, **Final pass 0 %**, 評価値 mean 6811 / p50 7100 / p90 9069, mean stats `Vo 330 / Da 230 / Vi 1884`. Without them: mean 5878. i.e. the current policy is stat‑imbalanced and nowhere near SS+ (18,000); the emulator is how to fix that offline. Note the default `SupportLoadout` has no memory cards/support bonuses, so absolute numbers are pessimistic.

## Findings to act on next

- **Why the live Final failed**: Final criteria were `Vo 1062 / Da 1360 / Vi 1827` with multipliers `5.7 / 3.7 / 12.4`; our Vo/Da were far below criteria, so the battle score was tiny. Stat balance (Vo/Da) is the main lever, not exam tactics.
- **HUD stat misread**: run log shows `vi` = 16/17 at steps 170–203 (weeks 11–15) while it was ~631 before and 1941 later. Looks like a parse glitch on the Android stats HUD; it likely mis‑steered lesson choice for weeks. Investigate `parse_week_status` on those frames (`data/produce/runs/*.jsonl` has the scenes).
- **Memory/support setup**: next run should have a real slot‑20 loadout (slot 20 only — guard enforces it) and Challenge items equipped; the `4. 最終確認` auto‑equip was never confirmed live on Android.
- Recorded earlier but still open: Midterm/Final HP policy (zero recovery after W10), `特別指導` was reached live only partially (customs `{}` in the failed run).

## Resume checklist

1. `df -h /` ; `systemctl --user is-active gk-gamehost-adb gk-perception gk-actions gk-gateway`.
2. Look at `/api/frame.jpg`; return the game to Home; confirm no `produce-play` is queued.
3. Finish the `t3/battle-utility-vhp-wiring` branch (see above), merge, rebuild `gk-py`, restart `gk-actions`.
4. Use `produce_sim` A/B to tune the stat balance and HP policy before spending live runs.
5. Fix the Vi HUD misread, then start a new slot‑20 Agitato run (`dry_run=0`, `target_preset=20`) — but only after the loadout work below.

## User feedback on the last run (2026-12-11 21:58) — drives the next plan

1. **Challenge P-items still not equipped.** `4. 最終確認` showed `チャレンジPアイテム 1 2 3` empty (`+0`). The auto-equip path (`challenge_item_picker`) never fired live on Android. Needs a live repro on the real `4. 最終確認` screen before anything else.
2. **Support cards were bad (even Lv 1 cards picked).** Next time, **scrape the user's whole support-card inventory first** (id, rarity, level, limit-break, type, effect/abilities), store it under `data/`, and choose from that. Slot 20 only (guard stays).
3. **Memories were bad.** The choice must come from an **engine calculation over the full-produce simulator**, not heuristics. Memories matter for (a) the parameter-% ability, and (b) the cards they bring, which are the ones that *cannot* be relied on to show up during a produce: `魅惑のパフォーマンス`, customised `シュプレヒコール+`, cards that are not once-per-battle, cards that convert `好調`↔`集中`, `スキルカード使用+1`. We need the simulator to tell us which cards we can expect/not expect to draw from the produce itself, so memory slots go to the ones we won't get otherwise. Also scrape the user's memory inventory (cards + abilities + parameter %) first.
   - **Plan mismatch:** the run also picked memories from the **wrong plan** (Agitato is センス; memories/support must match the idol's plan, or be explicitly plan-neutral). Add a hard plan filter to the loadout search and a guard check on `step3_memory` / `step2_support` that rejects non-matching-plan picks (the `プラン適正` toggle was only used as a UI filter, not verified per card). Check from the run log what was actually equipped on slot 20.
   → Work item: extend `sim.rs` `SupportLoadout` so a loadout = real support cards + real memories (cards, abilities, param %), add a card-acquisition model (what the produce tends to offer), then search loadouts offline (`produce_sim --search-loadout`) and write the winner to slot 20.
4. **A produce is too slow** (~26 min, 251 steps ≈ 6 s/step on the last run) because of OCR latency plus recovery from OCR mistakes. Question raised: should we keep this OCR engine? See "OCR decision" below.

## OCR / accuracy decision (revised after user correction)

The user corrected my framing: **speed is not the problem — OCR mistakes and the long time spent recovering from them are.** (Disregard the earlier "profile step latency first" proposal; keep only the "skip animations by tapping" part as a nice-to-have.)

Direction: **rely on `gakumasu-diff` (pinned masterdata) as the source of truth, and use OCR only to *identify* things, never to *define* them.**
- Treat every OCR'd name (cards, drinks, P-items, idols, memories, support cards, event titles) as a *query*; resolve it to the nearest masterdata entry (name + description together, plus rarity/plan/family constraints) and carry the **masterdata id** forward. **Always snap to the closest masterdata entry, even when the match is imperfect** (user decision): a nearest-neighbour guess is better than keeping a garbage string. Rank candidates by name similarity + description similarity, narrowed by constraints (catalog type, rarity, plan/family, what is plausible at this week/screen). Keep the match score as a `confidence` next to the id; only a very low score (e.g. nothing within the constrained candidate set) should trigger a re-read from a fresh frame, and a still-bad read is logged and snapped anyway rather than stalling. Never keep or persist the raw unresolved string as an item/card name. Exception: the safety `ProduceGuard` keeps inspecting the raw OCR text (danger/money/jewel/retry keywords), so snapping must never feed or relax the guard.
- Derive everything we can from ids instead of reading it: card/item effects, upgrade state, costs, lesson/exam targets, rival ranges, gimmicks, stage per week, what a screen *should* contain at a given week. Use the expected state (from the schedule + our own bookkeeping) to **validate** OCR (e.g. stats can't drop 631 → 16; a deck can't contain a card that isn't in masterdata; a P-item must exist) and re-read on contradiction.
- Only numbers that masterdata cannot give (current stats, stamina, P-points, scores) need real OCR; add plausibility/monotonic checks on those.
- Most of this belongs in Rust `gk-produce` (`master.rs` already has `norm_text` + `idol_plan`; extend to a general `resolve_{card,item,drink,memory,support}(ocr_text, desc) -> Option<Id>`), per the Rust-core/Python-glue rule.

## 未対応 in the last produce's battle (what I found; not yet fully diagnosed)

The console's `未対応 n` (`web/src/components/BattleBoard.tsx`) lists lines the engine skips; `road.py` also logs `未対応 (the engine can't run it)` from `config["rules"]["partial"]`. In the failed run (`last_battle_spec`) the P-item list contained **OCR garbage and duplicates**:
`名前に「基本」を含むスドを除`, `名前に「基本」を含むスカドを除` (a truncated item *description*, not a name), and `王子様隠しかほちや` (a second, misread copy of `王子様隠しかぼちゃ`). None of these resolve in `items.json`, so they are skipped as unsupported — that is the OCR-identity problem above, not an engine gap. The real items (`天性の才能`, `王子様隠しかぼちゃ`, `仲良しアルバム`, `はつぼし記章`) exist in `server/gk/exam/rules/items.json`; **still to check:** which of them (and which deck cards / gimmicks) have `status: partial` and therefore show 未対応 even when read correctly. The run `.jsonl` did not log the 未対応 lines, so reproduce with a replayed battle spec (`last_battle_spec`) through `compile_stage` and list `rules.partial`.
Fix plan: (1) resolve items via masterdata ids as above and drop unresolved strings; (2) dedupe by id; (3) for genuinely partial real items/cards, implement their rules in `gk-rules`/the compiler (Challenge P-items are also `partial`, see emulator notes).
