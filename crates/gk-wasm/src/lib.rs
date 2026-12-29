//! WebAssembly (`wasm-bindgen`) entry point for the shared portable Rust Gakuen Idolmaster engine.
//!
//! Exposes [`GkEngine`] with JSON-in / JSON-out entry points backed by the exact same
//! `gk-rules`, `gk-exam`, `gk-produce`, and `gk-produce-ui` crates used on native desktop.
//! All static masterdata, rules, and optional distilled Q-model weights are supplied as
//! in-memory strings / byte slices (zero filesystem I/O, zero thread spawning on `wasm32`).

use std::collections::BTreeMap;
use std::sync::Arc;

use gk_exam::{
    Action, CardPool, DistillModel, EndgameConfig, Objective, SearchConfig, SearchResult,
    build_keyed_state, can_use_endgame, endgame_evaluate, evaluate,
};
use gk_produce::box_v1::BoxV1;
use gk_produce::loadout::{AccountBonus, Inventory, load_saved_loadout_json};
use gk_produce::loadout_search::{SearchOptions, fast_search_loadout, search_loadout};
use gk_produce::pick::{
    ProduceStageSpec, WeekHeuristicParams, WeekOptionInput, WeekStatus, normalize_stage_spec,
    recommend_week_action,
};
use gk_produce::resolve::{
    CatalogKind, Constraints, MasterJsonBundle, MasterResolver, ResolveQuery,
};
use gk_produce::sim::{ProduceSimConfig, ProduceSimEnv, SimEnvJsonBundle, SupportLoadout};
use gk_produce_ui::{InspectOptions, SceneItem, ScreenCatalog, inspect_produce_screen};
use gk_rules::{Card, Drink, RuleAliases};
use serde::{Deserialize, Serialize};
use wasm_bindgen::prelude::*;

fn js_err(err: impl std::fmt::Display) -> JsValue {
    JsValue::from_str(&err.to_string())
}

/// JSON bundle matching `$GK_DATA/master` + `rules/` for in-memory [`GkEngine`] initialization.
#[derive(Debug, Clone, Deserialize)]
pub struct BundleJson {
    pub legend: String,
    pub rules_cards: String,
    #[serde(default)]
    pub rules_overrides: Option<String>,
    #[serde(default)]
    pub rules_drinks: Option<String>,
    #[serde(default)]
    pub rules_items: Option<String>,
    #[serde(default)]
    pub customs: Option<String>,
    #[serde(default)]
    pub master_cards: Option<String>,
    #[serde(default)]
    pub master_items: Option<String>,
    #[serde(default)]
    pub master_drinks: Option<String>,
    #[serde(default)]
    pub master_supports: Option<String>,
    #[serde(default)]
    pub master_memories: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(untagged)]
enum InspectScreenRequest {
    ItemsOnly(Vec<SceneItem>),
    WithOptions {
        items: Vec<SceneItem>,
        #[serde(default)]
        options: InspectOptions,
    },
}

#[derive(Debug, Deserialize)]
pub struct RecommendWeekRequest {
    pub status: WeekStatus,
    pub options: Vec<WeekOptionInput>,
    #[serde(default)]
    pub params: WeekHeuristicParams,
}

#[derive(Debug, Deserialize)]
pub struct ExamTurnRequest {
    pub stage: ProduceStageSpec,
    #[serde(default)]
    pub seed: u64,
    #[serde(default)]
    pub budget_s: f64,
    #[serde(default = "default_exam_rollouts")]
    pub max_rollouts: Option<usize>,
    #[serde(default = "default_true")]
    pub use_model: bool,
    #[serde(default = "default_true")]
    pub use_endgame: bool,
    #[serde(default)]
    pub target: Option<f64>,
    #[serde(default)]
    pub turn: Option<usize>,
    #[serde(default)]
    pub score: Option<i64>,
    #[serde(default)]
    pub stamina: Option<i32>,
    #[serde(default)]
    pub genki: Option<i32>,
    #[serde(default)]
    pub impression: Option<i32>,
    #[serde(default)]
    pub focus: Option<i32>,
    #[serde(default)]
    pub motivation: Option<i32>,
    #[serde(default)]
    pub good: Option<i32>,
    #[serde(default)]
    pub perfect: Option<i32>,
    #[serde(default)]
    pub fullpower: Option<i32>,
    #[serde(default)]
    pub enthusiasm: Option<i32>,
    #[serde(default)]
    pub plays_left: Option<i32>,
}

