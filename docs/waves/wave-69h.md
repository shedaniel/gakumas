# Wave 69H — Fix Stale `produce.weekly` Test References

## 1. Goal

Remove stale post-Wave-69A `produce.weekly.queue` monkeypatches from the Python test suite after Wave 69A (`5deeaa65`) removed `weekly` from `server/gk/agent/produce.py`, without weakening assertions or re-introducing `weekly` into `produce.py`.

## 2. Commit SHA

- Branch: `t3/wave-69h-fix-produce-weekly-tests` (`pending` — local commit)

## 3. Root Causes & Key Changes

A full repo audit (`git grep "\.weekly" server/tests/` and `git grep "weekly\." server/ tools/`) found **3** test files that still monkeypatched `produce.weekly.queue` / `p.weekly.queue`, raising `AttributeError: module 'gk.agent.produce' has no attribute 'weekly'` whenever executed:

1. **`server/tests/agent/test_produce_evidence.py`** (`test_offline_controller_exit_records_the_accepted_observations_and_input`): removed stale `monkeypatch.setattr(produce.weekly, "queue", lambda *a, **k: None)`.
2. **`server/tests/agent/test_campaign_replay.py`** (`test_unattended_campaign_replay`): removed stale `monkeypatch.setattr(p.weekly, "queue", lambda *args, **kwargs: None)`.
3. **`server/tests/agent/test_reward_transitions.py`** (`Replay.play`): removed stale `monkeypatch.setattr(p.weekly, "queue", lambda *args, **kwargs: None)`.

Checked `server/gk/agent/activity_schedule.py`: it imports `weekly` solely for `weekly._valid_result(state.midterm_result)` and was left untouched to keep the diff strictly scoped with zero production code changes.

## 4. Verification / Results

- Targeted pytest suite (`test_produce_evidence.py`, `test_weekly_forecasts.py`, `test_campaign_state.py`, `test_produce_web.py`): **85 passed, 1 skipped** (1 skipped in worktree without local `data/` symlink).
- Unskipped verification of `test_produce_evidence.py::test_offline_controller_exit_records_the_accepted_observations_and_input` against `/media/gakumas/data`: **PASS**.
- `test_reward_transitions.py::test_w6_receive_once_through_class_effects_to_schedule` (previously failing with `AttributeError: module 'gk.agent.produce' has no attribute 'weekly'`): **PASS**.
- `git grep "\.weekly" server/tests/`: zero remaining `produce.weekly` / `p.weekly` references.
- `python3 tools/check_policy_tags.py`: **81 policy IDs match the decision policy**.
- `git diff --check`: clean.
- Production / Rust code modified: **No** (test-only + wave docs).

## 5. Next Steps

- Ready for Critic review and integration into `main`.
