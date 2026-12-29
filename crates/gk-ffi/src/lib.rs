//! Shared Rust companion scanner core (`gk-ffi`) for Android (NDK / JNI / UniFFI).
//!
//! Wraps `gk-produce-ui` (screen classification + OCR normalization) and `gk-produce`
//! (`MasterResolver::from_json_bundle` + `box_v1::BoxV1` accumulator/validator) in a
//! clean stateful [`ScannerSession`] with zero `unsafe` in core logic.
//!
//! Strictly read-only: produces canonical `box_v1` inventory JSON from passively
//! captured OCR scenes and never generates or dispatches game input.

#![deny(unsafe_code)]

pub mod c_abi;
#[cfg(feature = "jni")]
pub mod jni_bridge;
pub mod parser;

use std::collections::{BTreeMap, BTreeSet};

use gk_produce::box_v1::{
    BOX_V1_SCHEMA, BoxIdol, BoxMemory, BoxSupport, BoxV1, BoxV1Error, memory_dedupe_key,
};
use gk_produce::resolve::{MasterJsonBundle, MasterResolver};
use gk_produce_ui::{InspectOptions, SceneItem, ScreenCatalog, inspect_produce_screen};
use serde::{Deserialize, Serialize};
use thiserror::Error;

/// Crate version exported over FFI.
pub const GK_FFI_VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Serialize)]
struct FfiErrorEnvelope {
    ok: bool,
    error: String,
}

/// Shared JSON error envelope serialized by both `c_abi` and `jni_bridge`.
pub(crate) fn ffi_error_json(msg: impl Into<String>) -> String {
    serde_json::to_string(&FfiErrorEnvelope {
        ok: false,
        error: msg.into(),
    })
    .unwrap_or_else(|_| r#"{"ok":false,"error":"serialization error"}"#.to_string())
}

/// Errors returned by [`ScannerSession`].
#[derive(Debug, Error)]
pub enum ScannerError {
    #[error("failed to parse catalogs JSON: {0}")]
    InvalidCatalogsJson(String),
    #[error("failed to load masterdata catalogs: {0}")]
    MasterLoad(String),
    #[error("failed to parse OCR scene JSON: {0}")]
    InvalidSceneJson(String),
    #[error("box_v1 validation failed: {0}")]
    BoxV1(#[from] BoxV1Error),
    #[error("JSON serialization failed: {0}")]
    Serialize(String),
}

/// In-memory masterdata bundle JSON passed to [`ScannerSession::new`].
#[derive(Debug, Clone, Default, Deserialize)]
pub struct CatalogsJson {
    #[serde(default)]
    pub cards: Option<String>,
    #[serde(default)]
    pub items: Option<String>,
    #[serde(default)]
    pub drinks: Option<String>,
    #[serde(default)]
    pub legend: Option<String>,
    #[serde(default)]
    pub supports: Option<String>,
    #[serde(default)]
    pub memories: Option<String>,
    #[serde(default)]
    pub master_rev: Option<String>,
    #[serde(default)]
    pub exported_at: Option<String>,
}

/// Input payload accepted by [`ScannerSession::ingest_scene`].
///
/// Accepts either a bare JSON array of [`SceneItem`] OCR boxes, or an object with
/// `items` plus optional `screen_hint` and pre-structured `observed_*` entries.
#[derive(Debug, Clone, Deserialize)]
#[serde(untagged)]
pub enum OcrSceneInput {
    ItemsOnly(Vec<SceneItem>),
    Envelope {
        #[serde(default)]
        items: Vec<SceneItem>,
        #[serde(default)]
        screen_hint: Option<String>,
        #[serde(default)]
        observed_supports: Vec<BoxSupport>,
        #[serde(default)]
        observed_memories: Vec<BoxMemory>,
        #[serde(default)]
        observed_idols: Vec<BoxIdol>,
    },
}

/// Count of newly added records during a single [`ScannerSession::ingest_scene`] call.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct NewlyAdded {
    pub supports: usize,
    pub memories: usize,
    pub idols: usize,
    pub total: usize,
}

/// Live progress snapshot returned after each ingested frame.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ScanProgress {
    pub supports_count: usize,
    pub memories_count: usize,
    pub idols_count: usize,
    pub screen_kind: String,
    pub produce_screen_kind: String,
    pub newly_added: NewlyAdded,
    pub updated: usize,
    pub frames_ingested: u64,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub warnings: Vec<String>,
}

