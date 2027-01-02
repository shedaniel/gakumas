//! Process-level bounded LRU caches for [`ProduceSimEnv`], [`RestoredSetup`], and terminal
//! [`SharedCaches`], automatically invalidated on watched-file `mtime`/size changes.

use std::collections::VecDeque;
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::SystemTime;

use gk_exam::DistillModel;

use crate::ProduceError;
use crate::formation::{RestoredSetup, resolve_setup};
use crate::loadout::Inventory;
use crate::sim::terminal::{self, Report, Request, SharedCaches};
use crate::sim::{ProduceSimConfig, ProduceSimEnv};

pub const ENV_CACHE_CAP: usize = 4;
pub const RESTORED_SETUP_CACHE_CAP: usize = 8;
pub const TERMINAL_SHARED_CACHE_CAP: usize = 8;

/// Lightweight metadata stamp (`exists`, byte length, modification time) for one watched file.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct FileStamp {
    pub exists: bool,
    pub len: u64,
    pub modified: Option<SystemTime>,
}

impl FileStamp {
    pub fn of(path: &Path) -> Self {
        match std::fs::metadata(path) {
            Ok(meta) if meta.is_file() => Self {
                exists: true,
                len: meta.len(),
                modified: meta.modified().ok(),
            },
            _ => Self {
                exists: false,
                len: 0,
                modified: None,
            },
        }
    }
}

/// Stat-only fingerprint of an ordered list of watched files (`< 0.2 ms` per call).
pub fn fingerprint_paths(paths: &[PathBuf]) -> Vec<FileStamp> {
    paths.iter().map(|p| FileStamp::of(p)).collect()
}

// ───────────────────────────── shared bounded LRU helpers ─────────────────────────────

fn lru_get<K: PartialEq, V: Clone>(lru: &mut VecDeque<(K, V)>, key: &K) -> Option<V> {
    let pos = lru.iter().position(|(k, _)| k == key)?;
    let entry = lru.remove(pos)?;
    let val = entry.1.clone();
    lru.push_back(entry);
    Some(val)
}

fn lru_insert<K: PartialEq, V: Clone>(
    lru: &mut VecDeque<(K, V)>,
    key: K,
    val: V,
    cap: usize,
) -> V {
    if let Some(existing) = lru_get(lru, &key) {
        return existing;
    }
    if cap > 0 {
        while lru.len() >= cap {
            lru.pop_front();
        }
        lru.push_back((key, val.clone()));
    }
    val
}

fn lru_get_or_try_load<K, V, E, F>(
    mutex: &Mutex<VecDeque<(K, V)>>,
    key: K,
    cap: usize,
    load: F,
) -> Result<V, E>
where
    K: PartialEq,
    V: Clone,
    F: FnOnce() -> Result<V, E>,
{
    {
        let mut lru = mutex.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(hit) = lru_get(&mut lru, &key) {
            return Ok(hit);
        }
    }
    // Load outside the lock so concurrent cache hits/misses on other keys never block.
    let loaded = load()?;
    let mut lru = mutex.lock().unwrap_or_else(|e| e.into_inner());
    Ok(lru_insert(&mut lru, key, loaded, cap))
}

// ───────────────────────────── ProduceSimEnv cache ─────────────────────────────

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct EnvCacheKey {
    pub master_dir: PathBuf,
    pub rules_dir: PathBuf,
    pub fingerprint: Vec<FileStamp>,
}

/// Build an [`EnvCacheKey`] by stat-ing every file consulted by [`ProduceSimEnv::load`].
pub fn env_cache_key(master_dir: impl AsRef<Path>, rules_dir: impl AsRef<Path>) -> EnvCacheKey {
    let mdir = master_dir.as_ref();
    let rdir = rules_dir.as_ref();
    let watched = ProduceSimEnv::watched_files(mdir, rdir);
    EnvCacheKey {
        master_dir: mdir.to_path_buf(),
        rules_dir: rdir.to_path_buf(),
        fingerprint: fingerprint_paths(&watched),
    }
}

