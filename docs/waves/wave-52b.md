# Wave 52B: DRY Cleanup 2C — Split `crates/gk-produce-ui/src/screen.rs` into Cohesive Submodules

## 1. Goal

Split the 10,565-LOC `crates/gk-produce-ui/src/screen.rs` monolith into a clean `crates/gk-produce-ui/src/screen/` module directory (`mod.rs` facade + 7 cohesive submodules) with zero behavioral changes and 100% identical public API surface (`gk_produce_ui::screen` and `gk_produce_ui` re-exports).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-52b.md` (committed on branch `t3/split-produce-ui-screen`).

## 3. Key Changes

Converted `crates/gk-produce-ui/src/screen.rs` (10,565 LOC) into `crates/gk-produce-ui/src/screen/` (10,670 LOC total):

| File | LOC | Responsibility |
|---|---:|---|
| `screen/mod.rs` | 33 | Module facade declaring submodules and re-exporting the exact 44 public items (3 constants, 1 enum, 17 structs, 23 functions) |
| `screen/types.rs` | 868 | Shared constants (`SCREEN_TYPES`, `OVERFLOW_ROW_*`, UI noise/marker/modal tables, `POLICY[OFFER-04]`) and portable data types (`ScreenKind`, `UiTarget`, `ScreenInfo`, `BattleHud`, `ParsedWeek*`, `CardOffers`, `DrinkOffers`, `DeckPicker`, `ConsultShop`, `EventChoices`, `ResultScreen`, etc.) |
| `screen/helpers.rs` | 1,549 | Text normalization, fuzzy OCR matching (`clean_text`, `norm_scene_text`, `name_key`, `like_text`, `ocr_similar`, `ocr_close_label`), element finders (`find_consult_exit`, `find_supply_gift_target`), and pure-Rust pattern matchers |
| `screen/catalog.rs` | 1,122 | `ScreenCatalog`, `DescEntry` similarity scoring, catalogue matching (`match_catalogue_name`, `base_card_name`, `is_trouble_card`), and popup/reveal name extractors |
| `screen/classify.rs` | 3,108 | Screen classification helpers (setup wizard, rental/challenge/support/memory pickers, modals, home lobby), `parse_battle_hud`, `inspect_produce_screen`, and `classify_produce_screen` |
| `screen/week.rs` | 1,031 | Weekly schedule, HUD stat/stamina/P-point, and SP-badge parsers (`parse_week_status`) |
| `screen/offers.rs` | 1,228 | Card offer, P-drink offer/overflow (`score_overflow_row_text`, `POLICY[OFFER-04]`), deck picker (`parse_deck_picker`), and `extract_bottom_bar_drinks` |
| `screen/consult_event.rs` | 1,731 | Consult / tokubetsu shop (`parse_consult_shop`), event choice (`parse_event_choices`), and result screen (`parse_result_screen`) parsers |

- Preserved all existing `POLICY[OFFER-04]` tags verbatim and added zero hardcoded coordinates or card names.
- Untouched outside `crates/gk-produce-ui/src/` (`gk-exam`, `gk-py`, `gk-produce`, `server/` unchanged).

## 4. Verification / CRN Results

- `GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce-ui`: **177 passed, 0 failed, 0 ignored** (`21` unit + `52` guard_tests + `80` screen_tests + `24` training_receipt; `0 warnings`).
- `GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release --workspace`: **529 passed, 0 failed, 12 ignored** (`0 warnings`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Optional follow-up: split `screen/classify.rs` further if new screen classifiers grow it past ~3.5k LOC.
