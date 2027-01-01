//! Pure, portable OCR-box → structured-screen classification and parsing for
//! 定期公演『初』 レジェンド produce runs (`gk-produce::screen`).
//!
//! Zero Python dependencies and zero external regex crates — reuses [`crate::guard::SceneItem`]
//! and [`crate::guard::classify_danger`] directly so desktop PyO3 (`gk-py`) and future
//! untethered Android advisors (JNI / UniFFI) share a single screen representation.

mod catalog;
mod classify;
pub(crate) use classify::find_bottom_tap_el;
mod consult_event;
mod helpers;
mod offers;
mod types;
mod week;

pub(crate) use catalog::{is_week_action_item, reward_banner};
pub use catalog::{ScreenCatalog, base_card_name, is_trouble_card, match_catalogue_name};
pub use classify::{classify_produce_screen, inspect_produce_screen, parse_battle_hud};
pub use consult_event::{parse_consult_shop, parse_event_choices, parse_result_screen};
pub use helpers::{
    clean_text, find_consult_exit, find_supply_gift_target, like_text, name_key, norm_scene_text,
    ocr_close_label, ocr_similar,
};
pub use offers::{
    extract_bottom_bar_drinks, parse_card_offers, parse_deck_picker, parse_drink_offers,
    score_overflow_row_text,
};
pub use types::{
    BattleHud, CardOffers, ConsultShop, CustomOptionRow, DeckPicker, DrinkOffers, EventChoices,
    InspectOptions, OVERFLOW_ROW_FALLBACK_Y, OVERFLOW_ROW_TAP_X, OfferCandidate, OverflowDrinkRow,
    ParsedStats, ParsedWeekOption, ParsedWeekStatus, ResultScreen, SCREEN_TYPES, ScreenInfo,
    ScreenKind, UiTarget,
};
pub use week::parse_week_status;