/// Load a [`ProduceSimEnv`] through a caller-supplied bounded LRU cache.
pub fn load_cached_produce_env_in(
    cache: &Mutex<VecDeque<(EnvCacheKey, Arc<ProduceSimEnv>)>>,
    master_dir: impl AsRef<Path>,
    rules_dir: impl AsRef<Path>,
    cap: usize,
) -> Result<(EnvCacheKey, Arc<ProduceSimEnv>), ProduceError> {
    let mdir = master_dir.as_ref();
    let rdir = rules_dir.as_ref();
    let key = env_cache_key(mdir, rdir);
    let env = lru_get_or_try_load(cache, key.clone(), cap, || {
        ProduceSimEnv::load(mdir, rdir).map(Arc::new)
    })?;
    Ok((key, env))
}

/// Load a [`ProduceSimEnv`] through the process-global bounded LRU (`cap = ENV_CACHE_CAP`).
/// Any `mtime`, size, or presence change on a watched master/rules JSON file automatically misses.
pub fn load_cached_produce_env(
    master_dir: impl AsRef<Path>,
    rules_dir: impl AsRef<Path>,
) -> Result<(EnvCacheKey, Arc<ProduceSimEnv>), ProduceError> {
    static CACHE: OnceLock<Mutex<VecDeque<(EnvCacheKey, Arc<ProduceSimEnv>)>>> = OnceLock::new();
    let cache = CACHE.get_or_init(|| Mutex::new(VecDeque::with_capacity(ENV_CACHE_CAP)));
    load_cached_produce_env_in(cache, master_dir, rules_dir, ENV_CACHE_CAP)
}

// ───────────────────────────── RestoredSetup cache ─────────────────────────────

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RestoredSetupCacheKey {
    pub env_key: EnvCacheKey,
    pub inventory_dir: PathBuf,
    pub inventory_fingerprint: Vec<FileStamp>,
    pub idol: String,
    pub setup_json: String,
}

fn restored_setup_cache_key(
    env_key: &EnvCacheKey,
    inventory_dir: &Path,
    idol: &str,
    setup_json: &str,
) -> RestoredSetupCacheKey {
    let watched = Inventory::watched_files(inventory_dir);
    RestoredSetupCacheKey {
        env_key: env_key.clone(),
        inventory_dir: inventory_dir.to_path_buf(),
        inventory_fingerprint: fingerprint_paths(&watched),
        idol: idol.to_string(),
        setup_json: setup_json.to_string(),
    }
}

/// Resolve and apply a recorded formation setup through a caller-supplied bounded LRU cache.
pub fn restore_setup_cached_in(
    cache: &Mutex<VecDeque<(RestoredSetupCacheKey, Arc<RestoredSetup>)>>,
    env_key: &EnvCacheKey,
    env: &ProduceSimEnv,
    inventory_dir: &Path,
    config: &mut ProduceSimConfig,
    setup_json: &str,
    cap: usize,
) -> Result<Arc<RestoredSetup>, ProduceError> {
    let key = restored_setup_cache_key(env_key, inventory_dir, &config.idol, setup_json);
    let idol = config.idol.clone();
    let restored = lru_get_or_try_load(cache, key, cap, || {
        resolve_setup(env, inventory_dir, &idol, setup_json).map(Arc::new)
    })?;
    restored.apply(config);
    Ok(restored)
}

/// Resolve and apply a recorded formation setup through the process-global bounded LRU
/// (`cap = RESTORED_SETUP_CACHE_CAP`), invalidated on master/rules/inventory changes or setup edits.
pub fn restore_setup_cached(
    env_key: &EnvCacheKey,
    env: &ProduceSimEnv,
    inventory_dir: &Path,
    config: &mut ProduceSimConfig,
    setup_json: &str,
) -> Result<Arc<RestoredSetup>, ProduceError> {
    static CACHE: OnceLock<Mutex<VecDeque<(RestoredSetupCacheKey, Arc<RestoredSetup>)>>> =
        OnceLock::new();
    let cache =
        CACHE.get_or_init(|| Mutex::new(VecDeque::with_capacity(RESTORED_SETUP_CACHE_CAP)));
    restore_setup_cached_in(
        cache,
        env_key,
        env,
        inventory_dir,
        config,
        setup_json,
        RESTORED_SETUP_CACHE_CAP,
    )
}