/// Stateful, read-only companion scanner session.
///
/// Accumulates deduplicated Supports, Memories, and P-Idols across passively captured
/// OCR frames and exports a validated canonical `box_v1` JSON payload.
pub struct ScannerSession {
    resolver: MasterResolver,
    screen_catalog: ScreenCatalog,
    master_rev: Option<String>,
    exported_at: Option<String>,
    support_order: Vec<String>,
    supports: BTreeMap<String, BoxSupport>,
    idol_order: Vec<String>,
    idols: BTreeMap<String, BoxIdol>,
    memory_keys: BTreeSet<String>,
    memories: Vec<BoxMemory>,
    frames_ingested: u64,
    last_screen_kind: String,
    last_produce_screen_kind: String,
}

impl ScannerSession {
    /// Initialize a scanner session from a [`CatalogsJson`] JSON string.
    ///
    /// Reuses [`MasterResolver::from_json_bundle`] directly.
    pub fn new(catalogs_json: &str) -> Result<Self, ScannerError> {
        let catalogs: CatalogsJson = serde_json::from_str(catalogs_json)
            .map_err(|e| ScannerError::InvalidCatalogsJson(e.to_string()))?;
        Self::from_bundle(
            &MasterJsonBundle {
                cards: catalogs.cards.as_deref(),
                items: catalogs.items.as_deref(),
                drinks: catalogs.drinks.as_deref(),
                legend: catalogs.legend.as_deref(),
                supports: catalogs.supports.as_deref(),
                memories: catalogs.memories.as_deref(),
            },
            catalogs.master_rev,
            catalogs.exported_at,
        )
    }

    /// Initialize directly from borrowed [`MasterJsonBundle`] slices.
    pub fn from_bundle(
        bundle: &MasterJsonBundle<'_>,
        master_rev: Option<String>,
        exported_at: Option<String>,
    ) -> Result<Self, ScannerError> {
        let resolver = MasterResolver::from_json_bundle(bundle)
            .map_err(|e| ScannerError::MasterLoad(e.to_string()))?;
        Ok(Self {
            resolver,
            screen_catalog: ScreenCatalog::default(),
            master_rev,
            exported_at,
            support_order: Vec::new(),
            supports: BTreeMap::new(),
            idol_order: Vec::new(),
            idols: BTreeMap::new(),
            memory_keys: BTreeSet::new(),
            memories: Vec::new(),
            frames_ingested: 0,
            last_screen_kind: "unknown".to_string(),
            last_produce_screen_kind: "unknown".to_string(),
        })
    }

    /// Clear accumulated inventory entries while keeping loaded masterdata catalogs.
    pub fn reset(&mut self) {
        self.support_order.clear();
        self.supports.clear();
        self.idol_order.clear();
        self.idols.clear();
        self.memory_keys.clear();
        self.memories.clear();
        self.frames_ingested = 0;
        self.last_screen_kind = "unknown".to_string();
        self.last_produce_screen_kind = "unknown".to_string();
    }

    /// Set ISO-8601 UTC export timestamp (`exported_at`) included in `box_v1`.
    pub fn set_exported_at(&mut self, iso_utc: impl Into<String>) {
        self.exported_at = Some(iso_utc.into());
    }

    /// Set masterdata revision metadata (`master_rev`) included in `box_v1`.
    pub fn set_master_rev(&mut self, rev: impl Into<String>) {
        self.master_rev = Some(rev.into());
    }

    /// Current accumulated counts without ingesting a new frame.
    pub fn progress(&self) -> ScanProgress {
        ScanProgress {
            supports_count: self.supports.len(),
            memories_count: self.memories.len(),
            idols_count: self.idols.len(),
            screen_kind: self.last_screen_kind.clone(),
            produce_screen_kind: self.last_produce_screen_kind.clone(),
            newly_added: NewlyAdded::default(),
            updated: 0,
            frames_ingested: self.frames_ingested,
            warnings: Vec::new(),
        }
    }

