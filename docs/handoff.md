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
5. Fix the Vi HUD misread, then start a new slot‑20 Agitato run (`dry_run=0`, `target_preset=20`).