// ───────────────────────────── Terminal SharedCaches LRU ─────────────────────────────

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TerminalSharedCacheKey {
    pub master_dir: String,
    pub rules_dir: String,
    pub idol: String,
    pub model_id: u64,
    pub config_hash: u64,
}

/// Build the cache key for terminal [`SharedCaches`].
///
/// Normalizes outer `config.deals` to `0` before hashing because every [`SharedCaches`] table
/// (`prepared`, `pools`, `rows`) is parameterized independently of outer `config.deals` (`RowKey`
/// includes inner `deals`), allowing W17 (`deals=32`) to reuse caches warmed during W1–W16 (`deals=16`).
/// Also hashes watched master/rules file stamps so on-disk edits invalidate stale entries.
pub fn terminal_shared_cache_key_with_fingerprint(
    master_dir: &str,
    rules_dir: &str,
    env_fingerprint: &[FileStamp],
    config: &ProduceSimConfig,
    model_id: u64,
) -> Result<TerminalSharedCacheKey, String> {
    let mut normalized = config.clone();
    normalized.deals = 0;
    let config_bytes = serde_json::to_vec(&normalized).map_err(|e| e.to_string())?;
    let mut hasher = DefaultHasher::new();
    config_bytes.hash(&mut hasher);
    env_fingerprint.hash(&mut hasher);
    std::env::var("GK_DISTILL_PLANS").ok().hash(&mut hasher);
    Ok(TerminalSharedCacheKey {
        master_dir: master_dir.to_string(),
        rules_dir: rules_dir.to_string(),
        idol: config.idol.clone(),
        model_id,
        config_hash: hasher.finish(),
    })
}

pub fn terminal_shared_cache_key(
    master_dir: &str,
    rules_dir: &str,
    config: &ProduceSimConfig,
    model_id: u64,
) -> Result<TerminalSharedCacheKey, String> {
    let fp = env_cache_key(master_dir, rules_dir).fingerprint;
    terminal_shared_cache_key_with_fingerprint(master_dir, rules_dir, &fp, config, model_id)
}

pub fn get_or_insert_terminal_shared_cache_in(
    lru: &mut VecDeque<(TerminalSharedCacheKey, Arc<SharedCaches>)>,
    key: TerminalSharedCacheKey,
    cap: usize,
) -> Arc<SharedCaches> {
    if let Some(hit) = lru_get(lru, &key) {
        return hit;
    }
    lru_insert(lru, key, Arc::new(SharedCaches::default()), cap)
}

pub fn get_or_insert_terminal_shared_cache(key: TerminalSharedCacheKey) -> Arc<SharedCaches> {
    static CACHE: OnceLock<Mutex<VecDeque<(TerminalSharedCacheKey, Arc<SharedCaches>)>>> =
        OnceLock::new();
    let mutex =
        CACHE.get_or_init(|| Mutex::new(VecDeque::with_capacity(TERMINAL_SHARED_CACHE_CAP)));
    let mut lru = mutex.lock().unwrap_or_else(|e| e.into_inner());
    get_or_insert_terminal_shared_cache_in(&mut lru, key, TERMINAL_SHARED_CACHE_CAP)
}