    /// Ingest one OCR scene JSON payload, update deduplicated state, and return [`ScanProgress`].
    pub fn ingest_scene(&mut self, ocr_scene_json: &str) -> Result<ScanProgress, ScannerError> {
        let input: OcrSceneInput = serde_json::from_str(ocr_scene_json)
            .map_err(|e| ScannerError::InvalidSceneJson(e.to_string()))?;

        let (items, screen_hint, extra_supports, extra_memories, extra_idols) = match input {
            OcrSceneInput::ItemsOnly(items) => (items, None, Vec::new(), Vec::new(), Vec::new()),
            OcrSceneInput::Envelope {
                items,
                screen_hint,
                observed_supports,
                observed_memories,
                observed_idols,
            } => (
                items,
                screen_hint,
                observed_supports,
                observed_memories,
                observed_idols,
            ),
        };

        let screen_info =
            inspect_produce_screen(&items, &self.screen_catalog, InspectOptions::default());
        let produce_screen_kind = screen_info.kind.as_str().to_string();
        let extracted = parser::extract_scene(
            &items,
            &screen_info,
            &self.resolver,
            screen_hint.as_deref(),
        );

        let mut newly_added = NewlyAdded::default();
        let mut updated = 0usize;
        let mut warnings = Vec::new();

        for sup in extracted.supports.into_iter().chain(extra_supports) {
            match self.merge_support(sup) {
                Ok(MergeOutcome::Added) => newly_added.supports += 1,
                Ok(MergeOutcome::Updated) => updated += 1,
                Ok(MergeOutcome::Duplicate) => {}
                Err(w) => warnings.push(w),
            }
        }

        for idol in extracted.idols.into_iter().chain(extra_idols) {
            match self.merge_idol(idol) {
                Ok(MergeOutcome::Added) => newly_added.idols += 1,
                Ok(MergeOutcome::Updated) => updated += 1,
                Ok(MergeOutcome::Duplicate) => {}
                Err(w) => warnings.push(w),
            }
        }

        for mem in extracted.memories.into_iter().chain(extra_memories) {
            match self.merge_memory(mem) {
                Ok(MergeOutcome::Added) => newly_added.memories += 1,
                Ok(MergeOutcome::Updated) => updated += 1,
                Ok(MergeOutcome::Duplicate) => {}
                Err(w) => warnings.push(w),
            }
        }

        newly_added.total = newly_added.supports + newly_added.memories + newly_added.idols;
        self.frames_ingested += 1;
        self.last_screen_kind = extracted.screen_kind.clone();
        self.last_produce_screen_kind = produce_screen_kind.clone();

        Ok(ScanProgress {
            supports_count: self.supports.len(),
            memories_count: self.memories.len(),
            idols_count: self.idols.len(),
            screen_kind: extracted.screen_kind,
            produce_screen_kind,
            newly_added,
            updated,
            frames_ingested: self.frames_ingested,
            warnings,
        })
    }

    /// Ingest one OCR scene JSON payload and return [`ScanProgress`] serialized as JSON.
    pub fn ingest_scene_json(&mut self, ocr_scene_json: &str) -> Result<String, ScannerError> {
        let progress = self.ingest_scene(ocr_scene_json)?;
        serde_json::to_string(&progress).map_err(|e| ScannerError::Serialize(e.to_string()))
    }

    /// Build and validate the current accumulated [`BoxV1`] payload fail-closed.
    pub fn export_box_v1(&self) -> Result<BoxV1, ScannerError> {
        let supports = self
            .support_order
            .iter()
            .filter_map(|id| self.supports.get(id).cloned())
            .collect();
        let idols = self
            .idol_order
            .iter()
            .filter_map(|id| self.idols.get(id).cloned())
            .collect();
        let bx = BoxV1 {
            schema: Some(BOX_V1_SCHEMA.to_string()),
            v: None,
            exported_at: self.exported_at.clone(),
            master_rev: self.master_rev.clone(),
            idols,
            supports,
            memories: self.memories.clone(),
            friend_rentals: Vec::new(),
        };
        bx.validate()?;
        Ok(bx)
    }

