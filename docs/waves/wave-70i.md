# Wave 70I — Fix `day_reset` Wednesday Gacha-Ticket Login-Bonus Recovery

## Goal

Fix `day_reset.py` return-to-title recovery stopping with `stopped safely: return-to-title recovery (unsafe transition)` on the Wednesday login-bonus campaign banner (`毎週水曜日は学マスの日` + `開催期間` + `学マ水曜日ガシャチケット`) during Live Run #28's `05:00 JST` daily reset (`20261229-201207-初-legend-氷渡香名江_メタモルフォーゼ_`), in pure Python with zero Rust changes and strictly fail-closed guardrails.

## Commit SHA

- Branch: `t3/wave-70i-day-reset-login-banner`
- Commit: `pending` (local commit on branch)

## Root Cause

On `/tmp/run28_meta_paused8_scene.json` (`seq: 34776`), the `05:00 JST` daily-reset flow cleared `日付変更`, `TAP TO START`, and the TVCM login bonus, then landed on the buttonless, dialogless `学マ水曜日` (`每週水曜日は学マスの日` + `開催期間:2027/01/0604:59まで`) overlay awarding a free `学マ水曜日ガシャチケット` (instead of `250 ジュエル`):

1. Rust `guard::is_wednesday_login_bonus_screen` (invoked via `produce_guard.classify_danger` / `check_tap`) unconditionally disqualified `"ガシャ"` / `"ガチャ"` without stripping `ガシャチケット` / `ガチャチケット` (unlike `is_login_bonus_overlay_screen`), so `guard.classify(view).dangerous` returned `True` (`category='gacha', pattern='ガシャ', matched_text='学マ水曜日ガシャチケット'`) and `day_reset.recover()` raised `ValueError("unsafe transition")` after 3 danger reads.
2. Python `day_reset._WEDNESDAY_LOGIN_BLOCKED` also listed bare `"ガシャ"` / `"ガチャ"`, so `_wednesday_login_anchor(view)` and `day_reset.step(view)` returned `None` instead of recognizing the OCR-anchored header `每週水曜日は学マスの日`.

## Key Changes

- [`server/gk/agent/day_reset.py`](../../server/gk/agent/day_reset.py):
  - Replaced bare `"ガシャ"`, `"ガチャ"` in `_WEDNESDAY_LOGIN_BLOCKED` with explicit gacha-action/screen disqualifiers (`10回引く`, `1回引く`, `提供割合`, `ガシャ詳細`, `プラチナガシャ`, `ピックアップガシャ`, `ステップアップガシャ`, `スカウトガシャ`, `短縮`) while preserving all spend/purchase/shop/jewel-spend/billing/destructive tokens.
  - Added single shared fail-closed validator `_wednesday_login_items_valid(items)` (rejects any `dialog`, `button`, modal control `OK`/`はい`/`いいえ`/`閉じる`/`開始する`, `_WEDNESDAY_LOGIN_BLOCKED` substring, or `_has_non_ticket_gacha(t)`; requires `開催期間` and a unique `毎週水曜日は学マスの日` `text`/`icon` anchor) used by both `_wednesday_login_anchor(v)` and `sanitize_wednesday_ticket_items(items)`.
  - Added `sanitize_wednesday_ticket_items(items)` to rewrite verified `ガシャチケット` / `ガチャチケット` reward labels to `チケット` on `text`/`icon` items only when `_wednesday_login_items_valid(items)` holds.
- [`server/gk/agent/produce_guard.py`](../../server/gk/agent/produce_guard.py):
  - Added `_guard_items(scene)` (fast-path gated on `"チケット"` in `text`/`icon` items, delegating to `day_reset.sanitize_wednesday_ticket_items`) and wired it into `classify_danger()` and `check_tap()`.
  - `label_raw` in `check_tap()` is never sanitized, so tapping any label containing `ガシャ` / `ガチャ` (including `学マ水曜日ガシャチケット` itself) remains strictly blocked (`GuardBlocked [gacha]`).
- [`server/tests/agent/test_day_reset.py`](../../server/tests/agent/test_day_reset.py):
  - Added `test_wave70i_wednesday_gacha_ticket_login_bonus_recovery_and_fail_closed` covering exact `seq: 34776` positive classification/tap/resume recovery (`每週水曜日は学マスの日` -> `プロデュース中 12週目` -> `再開する`), forbidden ticket-label tap veto, and fail-closed negative checks (`10回引く`, `1回引く`, `ジュエル消費`, `購入する`, `ガシャへ`, `プラチナガシャ`, `ピックアップガシャ`, `提供割合`, `ガシャ詳細`, `交換`, `チケット消費`, `120円`, `ショップ`, `決定`, `有償ジュエル`, buttons, dialogs, and missing anchors).

## Verification / CRN Results

- **Isolated Run #28 saved-frame replay** (`/tmp/run28_meta_paused8_scene.json` + `tmp_path` copy of `20261229-201207-初-legend-氷渡香名江_メタモルフォーゼ_` campaign):
  - `guard.classify(v).dangerous == False`, `day_reset.step(v) == ("login", "每週水曜日は学マスの日 @ (0.6889, 0.0812)")`, `guard.check_tap == "allow"`.
  - `guard.check_tap(v, "学マ水曜日ガシャチケット", ...)` -> `GuardBlocked [gacha]`.
  - `produce_play(resume_campaign="20261229-201207-初-legend-氷渡香名江_メタモルフォーゼ_")` taps `['每週水曜日は学マスの日', 'プロデュース中 12週目', '再開する']` and reaches W12 cleanly.
- **Targeted pytest:** `server/tests/agent/test_day_reset.py` + `server/tests/agent/test_produce_guard.py` (all passed).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Resume Live Run #28 with `resume_campaign="20261229-201207-初-legend-氷渡香名江_メタモルフォーゼ_"` once integrated.
- In a future Rust wave, mirror `is_gacha_ticket_reward_text` inside `crates/gk-produce-ui/src/guard.rs::is_wednesday_login_bonus_screen` and retire the Python `sanitize_wednesday_ticket_items` shim.
