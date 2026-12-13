//! Offline counterfactuals on one fully specified simulated trajectory.
use super::*;
use gk_exam::Action;
use std::sync::OnceLock;

#[derive(Debug, PartialEq)]
struct Decision {
    actions: Vec<(Action, String)>,
    ordinary: Action,
}

pub(super) struct Probe {
    pub week: u32,
    pub index: usize,
    requested: Option<Action>,
    observed: OnceLock<Decision>,
}

impl Probe {
    pub(super) fn choose(&self, s: &gk_exam::State, legal: &[Action], ordinary: Action) -> Action {
        let actions = legal
            .iter()
            .map(|&a| {
                let label = match a {
                    Action::Play(i) => s.card(i).name.clone(),
                    Action::Drink(i) => s.drinks[i].as_ref().unwrap().name.clone(),
                    Action::Rest => "Rest".into(),
                };
                (a, label)
            })
            .collect();
        self.observed
            .set(Decision { actions, ordinary })
            .expect("one battle per week");
        self.requested
            .filter(|a| legal.contains(a))
            .unwrap_or(ordinary)
    }
}

#[derive(Serialize)]
pub struct Outcome {
    pub action: i32,
    pub label: String,
    pub ordinary: bool,
    pub result: ProduceRunResult,
}

/// Replay each legal root action at a zero-based decision among multi-action
/// steps. The baseline trajectory doubles as the normal search winner's row.
/// All rows use the same hidden world. This is a diagnostic, not an estimate
/// across possible unseen draws.
pub fn compare(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
    week: u32,
    index: usize,
) -> Result<Vec<Outcome>, ProduceError> {
    let run = |requested| {
        let probe = Arc::new(Probe {
            week,
            index,
            requested,
            observed: OnceLock::new(),
        });
        let mut sim = initial_state(env, config, model, seed)?;
        sim.battle_probe = Some(probe.clone());
        let result = finish_campaign(sim, config)?;
        let decision = Arc::into_inner(probe)
            .and_then(|p| p.observed.into_inner())
            .ok_or_else(|| ProduceError::InvalidConfig("battle decision not reached".into()))?;
        Ok::<_, ProduceError>((decision, result))
    };
    let (decision, baseline) = run(None)?;
    let mut baseline = Some(baseline);
    let mut outcomes = Vec::new();
    for &(action, ref label) in &decision.actions {
        let ordinary = action == decision.ordinary;
        let result = if ordinary {
            baseline.take().unwrap()
        } else {
            let (observed, result) = run(Some(action))?;
            if observed != decision {
                return Err(ProduceError::InvalidConfig("battle replay diverged".into()));
            }
            result
        };
        outcomes.push(Outcome {
            action: action.to_i32(),
            label: label.clone(),
            ordinary,
            result,
        });
    }
    Ok(outcomes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn battle_branches_reach_campaign_result() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let cfg = ProduceSimConfig {
            record_trace: true,
            support: Some(SupportLoadout::agitato_live_preset()),
            ..Default::default()
        };
        let week = env.master.midterm_week();
        let rows = compare(&env, &cfg, None, 42, week, 0).unwrap();
        assert!(rows.len() >= 2);
        let ordinary = rows.iter().find(|r| r.ordinary).unwrap();
        let reference = simulate_produce_run(&env, &cfg, None, 42).unwrap();
        assert_eq!(
            serde_json::to_value(&ordinary.result).unwrap(),
            serde_json::to_value(reference).unwrap()
        );
        for row in rows {
            assert_eq!(
                row.result.trace.last().unwrap().week,
                row.result.failed_week.unwrap_or(env.master.total_weeks())
            );
        }
    }
}