    /// Validate via [`BoxV1::validate`] and return canonical minified `box_v1` JSON.
    pub fn export_box_v1_json(&self) -> Result<String, ScannerError> {
        let bx = self.export_box_v1()?;
        Ok(bx.to_json()?)
    }

    fn merge_support(&mut self, sup: BoxSupport) -> Result<MergeOutcome, String> {
        // Validate candidate fail-closed against BoxV1 rules before mutating session state.
        let probe = BoxV1 {
            schema: Some(BOX_V1_SCHEMA.to_string()),
            supports: vec![sup.clone()],
            ..Default::default()
        };
        probe.validate().map_err(|e| e.to_string())?;

        let new_key = (sup.limit_break.unwrap_or(0), sup.level.unwrap_or(0));
        match self.supports.get_mut(&sup.id) {
            Some(cur) => {
                let cur_key = (cur.limit_break.unwrap_or(0), cur.level.unwrap_or(0));
                if new_key > cur_key {
                    *cur = sup;
                    Ok(MergeOutcome::Updated)
                } else {
                    Ok(MergeOutcome::Duplicate)
                }
            }
            None => {
                self.support_order.push(sup.id.clone());
                self.supports.insert(sup.id.clone(), sup);
                Ok(MergeOutcome::Added)
            }
        }
    }

    fn merge_idol(&mut self, idol: BoxIdol) -> Result<MergeOutcome, String> {
        let probe = BoxV1 {
            schema: Some(BOX_V1_SCHEMA.to_string()),
            idols: vec![idol.clone()],
            ..Default::default()
        };
        probe.validate().map_err(|e| e.to_string())?;

        let new_key = (idol.limit_break, idol.training_level.unwrap_or(0));
        match self.idols.get_mut(&idol.id) {
            Some(cur) => {
                let cur_key = (cur.limit_break, cur.training_level.unwrap_or(0));
                if new_key > cur_key {
                    *cur = idol;
                    Ok(MergeOutcome::Updated)
                } else {
                    Ok(MergeOutcome::Duplicate)
                }
            }
            None => {
                self.idol_order.push(idol.id.clone());
                self.idols.insert(idol.id.clone(), idol);
                Ok(MergeOutcome::Added)
            }
        }
    }

    fn merge_memory(&mut self, mem: BoxMemory) -> Result<MergeOutcome, String> {
        let probe = BoxV1 {
            schema: Some(BOX_V1_SCHEMA.to_string()),
            memories: vec![mem.clone()],
            ..Default::default()
        };
        probe.validate().map_err(|e| e.to_string())?;

        let key = memory_dedupe_key(&mem);
        if self.memory_keys.insert(key) {
            self.memories.push(mem);
            Ok(MergeOutcome::Added)
        } else {
            Ok(MergeOutcome::Duplicate)
        }
    }
}

enum MergeOutcome {
    Added,
    Updated,
    Duplicate,
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::{CStr, CString};
    use std::path::PathBuf;

    use gk_produce::loadout::LoadoutCatalogs;
    use gk_produce::master::ProduceMaster;

    fn synthetic_catalogs_json() -> String {
        let supports = serde_json::json!({
            "supports": [
                {"id": "s_card-3-0017", "name": "おいしい顔、いただき〜！", "plan": "フリー", "rarity": "SSR", "lines": []},
                {"id": "s_card-3-0110", "name": "きみは、自慢の生徒です", "plan": "センス", "rarity": "SSR", "lines": []},
                {"id": "s_card-2-0005", "name": "放課後のひととき", "plan": "ロジック", "rarity": "SR", "lines": []},
                {"id": "s_card-1-0002", "name": "念入りにストレッチ", "plan": "フリー", "rarity": "R", "lines": []}
            ]
        });
        let legend = serde_json::json!({
            "idols": {
                "i_card-kllj-3-004": {
                    "id": "i_card-kllj-3-004",
                    "full_name": "葛城リーリヤ【Agitato】",
                    "character_name": "葛城リーリヤ",
                    "card_name": "Agitato",
                    "plan": "アノマリー",
                    "rarity": "SSR"
                }
            }
        });
        let cards = serde_json::json!([
            {"id": "p_card-01-ido-3_246", "name": "夏夜に咲く思い出+", "plan": "アノマリー", "rarity": "SSR", "lines": []},
            {"id": "p_card-01-men-2_011", "name": "静かな意志+", "plan": "センス", "rarity": "SR", "lines": []}
        ]);
        let items = serde_json::json!([
            {"id": "pitem_01-3-346-0", "name": "天性の才能", "plan": "アノマリー", "rarity": "SSR", "lines": []}
        ]);
        let memories = serde_json::json!({
            "gifts": [],
            "abilities": [
                {"id": "ability-vocal-sp-03", "name": "レッスン開始時ボーカルSP率上昇", "plan": "フリー", "rarity": "SSR", "lines": []}
            ]
        });
        serde_json::json!({
            "supports": supports.to_string(),
            "legend": legend.to_string(),
            "cards": cards.to_string(),
            "items": items.to_string(),
            "memories": memories.to_string(),
            "master_rev": "2026-12-27",
            "exported_at": "2026-12-29T19:00:00Z"
        })
        .to_string()
    }

