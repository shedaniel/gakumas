//! One offline Dance early neighborhood trial. The Python driver freezes the design.
use gk_exam::DistillModel;
use gk_produce::{
    formation::{inferred_memories, second, with_account},
    loadout::{resolve_support, InvSupport, Inventory},
    loadout_search::candidates,
    sim::{
        early_shop::{run, Policy},
        ChallengeLoadout, ProduceSimEnv,
    },
};
use serde::Deserialize;
use std::{env, path::PathBuf};

#[derive(Deserialize)]
struct Dance {
    supports: [InvSupport; 5],
    rental_support: InvSupport,
    memories: [Memory; 4],
    challenge: [String; 3],
}

#[derive(Deserialize)]
struct Memory {
    idx: u32,
}

#[derive(Deserialize)]
struct Picker {
    items: Vec<String>,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args().skip(1);
    let (support, memory, item): (String, u32, String) =
        serde_json::from_str(&args.next().ok_or("expected JSON triple")?)?;
    let request = args.next().ok_or("expected config or seed")?;
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let data = PathBuf::from(env::var_os("GK_DATA").ok_or("set GK_DATA")?);
    let game = ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules"))?;
    let mut cfg = second(&game)?;
    cfg.record_trace = true;
    cfg.deals = 2;
    cfg.lesson_rollouts = Some(8);
    cfg.exam_rollouts = Some(128);
    let cats = game.catalogs.as_ref().ok_or("missing catalogs")?;
    let idol = game.master.idol_plan(&cfg.idol).ok_or("unknown idol")?;
    let inv = Inventory::load(data.join("inventory"))?;
    let mut pool = candidates(&game, cats, &inv, &idol.plan);
    let dance: Dance =
        serde_json::from_str(include_str!("../../../tools/exam/agitato_dance_early.json"))?;
    let rental = resolve_support(cats, &dance.rental_support).ok_or("unknown rental")?;
    if rental.id != "s_card-3-0122" || rental.level != 60 || rental.limit_break != Some(4) {
        return Err("wrong rental".into());
    }
    pool.supports.retain(|s| s.id != rental.id);
    if (pool.supports.len(), pool.memories.len()) != (63, 58) {
        return Err("unexpected eligible inventory".into());
    }
    for inferred in inferred_memories()? {
        let slot = pool
            .memories
            .iter_mut()
            .find(|v| v.idx == inferred.idx)
            .ok_or("missing inferred memory")?;
        if slot.card != inferred.card || slot.plan != inferred.plan {
            return Err("inferred memory disagrees with inventory".into());
        }
        slot.abilities = inferred.abilities;
    }
    let mut ids = dance.supports.map(|s| s.id.unwrap());
    let mut indices = dance.memories.map(|m| m.idx);
    let mut challenge = dance.challenge;
    let picker: Picker =
        serde_json::from_slice(&std::fs::read(data.join("inventory/challenge_items.json"))?)?;
    if !picker.items.contains(&item) || challenge[..] != cfg.challenge.as_ref().unwrap().items {
        return Err("unverified Challenge substitution".into());
    }
    ids[2] = support;
    indices[3] = memory;
    challenge[0] = item;
    cfg.challenge = Some(ChallengeLoadout::from_items(challenge.into(), idol));
    cfg.support = Some(with_account(pool.comparison_loadout(
        cats,
        &idol.plan,
        &ids,
        &indices,
        Some(&rental),
    )?));
    if request == "config" {
        println!("{}", serde_json::to_string(&cfg)?);
    } else {
        let model = DistillModel::load(data.join("models/q_v2.npz"))?;
        let report = run(
            &game,
            &cfg,
            Some(&model),
            request.parse()?,
            Policy::Current,
            false,
        )?;
        println!("{}", serde_json::to_string(&report)?);
    }
    Ok(())
}
