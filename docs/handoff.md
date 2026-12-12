# Handoff — where we stopped (2026-12-11 ~21:50 JST)

Usage quota hit (Antigravity resets ~140 h). Everything that was finished is on `origin/main` (`dadecdb`). One piece of work is unfinished and parked on a branch.

## State of the live box

- Android ADB backend (`gk-gamehost-adb`, `gk-perception`, `gk-actions`, `gk-gateway`) is up. `gk-actions` runs `dadecdb`.
- **Last produce run** (`data/produce/runs/20261211-115758-初-legend-葛城リーリヤ_Agitato_.json`): reached the Week 18 Final Exam and **failed it (不合格)** with `Vo 938 / Da 532 / Vi 1941` (3,411 total, `stamina 15/36` at the end). Final needed top‑3 (rival 3rd ≈ 33k–87k; our score was far under). Not an SS+/SSS run.
- Closeout after the failed final (`再挑戦確認` → `プロデュース終了`) was fixed in `dadecdb` and re-queued twice, but I did **not** confirm the game is back on Home: `/api/scene` returned 0 elements and the last two `produce-play` runs only logged `unknown` screens at step 1–4. **First thing next session: look at `/api/frame.jpg`**, get the game to Home manually/by queue, and check whether a stray run state remains.
- Disk: `~/.t3/worktrees` is now a symlink to `/media/t3-worktrees` (146 stale worktrees deleted, `/` back to ~81 %). Re-check `df -h /` before spawning many worktrees; prune merged ones with `git worktree remove`.

## Why our produce fails exams humans never fail (2026-12-12, branch `t3/midterm-research`)

Root causes, biggest first (details and tables: docs/architecture.md, Produce emulator results):

1. **Emulator exam search was 16 rollouts per decision.** On identical exam states 128 rollouts passed 5 of the 6 failed midterms. Now `exam_rollouts` = 128 by default. This alone takes the emulator's midterm pass from 84–90 % to 98–100 %.
2. **Exam multipliers were 0.63–0.86 × the game's** (`curve‰/1000` instead of the stage % formula with the 審査基準 shortfall factor, +100 %, × 1.5 calibrated on the live midterm's read %). Fixed in `master::exam_score_mults`; this also changes the live agent's card/drink valuations (`produce_master.ExamSpec.score_mults` passes criteria now; rebuild gk-py).
3. **Challenge P-item rivals were a flat 1.31×**; in the game each trigger adds 8 % / 15 % / 8 %, up to 2.25× (+125 %). Midterm ≈ 1.6–1.8×, final ≈ 1.8–2.1× now.
4. **Exam turn types** now follow the 審査基準 weights (both live exams match exactly); **Legend lessons** split the score past clear over all three stats (140 / 55 / 55 at W4 PERFECT, as guides say).
5. **Live: produce battles played from an empty deck.** The 2026-12-11 midterm's stage file has `deck: []` and a lesson read 1 card of 22: the Android pile read fails in produce battles, so the live search ran without the deck. `road.deck_with_spec_fallback` now plays from the run's deck (`battle_spec["deck"]`) when the read is short. Likely the main reason the live midterm scored 6468, against an emulator median of 21–31k at similar stats. Verify on the next live run (look for the 「deck read N cards」 warn step), and fix the pile read itself.

Still open:
- **The final** (10–24 % pass): stats ≈ 3700 at the final vs 4600–5000 for humans, 2 of 3 stats under the final criteria, 17-card decks without memories. Needs the support-card / memory loadout model (other branch) and PERFECT lessons (W16 PERFECT only 43 %; `--lesson-rollouts 128` adds about +200 stats and +700 評価値).
- Retries: free only while `本日あとN回無料` shows; cost after that unknown, so the agent keeps ending the run and the guard blocks 再挑戦 (docs/architecture.md, Live pass line and retries). Read the price from a live screen with the allowance spent before enabling it.
- `PRODUCE_EXAM_MULT_SCALE` = 1.5 rests on 5 reads from one run; check it on the next live exam's schedule popup (HUD stats + read %).
- One emulator midterm (agitato-live, seed 88) ended at 体力 35/36 with 7613 holding 国民的アイドル+: replay it, it looks like a play or engine fault.
- Pre-existing failure: `tests/agent/test_produce.py::test_pdrink_3pick_full_and_two_step_confirm_no_preview_retap` fails on `3362daa` too.

## Merged this session (all on `origin/main`)

`eae1dfb` commu speaker/SKIP loop · `a51a30b` event_choice preview vs popup_reward · `a2f48ab` `gk-exam` `BattleUtility`/`ScoreCurve` · `d7f99a3` `gk-produce` `rating.rs` + `sim.rs` + `produce_sim` CLI · `dadecdb` Week 17 `再挑戦確認` OCR (`プロデース`).
Earlier in the same session (see `git log`): Lesson PERFECT end‑HP search, slot‑20-only guard, Challenge P‑item recommender, 特別指導, Android read_piles, ColorOS dead band, etc.

## BattleUtility + `v_hp` wiring (finished on its branch, not merged)

Branch **`t3/battle-utility-vhp-wiring`** (worktree `/media/t3-worktrees/gakumas/t3-bce67c6e-7e5d8846eaa05e49`) is finished and tested: `cargo test --workspace`, `cargo build --release -p gk-py`, `pytest tests/agent/test_produce.py tests/agent/test_road.py` (with `GK_DATA` set) all pass. `produce_sim --compare-hp-opt` (50 runs): default +1039 ± 370 評価値, agitato-live +980 ± 491; Vo/Da no longer starved. Ablations: the gain is all the schedule; battle utility is neutral, and pricing HP/drinks in the Midterm was harmful, so both exams now put `hp_weight = drink_weight = 0`. Tables: docs/architecture.md, Produce emulator results. Live path: `battle_spec["battle_utility"]` → `road.play_battle` → `sim.set_battle_utility`; `ProduceState.rest_weeks` feeds `rests_left`. After merge: rebuild `gk-py` and restart `gk-actions`.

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
3. Merge `t3/battle-utility-vhp-wiring` (finished, see above), rebuild `gk-py`, restart `gk-actions`.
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