    #[test]
    fn ingest_supports_and_dedupe_keeps_highest_lb_and_level() {
        let mut session = ScannerSession::new(&synthetic_catalogs_json()).expect("session");

        let frame1 = serde_json::json!([
            {"kind": "text", "text": "サポート詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
            {"kind": "text", "text": "おいしい顔、いただき〜！", "box_xywh": [0.1, 0.20, 0.6, 0.04]},
            {"kind": "text", "text": "Lv.40/45", "box_xywh": [0.1, 0.25, 0.2, 0.04]}
        ])
        .to_string();
        let p1 = session.ingest_scene(&frame1).expect("frame1");
        assert_eq!(p1.screen_kind, "support_detail");
        assert_eq!(p1.supports_count, 1);
        assert_eq!(p1.newly_added.supports, 1);
        assert_eq!(p1.newly_added.total, 1);

        // Same support scrolled again with higher Lv & LB updates in-place without duplicating.
        let frame2 = serde_json::json!([
            {"kind": "text", "text": "サポート詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
            {"kind": "text", "text": "おいしい顔、いただき〜！", "box_xywh": [0.1, 0.20, 0.6, 0.04]},
            {"kind": "text", "text": "Lv.55/55", "box_xywh": [0.1, 0.25, 0.2, 0.04]},
            {"kind": "text", "text": "上限解放 3", "box_xywh": [0.4, 0.25, 0.2, 0.04]}
        ])
        .to_string();
        let p2 = session.ingest_scene(&frame2).expect("frame2");
        assert_eq!(p2.supports_count, 1);
        assert_eq!(p2.newly_added.supports, 0);
        assert_eq!(p2.updated, 1);

        // Lower Lv/LB sighting must not downgrade.
        let p3 = session.ingest_scene(&frame1).expect("frame3");
        assert_eq!(p3.supports_count, 1);
        assert_eq!(p3.newly_added.supports, 0);
        assert_eq!(p3.updated, 0);

        let exported = session.export_box_v1_json().expect("export");
        let parsed = BoxV1::from_json(&exported).expect("valid box_v1");
        assert_eq!(parsed.supports.len(), 1);
        assert_eq!(parsed.supports[0].id, "s_card-3-0017");
        assert_eq!(parsed.supports[0].level, Some(55));
        assert_eq!(parsed.supports[0].limit_break, Some(3));
    }

    #[test]
    fn ingest_memory_and_idol_and_dedupe() {
        let mut session = ScannerSession::new(&synthetic_catalogs_json()).expect("session");

        let mem_frame = serde_json::json!([
            {"kind": "text", "text": "メモリー詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
            {"kind": "text", "text": "葛城リーリヤ【Agitato】", "box_xywh": [0.1, 0.14, 0.6, 0.04]},
            {"kind": "text", "text": "SS+", "box_xywh": [0.8, 0.14, 0.1, 0.04]},
            {"kind": "text", "text": "Vo 1200", "box_xywh": [0.1, 0.22, 0.2, 0.04]},
            {"kind": "text", "text": "Da 1850", "box_xywh": [0.4, 0.22, 0.2, 0.04]},
            {"kind": "text", "text": "Vi 1600", "box_xywh": [0.7, 0.22, 0.2, 0.04]},
            {"kind": "text", "text": "獲得スキルカード", "box_xywh": [0.1, 0.32, 0.4, 0.04]},
            {"kind": "text", "text": "夏夜に咲く思い出+", "box_xywh": [0.1, 0.38, 0.5, 0.04]},
            {"kind": "text", "text": "アビリティ", "box_xywh": [0.1, 0.50, 0.3, 0.04]},
            {"kind": "text", "text": "レッスン開始時ボーカルSP率上昇", "box_xywh": [0.1, 0.56, 0.7, 0.04]},
            {"kind": "text", "text": "天性の才能", "box_xywh": [0.1, 0.66, 0.4, 0.04]}
        ])
        .to_string();

        let p1 = session.ingest_scene(&mem_frame).expect("mem1");
        assert_eq!(p1.screen_kind, "memory_detail");
        assert_eq!(p1.memories_count, 1);
        assert_eq!(p1.newly_added.memories, 1);

        // Re-ingesting identical memory frame deduplicates cleanly.
        let p2 = session.ingest_scene(&mem_frame).expect("mem2");
        assert_eq!(p2.memories_count, 1);
        assert_eq!(p2.newly_added.memories, 0);

        let idol_frame = serde_json::json!([
            {"kind": "text", "text": "Pアイドル詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
            {"kind": "text", "text": "葛城リーリヤ【Agitato】", "box_xywh": [0.1, 0.18, 0.6, 0.04]},
            {"kind": "text", "text": "才能開花 2", "box_xywh": [0.1, 0.25, 0.25, 0.04]},
            {"kind": "text", "text": "特訓段階 6", "box_xywh": [0.4, 0.25, 0.25, 0.04]}
        ])
        .to_string();
        let p3 = session.ingest_scene(&idol_frame).expect("idol");
        assert_eq!(p3.screen_kind, "idol_detail");
        assert_eq!(p3.idols_count, 1);
        assert_eq!(p3.newly_added.idols, 1);

        let exported = session.export_box_v1_json().expect("export");
        let parsed = BoxV1::from_json(&exported).expect("valid box_v1");
        assert_eq!(parsed.memories.len(), 1);
        assert_eq!(
            parsed.memories[0].idol_card_id.as_deref(),
            Some("i_card-kllj-3-004")
        );
        assert_eq!(parsed.memories[0].plan.as_deref(), Some("A"));
        assert_eq!(parsed.memories[0].stats, Some([1200, 1850, 1600]));
        assert_eq!(parsed.memories[0].rank.as_deref(), Some("SS+"));
        assert_eq!(parsed.memories[0].cards.len(), 1);
        assert!(parsed.memories[0].cards[0].upgraded);
        assert_eq!(parsed.memories[0].abilities, vec!["ability-vocal-sp-03"]);
        assert_eq!(parsed.memories[0].items, vec!["pitem_01-3-346-0"]);
        assert_eq!(parsed.idols.len(), 1);
        assert_eq!(parsed.idols[0].limit_break, 2);
        assert_eq!(parsed.idols[0].training_level, Some(6));
    }

    #[test]
    fn fail_closed_invalid_inputs_and_non_inventory_screens() {
        assert!(ScannerSession::new("{not valid json").is_err());

        let mut session = ScannerSession::new(&synthetic_catalogs_json()).expect("session");
        assert!(session.ingest_scene("{bad scene").is_err());

        // Non-inventory produce screen does not pollute inventory.
        let lobby_frame = serde_json::json!([
            {"kind": "text", "text": "プロデュース", "box_xywh": [0.4, 0.85, 0.2, 0.05]},
            {"kind": "text", "text": "お仕事", "box_xywh": [0.1, 0.7, 0.2, 0.05]}
        ])
        .to_string();
        let p_lobby = session.ingest_scene(&lobby_frame).expect("lobby");
        assert_eq!(p_lobby.supports_count, 0);
        assert_eq!(p_lobby.memories_count, 0);
        assert_eq!(p_lobby.idols_count, 0);

        // Out-of-bounds structured support is rejected with a warning and not stored.
        let bad_envelope = serde_json::json!({
            "items": [],
            "observed_supports": [["s_card-3-0017", 99, 9]]
        })
        .to_string();
        let p_bad = session.ingest_scene(&bad_envelope).expect("envelope");
        assert_eq!(p_bad.supports_count, 0);
        assert!(!p_bad.warnings.is_empty());
    }

    #[test]
    #[allow(unsafe_code)]
    fn c_abi_roundtrip_and_null_safety() {
        unsafe {
            // Null safety
            assert!(c_abi::gk_scanner_new(std::ptr::null()).is_null());
            c_abi::gk_scanner_free(std::ptr::null_mut());
            c_abi::gk_string_free(std::ptr::null_mut());

            let ver_ptr = c_abi::gk_ffi_version();
            assert!(!ver_ptr.is_null());
            let ver = CStr::from_ptr(ver_ptr).to_str().unwrap().to_string();
            c_abi::gk_string_free(ver_ptr);
            assert_eq!(ver, GK_FFI_VERSION);

            let cat_c = CString::new(synthetic_catalogs_json()).unwrap();
            let handle = c_abi::gk_scanner_new(cat_c.as_ptr());
            assert!(!handle.is_null());

            let scene = serde_json::json!([
                {"kind": "text", "text": "サポート詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
                {"kind": "text", "text": "きみは、自慢の生徒です", "box_xywh": [0.1, 0.20, 0.6, 0.04]},
                {"kind": "text", "text": "Lv.50/50", "box_xywh": [0.1, 0.25, 0.2, 0.04]}
            ])
            .to_string();
            let scene_c = CString::new(scene).unwrap();
            let prog_ptr = c_abi::gk_scanner_ingest_scene(handle, scene_c.as_ptr());
            assert!(!prog_ptr.is_null());
            let prog_str = CStr::from_ptr(prog_ptr).to_str().unwrap().to_string();
            c_abi::gk_string_free(prog_ptr);
            let prog: ScanProgress = serde_json::from_str(&prog_str).expect("ScanProgress");
            assert_eq!(prog.supports_count, 1);
            assert_eq!(prog.newly_added.supports, 1);

            let exp_ptr = c_abi::gk_scanner_export_box_v1(handle);
            assert!(!exp_ptr.is_null());
            let exp_str = CStr::from_ptr(exp_ptr).to_str().unwrap().to_string();
            c_abi::gk_string_free(exp_ptr);
            let bx = BoxV1::from_json(&exp_str).expect("valid exported box_v1");
            assert_eq!(bx.supports.len(), 1);
            assert_eq!(bx.supports[0].id, "s_card-3-0110");
            assert_eq!(bx.supports[0].level, Some(50));
            assert_eq!(bx.supports[0].limit_break, Some(2));

            c_abi::gk_scanner_reset(handle);
            let exp2_ptr = c_abi::gk_scanner_export_box_v1(handle);
            let exp2_str = CStr::from_ptr(exp2_ptr).to_str().unwrap().to_string();
            c_abi::gk_string_free(exp2_ptr);
            let bx2 = BoxV1::from_json(&exp2_str).expect("valid empty box_v1");
            assert!(bx2.supports.is_empty());

            c_abi::gk_scanner_free(handle);
        }
    }

    #[test]
    fn real_masterdata_scanner_roundtrip_when_gk_data_set() {
        let Some(data_dir) = std::env::var_os("GK_DATA").map(PathBuf::from) else {
            return;
        };
        let master_dir = data_dir.join("master");
        if !master_dir.join("supports.json").is_file() {
            return;
        }
        let catalogs = serde_json::json!({
            "cards": std::fs::read_to_string(master_dir.join("cards.json")).ok(),
            "items": std::fs::read_to_string(master_dir.join("items.json")).ok(),
            "drinks": std::fs::read_to_string(master_dir.join("drinks.json")).ok(),
            "legend": std::fs::read_to_string(master_dir.join("produce_hajime_legend.json")).ok(),
            "supports": std::fs::read_to_string(master_dir.join("supports.json")).ok(),
            "memories": std::fs::read_to_string(master_dir.join("memories.json")).ok(),
            "master_rev": "real-gk-data"
        })
        .to_string();

        let mut session = ScannerSession::new(&catalogs).expect("load real masterdata");

        // Feed a real support card name with Lv/LB metadata.
        let sup_frame = serde_json::json!([
            {"kind": "text", "text": "サポート詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
            {"kind": "text", "text": "おいしい顔、いただき〜！", "box_xywh": [0.1, 0.20, 0.6, 0.04]},
            {"kind": "text", "text": "Lv.60/60", "box_xywh": [0.1, 0.25, 0.2, 0.04]}
        ])
        .to_string();
        let prog = session.ingest_scene(&sup_frame).expect("ingest real support");
        assert_eq!(prog.supports_count, 1);

        let exported = session.export_box_v1_json().expect("export real box_v1");
        let bx = BoxV1::from_json(&exported).expect("parse real box_v1");
        let cats = LoadoutCatalogs::load(&master_dir).expect("load catalogs");
        let master = ProduceMaster::from_file(master_dir.join("produce_hajime_legend.json"))
            .expect("load master");
        let report = bx
            .validate_against_catalogs(Some(&cats), Some(&master.idols))
            .expect("validate_against_catalogs");
        assert!(report.valid);
        assert!(report.warnings.is_empty(), "warnings: {:?}", report.warnings);
    }

    #[test]
    fn rarity_aware_support_lb_cap_inference() {
        // Direct unit assertions for SSR (40..=60), SR (30..=50), R (20..=40), and unknown.
        for (lb, cap) in [(0, 40), (1, 45), (2, 50), (3, 55), (4, 60)] {
            assert_eq!(parser::infer_lb_from_cap(cap, Some("SSR")), Some(lb));
        }
        assert_eq!(parser::infer_lb_from_cap(35, Some("SSR")), None);
        assert_eq!(parser::infer_lb_from_cap(65, Some("SSR")), None);

        for (lb, cap) in [(0, 30), (1, 35), (2, 40), (3, 45), (4, 50)] {
            assert_eq!(parser::infer_lb_from_cap(cap, Some("SR")), Some(lb));
        }
        assert_eq!(parser::infer_lb_from_cap(25, Some("SR")), None);
        assert_eq!(parser::infer_lb_from_cap(55, Some("SR")), None);

        for (lb, cap) in [(0, 20), (1, 25), (2, 30), (3, 35), (4, 40)] {
            assert_eq!(parser::infer_lb_from_cap(cap, Some("R")), Some(lb));
        }
        assert_eq!(parser::infer_lb_from_cap(15, Some("R")), None);
        assert_eq!(parser::infer_lb_from_cap(45, Some("R")), None);

        // Unknown / missing rarity fails closed.
        assert_eq!(parser::infer_lb_from_cap(40, None), None);
        assert_eq!(parser::infer_lb_from_cap(40, Some("")), None);
        assert_eq!(parser::infer_lb_from_cap(42, Some("SSR")), None);

        // End-to-end ScannerSession: same cap Lv.40/40 infers LB0 for SSR, LB2 for SR, LB4 for R.
        let mut session = ScannerSession::new(&synthetic_catalogs_json()).expect("session");
        for (name, cap_str) in [
            ("おいしい顔、いただき〜！", "Lv.40/40"),
            ("放課後のひととき", "Lv.40/40"),
            ("念入りにストレッチ", "Lv.40/40"),
        ] {
            let frame = serde_json::json!([
                {"kind": "text", "text": "サポート詳細", "box_xywh": [0.1, 0.05, 0.3, 0.04]},
                {"kind": "text", "text": name, "box_xywh": [0.1, 0.20, 0.6, 0.04]},
                {"kind": "text", "text": cap_str, "box_xywh": [0.1, 0.25, 0.2, 0.04]}
            ])
            .to_string();
            session.ingest_scene(&frame).expect("ingest");
        }
        let bx = session.export_box_v1().expect("export");
        assert_eq!(bx.supports.len(), 3);
        let by_id: BTreeMap<_, _> = bx.supports.iter().map(|s| (s.id.as_str(), s)).collect();
        assert_eq!(by_id["s_card-3-0017"].limit_break, Some(0)); // SSR cap 40 -> LB0
        assert_eq!(by_id["s_card-2-0005"].limit_break, Some(2)); // SR  cap 40 -> LB2
        assert_eq!(by_id["s_card-1-0002"].limit_break, Some(4)); // R   cap 40 -> LB4
    }
}