fn default_exam_rollouts() -> Option<usize> {
    Some(128)
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ExamActionSummary {
    pub action: i32,
    pub label: String,
    pub mean: f64,
    pub objective_value: f64,
    pub rollouts: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p_reach: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ExamTurnResponse {
    pub best_action: i32,
    pub best_label: String,
    pub total_rollouts: usize,
    pub used_endgame: bool,
    pub actions: Vec<ExamActionSummary>,
}

#[derive(Debug, Deserialize)]
pub struct SearchLoadoutRequest {
    pub config: ProduceSimConfig,
    #[serde(default)]
    pub supports_inventory_json: Option<String>,
    #[serde(default)]
    pub memories_inventory_json: Option<String>,
    #[serde(default)]
    pub preset_json: Option<String>,
    #[serde(default)]
    pub preset_label: Option<String>,
    #[serde(default)]
    pub options: SearchOptions,
    #[serde(default = "default_true")]
    pub fast: bool,
}

fn action_label(state: &gk_exam::State, action: Action) -> String {
    match action {
        Action::Play(inst) => state.card(inst).name.clone(),
        Action::Rest => "rest".to_string(),
        Action::Drink(slot) => state
            .drinks
            .get(slot)
            .and_then(|d| d.as_ref())
            .map(|d| d.name.clone())
            .unwrap_or_else(|| format!("drink:{slot}")),
    }
}

fn summarize_search_result(
    state: &gk_exam::State,
    res: &SearchResult,
    used_endgame: bool,
) -> ExamTurnResponse {
    let actions = res
        .actions
        .iter()
        .map(|a| ExamActionSummary {
            action: a.action.to_i32(),
            label: action_label(state, a.action),
            mean: a.mean,
            objective_value: a.objective_value,
            rollouts: a.rollouts,
            p_reach: a.p_reach,
        })
        .collect();
    ExamTurnResponse {
        best_action: res.best_action.to_i32(),
        best_label: action_label(state, res.best_action),
        total_rollouts: res.total_rollouts,
        used_endgame,
        actions,
    }
}

/// Portable in-memory Gakuen Idolmaster decision & perception engine exported to JS/WASM.
#[wasm_bindgen]
pub struct GkEngine {
    env: ProduceSimEnv,
    resolver: MasterResolver,
    screen_catalog: ScreenCatalog,
    q_model: Option<DistillModel>,
}

impl GkEngine {
    /// Construct from a JSON bundle string and optional raw `.npz`/`.json` Q-model bytes.
    pub fn from_bundle_json(
        bundle_json: &str,
        q_model_bytes: Option<&[u8]>,
    ) -> Result<Self, String> {
        let bundle: BundleJson = serde_json::from_str(bundle_json)
            .map_err(|e| format!("failed to parse bundle JSON: {e}"))?;

        let env = ProduceSimEnv::from_json_bundle(&SimEnvJsonBundle {
            legend: &bundle.legend,
            rules_cards: &bundle.rules_cards,
            rules_overrides: bundle.rules_overrides.as_deref(),
            rules_drinks: bundle.rules_drinks.as_deref(),
            rules_items: bundle.rules_items.as_deref(),
            customs: bundle.customs.as_deref(),
            master_cards: bundle.master_cards.as_deref(),
            master_supports: bundle.master_supports.as_deref(),
            master_memories: bundle.master_memories.as_deref(),
        })
        .map_err(|e| e.to_string())?;

        let aliases = RuleAliases::from_json(
            &bundle.rules_cards,
            bundle.rules_overrides.as_deref(),
            bundle.rules_items.as_deref(),
            bundle.rules_drinks.as_deref(),
        )
        .map_err(|e| e.to_string())?;

        let mut resolver = MasterResolver::from_json_bundle(&MasterJsonBundle {
            cards: bundle.master_cards.as_deref(),
            items: bundle.master_items.as_deref(),
            drinks: bundle.master_drinks.as_deref(),
            legend: Some(&bundle.legend),
            supports: bundle.master_supports.as_deref(),
            memories: bundle.master_memories.as_deref(),
        })
        .map_err(|e| e.to_string())?;
        resolver.add_rule_aliases(&aliases);

        let screen_catalog =
            ScreenCatalog::from_rules(&env.cards, &env.drinks, &env.items).with_aliases(&aliases);

        let q_model = match q_model_bytes {
            Some(bytes) if !bytes.is_empty() => {
                Some(DistillModel::from_bytes(bytes).map_err(|e| e.to_string())?)
            }
            _ => None,
        };

        Ok(Self {
            env,
            resolver,
            screen_catalog,
            q_model,
        })
    }

    pub fn inspect_screen_inner(&self, scene_json: &str) -> Result<String, String> {
        let req: InspectScreenRequest = serde_json::from_str(scene_json)
            .map_err(|e| format!("failed to parse scene JSON: {e}"))?;
        let (items, opts) = match req {
            InspectScreenRequest::ItemsOnly(items) => (items, InspectOptions::default()),
            InspectScreenRequest::WithOptions { items, options } => (items, options),
        };
        let info = inspect_produce_screen(&items, &self.screen_catalog, opts);
        serde_json::to_string(&info).map_err(|e| e.to_string())
    }

    pub fn resolve_ocr_name_inner(&self, kind: &str, text: &str) -> Result<String, String> {
        let cat_kind: CatalogKind =
            serde_json::from_value(serde_json::Value::String(kind.trim().to_ascii_lowercase()))
                .map_err(|_| format!("unknown catalog kind `{kind}`"))?;
        let res = self.resolver.resolve(
            cat_kind,
            &ResolveQuery {
                text: text.to_string(),
                desc: None,
            },
            &Constraints::default(),
        );
        serde_json::to_string(&res).map_err(|e| e.to_string())
    }

    pub fn recommend_exam_turn_inner(&self, request_json: &str) -> Result<String, String> {
        let req: ExamTurnRequest = serde_json::from_str(request_json)
            .map_err(|e| format!("failed to parse exam turn request: {e}"))?;
        let norm = normalize_stage_spec(&req.stage, Some(&self.env.master))
            .map_err(|e| e.to_string())?;

        let mut merged_lib: BTreeMap<String, Card>;
        let effective_lib = if norm.custom_cards.is_empty() {
            &self.env.cards
        } else {
            merged_lib = self.env.cards.clone();
            for (k, v) in &norm.custom_cards {
                merged_lib.insert(k.clone(), v.clone());
            }
            &merged_lib
        };

        let deck_cards = norm
            .resolve_deck(&norm.deck, effective_lib)
            .map_err(|e| e.to_string())?;
        let (pool, deck_ids) = CardPool::build(&deck_cards, effective_lib);
        let pool = Arc::new(pool);

        let (mut state, _rng) = build_keyed_state(
            Arc::clone(&pool),
            &deck_ids,
            &norm.setup,
            req.seed,
            true,
        );

        let drink_slots: Vec<Option<Arc<Drink>>> = norm
            .drinks
            .iter()
            .map(|name| self.env.drinks.get(name).cloned().map(Arc::new))
            .collect();
        state.set_drink_slots(drink_slots);

        if let Some(turn) = req.turn {
            state.turn = turn;
        }
        if let Some(score) = req.score {
            state.score = score;
        }
        if let Some(stamina) = req.stamina {
            state.stamina = stamina;
        }
        if let Some(genki) = req.genki {
            state.genki = genki;
        }
        if let Some(impression) = req.impression {
            state.impression = impression;
        }
        if let Some(focus) = req.focus {
            state.focus = focus;
        }
        if let Some(motivation) = req.motivation {
            state.motivation = motivation;
        }
        if let Some(good) = req.good {
            state.good = good;
        }
        if let Some(perfect) = req.perfect {
            state.perfect = perfect;
        }
        if let Some(fullpower) = req.fullpower {
            state.fullpower = fullpower;
        }
        if let Some(enthusiasm) = req.enthusiasm {
            state.enthusiasm = enthusiasm;
        }
        if let Some(plays_left) = req.plays_left {
            state.plays_left = plays_left;
        }

        let objective = if state.is_lesson {
            Objective::Lesson
        } else if let Some(t) = req.target {
            Objective::Target(t)
        } else {
            Objective::Mean
        };

        let model = if req.use_model {
            self.q_model.as_ref()
        } else {
            None
        };

        let endgame_cfg = EndgameConfig {
            objective,
            target: req.target,
            seed: req.seed,
            workers: 1,
            ..Default::default()
        };
        let (res, used_endgame) =
            if req.use_endgame && can_use_endgame(&state, endgame_cfg.max_rem_turns) {
            (endgame_evaluate(&state, &endgame_cfg), true)
        } else {
            let search_cfg = SearchConfig {
                budget_s: req.budget_s,
                max_rollouts: req.max_rollouts,
                objective,
                target: req.target,
                seed: req.seed,
                workers: 1,
                ..Default::default()
            };
            (evaluate(&state, &search_cfg, model), false)
        };

        let response = summarize_search_result(&state, &res, used_endgame);
        serde_json::to_string(&response).map_err(|e| e.to_string())
    }

    pub fn recommend_week_inner(&self, request_json: &str) -> Result<String, String> {
        let req: RecommendWeekRequest = serde_json::from_str(request_json)
            .map_err(|e| format!("failed to parse week request: {e}"))?;
        let rec = recommend_week_action(
            &req.status,
            &req.options,
            Some(&self.env.master),
            req.params,
        )
        .map_err(|e| e.to_string())?;
        serde_json::to_string(&rec).map_err(|e| e.to_string())
    }

    pub fn evaluate_terminal_inner(&self, request_json: &str) -> Result<String, String> {
        let req: gk_produce::sim::terminal::Request = serde_json::from_str(request_json)
            .map_err(|e| format!("failed to parse terminal request: {e}"))?;
        let report =
            gk_produce::sim::terminal::evaluate_with_model(&self.env, req, self.q_model.as_ref())
                .map_err(|e| e.to_string())?;
        serde_json::to_string(&report).map_err(|e| e.to_string())
    }

    fn search_loadout_with_inventory(
        &self,
        inv: &Inventory,
        req: SearchLoadoutRequest,
    ) -> Result<String, String> {
        let info = self
            .env
            .master
            .idol_plan(&req.config.idol)
            .ok_or_else(|| format!("unknown idol `{}`", req.config.idol))?;
        let preset_loadout = match req.preset_json.as_deref() {
            Some(json) => {
                let cats = self
                    .env
                    .catalogs
                    .as_ref()
                    .ok_or_else(|| "missing master loadout catalogs".to_string())?;
                load_saved_loadout_json(
                    json,
                    cats,
                    &info.plan,
                    req.options.rental.as_ref(),
                    AccountBonus::default(),
                )
                .map_err(|e| e.to_string())?
            }
            None => SupportLoadout::default(),
        };
        let label = req.preset_label.unwrap_or_else(|| "preset".to_string());
        let report = if req.fast {
            fast_search_loadout(
                &self.env,
                inv,
                &req.config,
                self.q_model.as_ref(),
                (label, preset_loadout),
                req.options,
            )
        } else {
            search_loadout(
                &self.env,
                inv,
                &req.config,
                self.q_model.as_ref(),
                (label, preset_loadout),
                req.options,
            )
        }
        .map_err(|e| e.to_string())?;
        serde_json::to_string(&report).map_err(|e| e.to_string())
    }

    pub fn validate_box_v1_inner(&self, box_v1_json: &str) -> Result<String, String> {
        let bx = BoxV1::from_json(box_v1_json).map_err(|e| e.to_string())?;
        let report = bx
            .validate_against_catalogs(self.env.catalogs.as_ref(), Some(&self.env.master.idols))
            .map_err(|e| e.to_string())?;
        serde_json::to_string(&report).map_err(|e| e.to_string())
    }

    pub fn search_loadout_box_v1_inner(
        &self,
        box_v1_json: &str,
        request_json: &str,
    ) -> Result<String, String> {
        let bx = BoxV1::from_json(box_v1_json).map_err(|e| e.to_string())?;
        let inv = bx.to_inventory()?;
        let req: SearchLoadoutRequest = serde_json::from_str(request_json)
            .map_err(|e| format!("failed to parse loadout search request: {e}"))?;
        self.search_loadout_with_inventory(&inv, req)
    }

    pub fn search_loadout_json_inner(&self, request_json: &str) -> Result<String, String> {
        let req: SearchLoadoutRequest = serde_json::from_str(request_json)
            .map_err(|e| format!("failed to parse loadout search request: {e}"))?;
        let inv = Inventory::from_json(
            req.supports_inventory_json.as_deref(),
            req.memories_inventory_json.as_deref(),
        )
        .map_err(|e| e.to_string())?;
        self.search_loadout_with_inventory(&inv, req)
    }
}

#[wasm_bindgen]
impl GkEngine {
    #[wasm_bindgen(constructor)]
    pub fn new(bundle_json: &str, q_model_npz: Option<Vec<u8>>) -> Result<GkEngine, JsValue> {
        Self::from_bundle_json(bundle_json, q_model_npz.as_deref()).map_err(js_err)
    }

    pub fn version(&self) -> String {
        env!("CARGO_PKG_VERSION").to_string()
    }

    pub fn inspect_screen(&self, scene_json: &str) -> Result<String, JsValue> {
        self.inspect_screen_inner(scene_json).map_err(js_err)
    }

    pub fn resolve_ocr_name(&self, kind: &str, text: &str) -> Result<String, JsValue> {
        self.resolve_ocr_name_inner(kind, text).map_err(js_err)
    }

    pub fn recommend_exam_turn(&self, request_json: &str) -> Result<String, JsValue> {
        self.recommend_exam_turn_inner(request_json).map_err(js_err)
    }

    pub fn recommend_week(&self, request_json: &str) -> Result<String, JsValue> {
        self.recommend_week_inner(request_json).map_err(js_err)
    }

    pub fn evaluate_terminal(&self, request_json: &str) -> Result<String, JsValue> {
        self.evaluate_terminal_inner(request_json).map_err(js_err)
    }

    pub fn validate_box_v1(&self, box_v1_json: &str) -> Result<String, JsValue> {
        self.validate_box_v1_inner(box_v1_json).map_err(js_err)
    }

    pub fn search_loadout_box_v1(
        &self,
        box_v1_json: &str,
        request_json: &str,
    ) -> Result<String, JsValue> {
        self.search_loadout_box_v1_inner(box_v1_json, request_json)
            .map_err(js_err)
    }

    pub fn search_loadout_json(&self, request_json: &str) -> Result<String, JsValue> {
        self.search_loadout_json_inner(request_json).map_err(js_err)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;

    fn repo_root() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf()
    }

    fn gk_data_dir() -> Option<PathBuf> {
        let dir = std::env::var_os("GK_DATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/media/gakumas/data"));
        if dir.join("master/produce_hajime_legend.json").is_file() {
            Some(dir)
        } else {
            None
        }
    }

    fn load_real_bundle_and_model() -> Option<(String, Vec<u8>, PathBuf, PathBuf)> {
        let data = gk_data_dir()?;
        let master = data.join("master");
        let rules = repo_root().join("server/gk/exam/rules");
        let model_path = data.join("models/q_v2.npz");
        if !rules.join("cards.json").is_file() || !model_path.is_file() {
            return None;
        }
        let read_opt = |p: PathBuf| fs::read_to_string(p).ok();
        let bundle = serde_json::json!({
            "legend": fs::read_to_string(master.join("produce_hajime_legend.json")).unwrap(),
            "rules_cards": fs::read_to_string(rules.join("cards.json")).unwrap(),
            "rules_overrides": read_opt(rules.join("overrides.json")),
            "rules_drinks": read_opt(rules.join("drinks.json")),
            "rules_items": read_opt(rules.join("items.json")),
            "customs": read_opt(master.join("customs.json")),
            "master_cards": read_opt(master.join("cards.json")),
            "master_items": read_opt(master.join("items.json")),
            "master_drinks": read_opt(master.join("drinks.json")),
            "master_supports": read_opt(master.join("supports.json")),
            "master_memories": read_opt(master.join("memories.json")),
        });
        let model_bytes = fs::read(&model_path).unwrap();
        Some((bundle.to_string(), model_bytes, master, rules))
    }

    #[test]
    fn engine_loads_from_real_slices_and_matches_native_parity() {
        let Some((bundle_json, model_bytes, master_dir, rules_dir)) = load_real_bundle_and_model()
        else {
            eprintln!("skipping real-data parity test (GK_DATA or rules/ unavailable)");
            return;
        };

        let engine = GkEngine::from_bundle_json(&bundle_json, Some(&model_bytes))
            .expect("GkEngine::from_bundle_json");
        assert_eq!(engine.version(), env!("CARGO_PKG_VERSION"));

        // 1. MasterResolver parity (bundle vs from_dir)
        let mut native_resolver = MasterResolver::from_dir(&master_dir).unwrap();
        let native_aliases = RuleAliases::load(&rules_dir).unwrap();
        native_resolver.add_rule_aliases(&native_aliases);

        let ocr_query = "国民的アイドル";
        let wasm_res_json = engine.resolve_ocr_name_inner("card", ocr_query).unwrap();
        let wasm_res: Option<gk_produce::Resolution> =
            serde_json::from_str(&wasm_res_json).unwrap();
        let native_res = native_resolver.resolve(
            CatalogKind::Card,
            &ResolveQuery {
                text: ocr_query.to_string(),
                desc: None,
            },
            &Constraints::default(),
        );
        assert_eq!(wasm_res, native_res);
        assert_eq!(wasm_res.as_ref().unwrap().name, "国民的アイドル");

        // 2. Screen inspection parity
        let scene_items = vec![
            SceneItem {
                text: "残り10週".to_string(),
                box_xywh: Some([0.1, 0.04, 0.2, 0.04]),
                ..Default::default()
            },
            SceneItem {
                text: "ボーカルレッスン".to_string(),
                box_xywh: Some([0.2, 0.62, 0.2, 0.06]),
                ..Default::default()
            },
            SceneItem {
                text: "お出かけ".to_string(),
                box_xywh: Some([0.6, 0.62, 0.2, 0.06]),
                ..Default::default()
            },
        ];
        let native_env = ProduceSimEnv::load(&master_dir, &rules_dir).unwrap();
        let native_cat =
            ScreenCatalog::from_rules(&native_env.cards, &native_env.drinks, &native_env.items)
                .with_aliases(&native_aliases);
        let native_screen =
            inspect_produce_screen(&scene_items, &native_cat, InspectOptions::default());
        let wasm_screen_json = engine
            .inspect_screen_inner(&serde_json::to_string(&scene_items).unwrap())
            .unwrap();
        let wasm_screen: gk_produce_ui::ScreenInfo =
            serde_json::from_str(&wasm_screen_json).unwrap();
        assert_eq!(wasm_screen, native_screen);

        // 3. Weekly recommendation parity
        let week_req = serde_json::json!({
            "status": {
                "week": 4,
                "idol": "花海咲季",
                "difficulty": "legend",
                "stats": { "vo": 350.0, "da": 320.0, "vi": 280.0 },
                "stamina": 28,
                "max_stamina": 40,
                "p_points": 120,
                "drinks_count": 1,
                "next_is_oikomi": false,
                "next_is_exam": false
            },
            "options": [
                { "kind": "lesson", "stat": "vo", "sp": true, "raw_label": "SPボーカルレッスン" },
                { "kind": "outing", "raw_label": "お出かけ" },
                { "kind": "rest", "raw_label": "休む" }
            ]
        });
        let wasm_week_json = engine.recommend_week_inner(&week_req.to_string()).unwrap();
        let wasm_week: gk_produce::WeekRecommendation =
            serde_json::from_str(&wasm_week_json).unwrap();
        let parsed_req: RecommendWeekRequest = serde_json::from_value(week_req).unwrap();
        let native_week = recommend_week_action(
            &parsed_req.status,
            &parsed_req.options,
            Some(&native_env.master),
            parsed_req.params,
        )
        .unwrap();
        assert_eq!(wasm_week, native_week);

        // 4. Exam turn search parity (bit-exact with native DistillModel::load + evaluate)
        let exam_req = serde_json::json!({
            "stage": {
                "idol": "花海咲季",
                "plan": "sense",
                "deck": [
                    "アピールの基本", "ポーズの基本", "表現の基本", "仕切り直し+",
                    "国民的アイドル+", "存在感+", "魅惑の視線+", "シュプレヒコール+",
                    "深呼吸+", "ハイタッチ+"
                ],
                "drinks": ["烏龍茶", "プロテイン"],
                "stats": { "vo": 1200.0, "da": 1100.0, "vi": 900.0 },
                "turn_count": 8,
                "hp": 35,
                "max_hp": 40,
                "week": 9
            },
            "seed": 42,
            "max_rollouts": 32,
            "use_model": true,
            "use_endgame": false
        });
        let wasm_exam_json = engine
            .recommend_exam_turn_inner(&exam_req.to_string())
            .unwrap();
        let wasm_exam: ExamTurnResponse = serde_json::from_str(&wasm_exam_json).unwrap();

        let native_model =
            DistillModel::load(master_dir.parent().unwrap().join("models/q_v2.npz")).unwrap();
        let parsed_exam: ExamTurnRequest = serde_json::from_value(exam_req).unwrap();
        let norm =
            normalize_stage_spec(&parsed_exam.stage, Some(&native_env.master)).unwrap();
        let deck_cards = norm.resolve_deck(&norm.deck, &native_env.cards).unwrap();
        let (pool, deck_ids) = CardPool::build(&deck_cards, &native_env.cards);
        let pool = Arc::new(pool);
        let (mut state, _) =
            build_keyed_state(Arc::clone(&pool), &deck_ids, &norm.setup, 42, true);
        state.set_drink_slots(
            norm.drinks
                .iter()
                .map(|n| native_env.drinks.get(n).cloned().map(Arc::new))
                .collect(),
        );
        let native_res = evaluate(
            &state,
            &SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(32),
                objective: Objective::Mean,
                seed: 42,
                workers: 1,
                ..Default::default()
            },
            Some(&native_model),
        );
        let native_exam = summarize_search_result(&state, &native_res, false);
        assert_eq!(wasm_exam, native_exam);
    }

    #[test]
    fn reject_unknown_catalog_kind() {
        let Some((bundle_json, _, _, _)) = load_real_bundle_and_model() else {
            return;
        };
        let engine = GkEngine::from_bundle_json(&bundle_json, None).unwrap();
        assert!(engine.resolve_ocr_name_inner("invalid_kind", "foo").is_err());
    }

    #[test]
    fn validate_box_v1_and_search_guards() {
        let Some((bundle_json, _, master_dir, _)) = load_real_bundle_and_model() else {
            return;
        };
        let engine = GkEngine::from_bundle_json(&bundle_json, None).unwrap();

        // Fail-closed negative validation tests
        assert!(
            engine
                .validate_box_v1_inner(r#"{"v":2,"supports":[],"memories":[]}"#)
                .is_err()
        );
        assert!(
            engine
                .validate_box_v1_inner(
                    r#"{"schema":"box_v1","supports":[["s_card-3-0017",99,4]],"memories":[]}"#
                )
                .is_err()
        );
        assert!(
            engine
                .search_loadout_box_v1_inner(
                    r#"{"schema":"box_v1","supports":[],"memories":[]}"#,
                    r#"{"config":{"idol":"葛城リーリヤ【Agitato】"}}"#
                )
                .is_err()
        );
        assert!(
            engine
                .search_loadout_box_v1_inner(
                    r#"{"schema":"box_v1","supports":[["s_card-3-0017",50,2]],"memories":[]}"#,
                    r#"{"config":{"idol":"存在しないアイドル"}}"#
                )
                .is_err()
        );

        // Positive validation with unknown-ID warning (forward-compatible)
        let warn_json = engine
            .validate_box_v1_inner(
                r#"{"schema":"box_v1","supports":[["s_card-3-999999",50,2]],"memories":[]}"#,
            )
            .expect("unknown master ID is warning, not fatal");
        let warn_report: gk_produce::BoxV1ValidationReport =
            serde_json::from_str(&warn_json).unwrap();
        assert!(warn_report.valid);
        assert_eq!(warn_report.supports, 1);
        assert!(!warn_report.warnings.is_empty());

        // Real inventory round-trip validation
        let inv_dir = master_dir.parent().unwrap().join("inventory");
        if !inv_dir.join("supports.json").is_file() {
            return;
        }
        let inv = Inventory::load(&inv_dir).expect("load real inventory");
        let bx = BoxV1::from_inventory(&inv);
        let box_json = bx.to_json().expect("serialize box_v1");

        let val_json = engine
            .validate_box_v1_inner(&box_json)
            .expect("validate real box_v1");
        let val_report: gk_produce::BoxV1ValidationReport =
            serde_json::from_str(&val_json).unwrap();
        assert!(val_report.valid);
        assert_eq!(val_report.supports, bx.supports.len());
        assert_eq!(val_report.memories, bx.memories.len());
    }

    #[test]
    #[ignore = "runs full 18-week produce_sim; run with --profile dev-release -- --ignored"]
    fn search_loadout_box_v1_end_to_end() {
        let Some((bundle_json, _, master_dir, _)) = load_real_bundle_and_model() else {
            return;
        };
        let inv_dir = master_dir.parent().unwrap().join("inventory");
        if !inv_dir.join("supports.json").is_file() {
            return;
        }
        let engine = GkEngine::from_bundle_json(&bundle_json, None).unwrap();
        let inv = Inventory::load(&inv_dir).expect("load real inventory");
        let mut small_bx = BoxV1::from_inventory(&inv);
        if let Some(cats) = engine.env.catalogs.as_ref() {
            small_bx.supports.retain(|s| {
                cats.supports
                    .get(&s.id)
                    .is_some_and(|m| m.plan == "センス" || m.plan == "フリー")
            });
        }
        small_bx.supports.truncate(5);
        small_bx
            .memories
            .retain(|m| m.plan.as_deref() == Some("S") || m.plan.as_deref() == Some("センス"));
        small_bx.memories.truncate(4);
        let small_box_json = small_bx.to_json().expect("serialize small real box_v1");

        let search_req = serde_json::json!({
            "config": {
                "idol": "葛城リーリヤ【Agitato】",
                "deals": 1,
                "exam_rollouts": 4,
                "lesson_rollouts": 4
            },
            "options": {
                "first_rung_runs": 2,
                "rungs": 1,
                "swap_rounds": 0,
                "final_runs": 2,
                "seed0": 42,
                "workers": 0,
                "search_deals": 1,
                "confirm_runs": 0
            },
            "fast": true
        });
        let report_json = engine
            .search_loadout_box_v1_inner(&small_box_json, &search_req.to_string())
            .expect("search_loadout_box_v1");
        let report: serde_json::Value = serde_json::from_str(&report_json).unwrap();
        assert_eq!(report["supports"].as_array().map(|a| a.len()), Some(5));
        assert!(report["memories"].as_array().is_some());
    }

    #[test]
    fn engine_loads_exported_wasm_bundle_dir_when_set() {
        let Some(bundle_dir) = std::env::var_os("GK_WASM_BUNDLE_DIR").map(PathBuf::from) else {
            return;
        };
        let bundle_path = bundle_dir.join("bundle.json");
        assert!(
            bundle_path.is_file(),
            "expected exported bundle at {}",
            bundle_path.display()
        );
        let bundle_json = fs::read_to_string(&bundle_path).expect("read exported bundle.json");
        let model_path = bundle_dir.join("q_v2.npz");
        let model_bytes = if model_path.is_file() {
            Some(fs::read(&model_path).expect("read exported q_v2.npz"))
        } else {
            None
        };
        let engine = GkEngine::from_bundle_json(&bundle_json, model_bytes.as_deref())
            .expect("GkEngine::from_bundle_json on exported bundle");
        assert_eq!(engine.version(), env!("CARGO_PKG_VERSION"));
        let res_json = engine
            .resolve_ocr_name_inner("card", "国民的アイドル")
            .expect("resolve card from exported bundle");
        let res: Option<gk_produce::Resolution> = serde_json::from_str(&res_json).unwrap();
        assert_eq!(res.as_ref().map(|r| r.name.as_str()), Some("国民的アイドル"));
        let val_json = engine
            .validate_box_v1_inner(
                r#"{"schema":"box_v1","supports":[["s_card-3-0017",60,4]],"memories":[]}"#,
            )
            .expect("validate box_v1 against exported bundle");
        let val: gk_produce::BoxV1ValidationReport = serde_json::from_str(&val_json).unwrap();
        assert!(val.valid);
        assert!(val.warnings.is_empty(), "warnings: {:?}", val.warnings);
    }
}