/// Evaluate a terminal [`Request`] reusing process-global cached [`ProduceSimEnv`],
/// [`RestoredSetup`], and [`SharedCaches`].
pub fn evaluate_terminal_cached(
    master_dir: &str,
    rules_dir: &str,
    mut request: Request,
    setup_json: &str,
    model: Option<&DistillModel>,
    model_id: u64,
) -> Result<Report, ProduceError> {
    let (env_key, env) = load_cached_produce_env(master_dir, rules_dir)?;
    let root = Path::new(master_dir)
        .parent()
        .ok_or_else(|| ProduceError::InvalidConfig("missing data directory".into()))?;
    restore_setup_cached(
        &env_key,
        &env,
        &root.join("inventory"),
        &mut request.config,
        setup_json,
    )?;
    let cache_key = terminal_shared_cache_key_with_fingerprint(
        master_dir,
        rules_dir,
        &env_key.fingerprint,
        &request.config,
        model_id,
    )
    .map_err(ProduceError::InvalidConfig)?;
    let shared = get_or_insert_terminal_shared_cache(cache_key);
    terminal::evaluate_with_model_and_shared(&env, request, model, Some(shared))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{Duration, Instant};

    fn test_dirs() -> Option<(PathBuf, PathBuf)> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        let master = data.join("master");
        let rules = root.join("server/gk/exam/rules");
        if !master.join("produce_hajime_legend.json").is_file() || !rules.join("cards.json").is_file()
        {
            return None;
        }
        Some((master, rules))
    }

    fn copy_watched_subset(src_master: &Path, src_rules: &Path, dst: &Path) -> (PathBuf, PathBuf) {
        let mdir = dst.join("master");
        let rdir = dst.join("rules");
        fs::create_dir_all(&mdir).unwrap();
        fs::create_dir_all(&rdir).unwrap();
        for f in ProduceSimEnv::WATCHED_MASTER_FILES {
            let src = src_master.join(f);
            if src.is_file() {
                fs::copy(&src, mdir.join(f)).unwrap();
            }
        }
        for f in ProduceSimEnv::WATCHED_RULES_FILES {
            let src = src_rules.join(f);
            if src.is_file() {
                fs::copy(&src, rdir.join(f)).unwrap();
            }
        }
        (mdir, rdir)
    }

    #[test]
    fn shared_cache_key_matches_across_deals_and_diverges_on_other_dimensions() {
        let cfg = ProduceSimConfig::default();
        let k0 = terminal_shared_cache_key("/m", "/r", &cfg, 0).unwrap();
        assert_eq!(k0, terminal_shared_cache_key("/m", "/r", &cfg, 0).unwrap());

        // Varying outer `deals` (e.g. W1-W16 deals=16 vs W17 deals=32) reuses SharedCaches.
        let mut cfg_16 = cfg.clone();
        cfg_16.deals = 16;
        let mut cfg_32 = cfg.clone();
        cfg_32.deals = 32;
        assert_eq!(
            terminal_shared_cache_key("/m", "/r", &cfg_16, 0).unwrap(),
            terminal_shared_cache_key("/m", "/r", &cfg_32, 0).unwrap()
        );
        assert_eq!(k0, terminal_shared_cache_key("/m", "/r", &cfg_32, 0).unwrap());

        let mut cfg_idol = cfg.clone();
        cfg_idol.idol = "葛城リーリヤ【白線】".into();
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_idol, 0).unwrap());

        let mut cfg_level = cfg.clone();
        cfg_level.producer_level += 1;
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_level, 0).unwrap());

        let mut cfg_weights = cfg.clone();
        cfg_weights.plan_weights = Some(gk_exam::PlanWeights::sense());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_weights, 0).unwrap());

        let mut cfg_policy = cfg.clone();
        cfg_policy.battle_policy = Some(gk_exam::BattlePolicyMode::Heuristic);
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_policy, 0).unwrap());

        assert_ne!(k0, terminal_shared_cache_key("/m2", "/r", &cfg, 0).unwrap());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r2", &cfg, 0).unwrap());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg, 1).unwrap());
    }

    #[test]
    fn shared_cache_lru_reuses_promotes_and_evicts_oldest() {
        let mut lru = VecDeque::new();
        let mk = |n: u64| TerminalSharedCacheKey {
            master_dir: "/m".into(),
            rules_dir: "/r".into(),
            idol: format!("idol-{n}"),
            model_id: 0,
            config_hash: n,
        };
        let a = get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2);
        let b = get_or_insert_terminal_shared_cache_in(&mut lru, mk(2), 2);
        assert!(!Arc::ptr_eq(&a, &b));
        // Hit on mk(1) returns exact same Arc and promotes it ahead of mk(2).
        let a2 = get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2);
        assert!(Arc::ptr_eq(&a, &a2));
        // Inserting mk(3) evicts mk(2), keeping mk(1).
        let _c = get_or_insert_terminal_shared_cache_in(&mut lru, mk(3), 2);
        assert_eq!(lru.len(), 2);
        assert!(Arc::ptr_eq(
            &a,
            &get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2)
        ));
        let b2 = get_or_insert_terminal_shared_cache_in(&mut lru, mk(2), 2);
        assert!(!Arc::ptr_eq(&b, &b2));
    }

    #[test]
    fn env_cache_hits_arc_ptr_eq_and_invalidates_on_size_and_mtime_change() {
        let Some((src_master, src_rules)) = test_dirs() else {
            return;
        };
        let uniq = format!(
            "gk-env-cache-test-{}-{}",
            std::process::id(),
            SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        );
        let tmp = std::env::temp_dir().join(uniq);
        let (mdir, rdir) = copy_watched_subset(&src_master, &src_rules, &tmp);

        let cache = Mutex::new(VecDeque::new());

        let (k1, env1) = load_cached_produce_env_in(&cache, &mdir, &rdir, 4).unwrap();
        let (k2, env2) = load_cached_produce_env_in(&cache, &mdir, &rdir, 4).unwrap();
        assert_eq!(k1, k2);
        assert!(Arc::ptr_eq(&env1, &env2), "warm lookup must return same Arc");

        // Size change (append harmless whitespace to JSON) invalidates cache.
        let overrides_path = rdir.join("overrides.json");
        let orig = if overrides_path.is_file() {
            fs::read_to_string(&overrides_path).unwrap()
        } else {
            "{}".to_string()
        };
        let padded = format!("{orig}\n ");
        fs::write(&overrides_path, &padded).unwrap();
        let (k3, env3) = load_cached_produce_env_in(&cache, &mdir, &rdir, 4).unwrap();
        assert_ne!(k2, k3);
        assert!(
            !Arc::ptr_eq(&env2, &env3),
            "size change must invalidate cached ProduceSimEnv"
        );

        // Same-size mtime change invalidates cache.
        let f = fs::OpenOptions::new().write(true).open(&overrides_path).unwrap();
        let new_mtime = SystemTime::now() + Duration::from_secs(60);
        f.set_modified(new_mtime).unwrap();
        drop(f);
        let (k4, env4) = load_cached_produce_env_in(&cache, &mdir, &rdir, 4).unwrap();
        assert_ne!(k3, k4);
        assert!(
            !Arc::ptr_eq(&env3, &env4),
            "same-size mtime change must invalidate cached ProduceSimEnv"
        );

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn restored_setup_cache_hits_and_invalidates_on_inventory_or_setup_change() {
        let Some((src_master, src_rules)) = test_dirs() else {
            return;
        };
        let src_inv = src_master.parent().unwrap().join("inventory");
        if !src_inv.join("memories.json").is_file() || !src_inv.join("supports.json").is_file() {
            return;
        }
        let uniq = format!(
            "gk-setup-cache-test-{}-{}",
            std::process::id(),
            SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        );
        let tmp = std::env::temp_dir().join(uniq);
        let (mdir, rdir) = copy_watched_subset(&src_master, &src_rules, &tmp);
        let idir = tmp.join("inventory");
        fs::create_dir_all(&idir).unwrap();
        for f in Inventory::WATCHED_FILES {
            let src = src_inv.join(f);
            if src.is_file() {
                fs::copy(&src, idir.join(f)).unwrap();
            }
        }

        let (env_key, env) = load_cached_produce_env(&mdir, &rdir).unwrap();
        let inv = Inventory::load(&idir).unwrap();
        let Some(cats) = env.catalogs.as_ref() else {
            let _ = fs::remove_dir_all(&tmp);
            return;
        };
        let idol = "葛城リーリヤ【Agitato】";
        let Some(info) = env.master.idol_plan(idol) else {
            let _ = fs::remove_dir_all(&tmp);
            return;
        };
        let pool = crate::loadout_search::candidates(&env, cats, &inv, &info.plan);
        let supports: Vec<_> = pool
            .supports
            .iter()
            .take(5)
            .map(|s| serde_json::json!({"id": s.id, "name": s.name, "level": s.level}))
            .collect();
        let memories: Vec<_> = pool
            .memories
            .iter()
            .filter_map(|m| Some(serde_json::json!({"idx": m.idx, "card": m.card.as_ref()?})))
            .take(4)
            .collect();
        if supports.len() < 5 || memories.len() < 4 {
            let _ = fs::remove_dir_all(&tmp);
            return;
        }
        let setup_a = serde_json::json!({
            "idol": idol,
            "supports": supports,
            "memories": memories,
            "producer_level": 60,
        })
        .to_string();
        let setup_b = serde_json::json!({
            "idol": idol,
            "supports": supports,
            "memories": memories,
            "producer_level": 61,
        })
        .to_string();

        let setup_cache = Mutex::new(VecDeque::new());
        let mut cfg = ProduceSimConfig {
            idol: idol.into(),
            ..Default::default()
        };
        let r1 =
            restore_setup_cached_in(&setup_cache, &env_key, &env, &idir, &mut cfg, &setup_a, 4)
                .unwrap();
        let r2 =
            restore_setup_cached_in(&setup_cache, &env_key, &env, &idir, &mut cfg, &setup_a, 4)
                .unwrap();
        assert!(Arc::ptr_eq(&r1, &r2), "identical setup must hit cache");
        assert_eq!(cfg.producer_level, 60);

        // Changing setup_json misses and updates config.
        let r3 =
            restore_setup_cached_in(&setup_cache, &env_key, &env, &idir, &mut cfg, &setup_b, 4)
                .unwrap();
        assert!(!Arc::ptr_eq(&r2, &r3));
        assert_eq!(cfg.producer_level, 61);

        // Touching inventory/memories.json (size + mtime) invalidates setup_a cache entry.
        let mem_path = idir.join("memories.json");
        let orig = fs::read_to_string(&mem_path).unwrap();
        fs::write(&mem_path, format!("{orig}\n ")).unwrap();
        let r4 =
            restore_setup_cached_in(&setup_cache, &env_key, &env, &idir, &mut cfg, &setup_a, 4)
                .unwrap();
        assert!(
            !Arc::ptr_eq(&r1, &r4),
            "inventory file edit must invalidate RestoredSetup cache"
        );
        assert_eq!(cfg.producer_level, 60);

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn produce_terminal_cold_vs_warm_is_bit_exact_and_fast() {
        let Some((master_dir, rules_dir)) = test_dirs() else {
            return;
        };
        let data_dir = master_dir.parent().unwrap();
        let inv_dir = data_dir.join("inventory");
        if !inv_dir.join("memories.json").is_file() || !inv_dir.join("supports.json").is_file() {
            return;
        }
        // Build a valid minimal setup from the actual inventory + masterdata so the test is
        // immune to inventory shifts.
        let t_cold_load = Instant::now();
        let cold_env = ProduceSimEnv::load(&master_dir, &rules_dir).unwrap();
        let cold_load_ms = t_cold_load.elapsed().as_secs_f64() * 1000.0;

        let inv = Inventory::load(&inv_dir).unwrap();
        let Some(cats) = cold_env.catalogs.as_ref() else {
            return;
        };
        let idol = "葛城リーリヤ【Agitato】";
        let Some(info) = cold_env.master.idol_plan(idol) else {
            return;
        };
        let pool = crate::loadout_search::candidates(&cold_env, cats, &inv, &info.plan);
        let supports: Vec<_> = pool
            .supports
            .iter()
            .take(5)
            .map(|s| {
                serde_json::json!({
                    "id": s.id,
                    "name": s.name,
                    "level": s.level,
                })
            })
            .collect();
        let memories: Vec<_> = pool
            .memories
            .iter()
            .filter_map(|m| {
                let card = m.card.as_ref()?;
                Some(serde_json::json!({
                    "idx": m.idx,
                    "card": card,
                }))
            })
            .take(4)
            .collect();
        if supports.len() < 5 || memories.len() < 4 {
            return;
        }
        let setup_json = serde_json::json!({
            "idol": idol,
            "supports": supports,
            "memories": memories,
            "producer_level": 60,
        })
        .to_string();

        let req_json = serde_json::json!({
            "config": {
                "idol": idol,
                "deals": 2,
                "exam_rollouts": 4,
                "lesson_rollouts": 4,
                "rank_by_evaluation": true
            },
            "week": 17,
            "midterm_rank": 1,
            "midterm_score": 50000,
            "stats": [900, 1200, 1100],
            "stamina": 28,
            "max_stamina": 36,
            "p_points": 220,
            "deck": [
                "アピールの基本",
                "アピールの基本",
                "ポーズの基本",
                "ポーズの基本",
                "表現の基本",
                "表現の基本",
                "目線の基本",
                "ハイタッチ",
                "存在感",
                "スタンドプレー"
            ],
            "drinks": ["初星ホエイプロテイン"],
            "items": [],
            "seeds": [5000, 5001],
            "effort": "turbofast",
            "choices": [
                {"kind": "save"},
                {"kind": "activity", "name": "consult"}
            ]
        })
        .to_string();

        // Cold reference directly via uncached ProduceSimEnv::load + restore_setup.
        let t_cold_setup = Instant::now();
        let mut cold_req: Request = serde_json::from_str(&req_json).unwrap();
        crate::formation::restore_setup(&cold_env, &inv_dir, &mut cold_req.config, &setup_json)
            .unwrap();
        let cold_setup_ms = t_cold_setup.elapsed().as_secs_f64() * 1000.0;
        let cold_report =
            terminal::evaluate_with_model_and_shared(&cold_env, cold_req, None, None).unwrap();

        // First cached call warms env + restored setup + SharedCaches; second call is fully warm.
        let m_str = master_dir.to_str().unwrap();
        let r_str = rules_dir.to_str().unwrap();
        let warm1 = evaluate_terminal_cached(
            m_str,
            r_str,
            serde_json::from_str(&req_json).unwrap(),
            &setup_json,
            None,
            0,
        )
        .unwrap();
        let warm2 = evaluate_terminal_cached(
            m_str,
            r_str,
            serde_json::from_str(&req_json).unwrap(),
            &setup_json,
            None,
            0,
        )
        .unwrap();

        let strip_timing = |r: &Report| {
            let mut v = serde_json::to_value(r).unwrap();
            if let Some(obj) = v.as_object_mut() {
                obj.remove("stage1_seconds");
                obj.remove("stage2_seconds");
            }
            v
        };
        assert_eq!(
            strip_timing(&cold_report),
            strip_timing(&warm1),
            "first cached terminal report must be bit-exact with uncached reference"
        );
        assert_eq!(
            strip_timing(&cold_report),
            strip_timing(&warm2),
            "warm cached terminal report must be bit-exact with uncached reference"
        );

        // Warm env + setup load overhead must be well under 5 ms.
        let t_warm_load = Instant::now();
        let (env_key, env_hit) = load_cached_produce_env(&master_dir, &rules_dir).unwrap();
        let mut cfg = ProduceSimConfig {
            idol: idol.into(),
            ..Default::default()
        };
        let setup_hit1 =
            restore_setup_cached(&env_key, &env_hit, &inv_dir, &mut cfg, &setup_json).unwrap();
        let warm_load_ms = t_warm_load.elapsed().as_secs_f64() * 1000.0;
        let setup_hit2 =
            restore_setup_cached(&env_key, &env_hit, &inv_dir, &mut cfg, &setup_json).unwrap();
        assert!(Arc::ptr_eq(&setup_hit1, &setup_hit2));
        eprintln!(
            "[cache bench] cold env+setup={:.2}ms (env={:.2}ms + setup={:.2}ms) vs warm={:.3}ms",
            cold_load_ms + cold_setup_ms,
            cold_load_ms,
            cold_setup_ms,
            warm_load_ms,
        );
        assert!(
            warm_load_ms < 5.0,
            "warm env+setup cache lookup took {warm_load_ms:.3} ms (cold load {:.1} ms)",
            cold_load_ms + cold_setup_ms
        );
    }
}
