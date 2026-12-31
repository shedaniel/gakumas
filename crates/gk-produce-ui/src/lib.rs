//! Cold UI / OCR / safety guardrail / screen-parsing / training-receipt modules
//! split out of `gk-produce` so `[profile.dev-release]` compiles them at `opt-level = 0`
//! while keeping `gk-produce` (`master`, `sim`, `pick`, `loadout`) and `gk-exam` at `-O3`.

pub mod account_guard;
pub mod event;
pub mod guard;
pub mod ocr_norm;
pub mod offer_key;
pub mod screen;
pub mod training_receipt;

pub use guard::{
    DangerMatch, DangerReport, ElementInput, GuardAuditEntry, GuardDecision, GuardPolicy,
    ProduceGuard, SceneInput, SceneItem, check_card_reroll_tap, check_tap, classify_danger,
    norm_guard_text,
};

pub use ocr_norm::{
    IconGlyphOptions, MatchCanonicalOptions, OcrBox, collapse_double_plus, contains_ui_select_cue,
    fold_dakuten, fold_jp_ocr, is_aligned_icon_glyph, is_aligned_icon_glyph_f64, match_canonical,
    parse_pct_with_icon, strip_icon_glyphs, strip_picker_icon_prefix,
};

pub use screen::{
    BattleHud, CardOffers, ConsultShop, CustomOptionRow, DeckPicker, DrinkOffers, EventChoices,
    InspectOptions, OVERFLOW_ROW_FALLBACK_Y, OVERFLOW_ROW_TAP_X, OfferCandidate, OverflowDrinkRow,
    ParsedStats, ParsedWeekOption, ParsedWeekStatus, ResultScreen, SCREEN_TYPES, ScreenCatalog,
    ScreenInfo, ScreenKind, UiTarget, base_card_name, classify_produce_screen, clean_text,
    extract_bottom_bar_drinks, find_consult_exit, find_supply_gift_target,
    inspect_produce_screen, is_trouble_card, like_text, match_catalogue_name, name_key,
    norm_scene_text, parse_battle_hud, parse_card_offers, parse_consult_shop, parse_deck_picker,
    parse_drink_offers, parse_event_choices, parse_result_screen, parse_week_status,
    score_overflow_row_text,
};

pub use training_receipt::{
    TRAINING_SUCCESS_SUFFIX, extract_training_success_lines, extract_training_success_matches,
    find_balance_row, fold_blurred_hud_digits, group_preview_rows, is_provable_transition,
    tokubetsu_card_title, tokubetsu_match_card_title, tokubetsu_match_option_label,
    tokubetsu_option_label,
};
