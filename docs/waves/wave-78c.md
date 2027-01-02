# Wave 78C — Close Final `AccountGuard` Shadow Denials (Enforce-Ready)

## Goal

Close the final 4 post-Wave-76Y `AccountGuard` shadow-denial classes observed on Run #5 (`20270101-095402` and `20270101-102907`), plus the early-run `20270101-055403` and `20270101-062458` edges, reaching **`0` reproducible shadow denials** across Runs #3–#5 while keeping `GK_ACCOUNT_GUARD=shadow` as the default (pending 1 full live `0`-denial shadow run before flipping default to `enforce`) and preserving all fail-closed account safety invariants.

## Commit SHA

Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78c.md`.

## Key Changes

- **Anchor-derived `Pドリンク所持上限` overflow scroll & checkbox toggle (`SelectOffer`, `InProduce`):**
  - Added shared `controls::overflow_modal_anchors` + `controls::is_safe_overflow_row_card` + `controls::overflow_layout_matches` in `crates/gk-produce-ui/src/account_guard/controls.rs`, and extended `server/gk/agent/account_guard.py::_layout_target` to independently recompute `produce._overflow_list_swipe` (`手持ちのドリンク` vertical drags) and `produce._bind_overflow_rows` (visible overflow row checkbox points).
  - Updated `crates/gk-produce-ui/src/account_guard.rs` to permit `drag_to` for `(Capability::SelectOffer, Lease::InProduce)` exclusively via `layout_matches` (`SelectOffer` in `accepts` still requires `drag_to.is_none()`).
  - Strictly rejects clipped off-screen Row 0 (`受け取ったドリンク` missing while scrolled down), clipped off-screen Row 3 (no tile), active/non-row button overlaps, dialogs, or wrong leases; zero hardcoded coordinates or drink names.
- **Explicit verified `ticket_retry` capability & `InProduce` lease on `exam_ranking`:**
  - Added `Capability::TicketRetry` (`"ticket_retry"`) in `crates/gk-produce-ui/src/account_guard.rs` and mapped `retry_final` / `confirm_final_ticket` in `server/gk/agent/account_guard.py` by verified payment currency (`free` / `amount=0` → `free_retry`; `retry_allowance` / `item-produce_continue-1` with `amount=1` → `ticket_retry`; jewel or unknown/multi-amount payments → `None`).
  - Moved `exam_ranking` into `_IN_PRODUCE` in `account_guard.py::lease_for` so W10/W18 `exam_ranking` (before `次へ` / `result` / `post_produce`) keeps `Lease::InProduce`; restricted both `FreeRetry` and `TicketRetry` to `Lease::InProduce` while permitting `AdvanceRanking` under `InProduce | PostProduce`.
  - Added `controls::has_retry_blocked_cue` (reusing `guard::matches_stone_re`, `guard::matches_standalone_stone_re`, `guard::matches_price_re`), `controls::is_verified_free_retry` (strictly requiring `本日あと1回無料`), and `controls::is_verified_ticket_retry` + `controls::ticket_modal_balance_valid` (strictly requiring attached `あと[1-9]回` on `ExamRanking` or verified `再挑戦チケット` / remaining-count `再挑戦確認` modal with zero `ジュエル`, `無償`, `有償`, `石`, price/yen, `あと0回`, `0/N`, multi-ticket, inline/merged zero balances `所持0枚`/`所持枚数0枚`/`所持:0`/`所持チケット:0`/`0枚`/`0→0`/`272→270`, unreadable/duplicate `所持`, or missing-cue retries; guarding `type(amount) is int` in `account_guard.py::capability_for` and removing dead `_ACTIONS` retry entries).
  - Updated `tools/agent/replay_account_guard.py::shadow_checks` to recompute `capability_for` and `lease_for` for non-internal planned taps so offline `--shadow-run` replays exercise the current capability and lease mapping.
- **Post-produce `FinishMemory` (`プロデュース` tab & floating `次へ`):**
  - Updated `crates/gk-produce-ui/src/screen/classify.rs::find_bottom_next_el` and `guard.rs::has_bottom_next_button` (`is_clipped_bottom_next_button`) to recognize unique centered wide bottom primary `次` / `次ヘ` buttons (`w >= 0.20`, `cx in 0.35..=0.65`, or pixel equivalent) on generated-memory detail screens (`102907` `ステージ` tab → `プロデュース` tab).
  - Added `controls::is_passive_memory_ability_overlap` in `bound_item` so wide scrolled background `secondary` ability rows (`初期Pポ`) behind the floating primary `次へ` button on verified generated-memory detail/comparison screens do not veto binding, while overlapping `削除`, `購入`, `再生成`, `決定`, or `キャンセル` buttons remain strictly denied.
- **Early-run `055403` & `062458` edges:**
  - `controls::navigation`: accepts unique primary truncated `EGEN` / `EGEND` / `LEGEN` on `ScenarioSelect` when `LEGEND` / `レジェンド` / `レシェンド` is independently present on screen.
  - `controls::is_inner_tile_art_button`: ignores 1–2 char non-Japanese `secondary` bottle/card-art OCR noise buttons (`B`) strictly contained inside the matching `SelectOffer` tile (`ブーストエキス`).
  - `controls::selected_class_tile` (sharing `has_schedule_tooltip_above` with `selected_consult_tile`): binds `授業` 2nd tap on `WeekSchedule` with the `授業` tooltip above and unique aligned `SELECT`/`SELEC`/`SELE`/`選択中` badge below.
  - `crates/gk-produce-ui/src/screen/catalog.rs::reward_banner`: recognizes verified trouble-card reveal banners (`眠気 レッスン中1回`) when corroborated by repeated title, `extract_card_popup_name`, and a card tile above.
  - `controls::is_verified_consult_delete`: tolerates a single leading non-digit trashcan-icon OCR glyph (`区 削除 100` on `062458`) on verified `相談` hub `SelectOffer` buttons while keeping memory/account `削除` unconditionally denied.
- **Default mode unchanged:** `GK_ACCOUNT_GUARD` remains `shadow` by default.

## Verification / Replay Results

### `tools/agent/replay_account_guard.py --shadow-run` (Before → After, release `target/release/libgk_py.so`)

| Run | Mode | Recorded Denials | Checked | Unscored | Reproducible Denied (Before → After) |
|---|---|---:|---:|---:|---:|
| `20270101-095402` (藤田ことね【ガラクタロード】) | denials | 5 | 5 | 0 | **5 → 0** |
| `20270101-102907` (藤田ことね【ガラクタロード】) | denials | 3 | 3 | 0 | **3 → 0** |
| `20270101-055403` (藤田ことね【ガラクタロード】) | denials | 6 | 6 | 0 | **5 → 0** |
| `20270101-043601` (葛城リーリヤ【白線】) | denials | 6 | 6 | 0 | **0 → 0** |
| `20270101-053951` (葛城リーリヤ【白線】) | denials | 10 | 2 | 8 (`missing_internal_target`) | **0 → 0** |
| `20270101-025408` (藤田ことね【ガラクタロード】) | denials | 3 | 1 | 2 (`missing_or_reused_input`) | **0 → 0** |
| **Combined (6 required runs)** | **denials (`--max-denials 0`)** | **33** | **23** | **10** | **13 → 0** |
| `20270101-062458` (extra Run #5 segment) | denials | 3 | 2 | 1 (`missing_exact_plan_or_scene`) | **1 → 0** |
| `20270101-070617`, `073217`, `081737` (post-76Y Run #5) | denials | 0 | 0 | 0 | **0 → 0** |
| **Combined (all 10 runs)** | **`--include-allowed`** | **36 / 513** | **424** | **89** | **0 new regressions** (`095402`: `43/43` allowed, `102907`: `26/26` allowed; 12 remaining are pre-detector archived scenes lacking injected `支給ボックス`/`empty rental slot`/`Vi.レッスン`/OCR `次へ`) |

### Test Suites

- `nice -n 10 env CARGO_BUILD_JOBS=4 cargo build --release -p gk-py`: built release `target/release/libgk_py.so`.
- `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **214 passed, 0 failed** (46 unit + 58 guard + 85 screen + 25 training_receipt).
- `pytest -q server/tests/agent/test_account_guard.py server/tests/agent/test_produce_guard.py server/tests/agent/test_memory_finish.py server/tests/agent/test_account_guard_replay.py`: **294 passed, 0 failed** (plus `test_final_retry.py` verified during development).
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean (0 errors).

## Next Steps

- Run 1 full live shadow produce run with the rebuilt `gk-py` binary to confirm `0` live shadow denials before flipping the default `GK_ACCOUNT_GUARD` mode from `shadow` to `enforce`.
