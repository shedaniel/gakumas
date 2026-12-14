//! Compare two-tap event previews. Keep evidence for one uninterrupted
//! controller sequence only. A pending tap is never proof of its effect.
use crate::SceneItem;
use crate::master::ProduceMaster;
use crate::pick::{EventChoiceInput, EventChoiceScore, EventEvalState, rank_event_choices};
use crate::screen::{clean_text, parse_event_choices};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Review {
    week: u32,
    plan: Option<String>,
    labels: Vec<String>,
    enabled: Vec<bool>,
    previews: Vec<Option<String>>,
    expected: usize,
}

#[derive(Debug, Serialize)]
pub struct Decision {
    action: &'static str,
    reason: &'static str,
    choice_index: Option<usize>,
    score: Option<f64>,
    ranked: Vec<EventChoiceScore>,
    review: Option<Review>,
}

fn fold_small_kana(c: char) -> char {
    match c {
        'ァ' => 'ア',
        'ィ' => 'イ',
        'ゥ' => 'ウ',
        'ェ' => 'エ',
        'ォ' => 'オ',
        'ッ' => 'ツ',
        'ャ' => 'ヤ',
        'ュ' => 'ユ',
        'ョ' => 'ヨ',
        'ヮ' => 'ワ',
        'ヵ' => 'カ',
        'ヶ' => 'ケ',
        'ぁ' => 'あ',
        'ぃ' => 'い',
        'ぅ' => 'う',
        'ぇ' => 'え',
        'ぉ' => 'お',
        'っ' => 'つ',
        'ゃ' => 'や',
        'ゅ' => 'ゆ',
        'ょ' => 'よ',
        'ゎ' => 'わ',
        _ => c,
    }
}

// The colored subject pictogram is frequently read as 日 / 县 / 」.
// Allow only observed leading icon noise. Never assign an effect by row.
fn label(text: &str) -> String {
    let s = clean_text(text);
    let tail = s.trim_start_matches(['日', '县', '亀', '」']);
    let base = if tail.chars().count() >= 3 && s.chars().count() <= tail.chars().count() + 2 {
        tail
    } else {
        s.as_str()
    };
    base.chars().map(fold_small_kana).collect()
}

pub fn decide(
    items: &[SceneItem],
    state: &EventEvalState,
    master: Option<&ProduceMaster>,
    prior: Option<Review>,
    supported_scenario: bool,
) -> Decision {
    let event = parse_event_choices(items);
    let kind = items
        .iter()
        .find_map(|e| match clean_text(&e.text).as_str() {
            "授業" => Some("school"),
            "おでかけ" | "お出かけ" => Some("activity"),
            _ => None,
        });
    let n = event.choices.len();
    let labels = event
        .choices
        .iter()
        .map(|c| label(&c.text))
        .collect::<Vec<_>>();
    let enabled = event
        .choices
        .iter()
        .map(|c| c.state != "dim")
        .collect::<Vec<_>>();
    let selected = event.selected_index;
    let mut review = Review {
        week: state.week,
        plan: state.plan.clone(),
        labels,
        enabled,
        previews: vec![None; n],
        expected: 0,
    };
    let mut problem = None;
    let pending = prior.clone();
    if let Some(prev) = prior {
        if prev.week != review.week
            || prev.plan != review.plan
            || prev.labels != review.labels
            || prev.enabled != review.enabled
            || prev.previews.len() != n
            || Some(prev.expected) != selected
        {
            problem = Some("Event or selection changed unexpectedly");
        } else {
            review = prev;
        }
    }
    if event.ambiguous_selection
        || selected.is_some_and(|i| !review.enabled.get(i).copied().unwrap_or(false))
        || review
            .labels
            .iter()
            .enumerate()
            .any(|(i, s)| s.is_empty() || review.labels[..i].contains(s))
    {
        problem = Some("Ambiguous or disabled event selection");
    }
    if problem.is_none() {
        if let Some(i) = selected {
            if let Some(t) = event.choice_tooltips.get(&i) {
                let tip = clean_text(t);
                if review.previews[i].as_ref().is_some_and(|old| *old != tip) {
                    problem = Some("Event preview changed");
                } else {
                    review.previews[i] = Some(tip);
                }
            } else if review.previews[i].is_some() {
                problem = Some("Missing winner preview");
            }
        } else if !event.choice_tooltips.is_empty() {
            problem = Some("Preview without selected answer");
        }
    }
    let choices = event
        .choices
        .iter()
        .enumerate()
        .map(|(i, c)| EventChoiceInput {
            text: clean_text(&c.text),
            tooltip: review.previews[i].clone(),
        })
        .collect::<Vec<_>>();
    let mut ranked = rank_event_choices(&choices, state, master.filter(|_| supported_scenario));
    // A class or outing has multiple simultaneous effects. A generic
    // "card received" fragment is not sufficient evidence for this menu.
    if let Some(k) = kind {
        if n != 3
            || !master
                .and_then(|m| m.week_schedule(state.week))
                .is_some_and(|w| w.steps.iter().any(|s| s == k))
        {
            problem = Some("Event does not match the scheduled activity");
        }
        for row in &mut ranked {
            if row.matched_effect_id.is_none() {
                row.effect_source = "unknown".into();
                row.effect_summary = None;
                row.score = None;
            }
        }
    }
    let mut result = Decision {
        action: "wait_event_effects",
        reason: "Missing or ambiguous effect",
        choice_index: None,
        score: None,
        ranked,
        review: pending,
    };
    let available = |r: &&EventChoiceScore| review.enabled[r.choice_index];
    let Some(best) = result.ranked.iter().find(available) else {
        result.action = "no_available_choice";
        result.reason = "No enabled answer";
        return result;
    };
    if let Some(reason) = problem {
        result.reason = reason;
        return result;
    }
    if !supported_scenario || !(2..=3).contains(&n) {
        result.reason = "Unverified event layout or scenario";
        return result;
    }
    let mut seen = std::collections::HashSet::new();
    if result
        .ranked
        .iter()
        .filter(available)
        .filter_map(|r| r.matched_effect_id.as_ref())
        .any(|id| !seen.insert(id))
    {
        result.reason = "Duplicate event effects";
        return result;
    }
    let unknown = result
        .ranked
        .iter()
        .filter(available)
        .find(|r| r.score.is_none());
    if let Some(row) = unknown {
        // Only a two-tap dialogue with a recognized fast-forward control
        // may be probed. Never touch an already selected unknown answer.
        if !event.has_fast_forward
            || selected.is_some_and(|i| {
                result
                    .ranked
                    .iter()
                    .any(|r| r.choice_index == i && r.score.is_none())
            })
        {
            return result;
        }
        review.expected = row.choice_index;
        result.reason = "Inspect an unscored answer";
    } else if selected == Some(best.choice_index) {
        result.review = None;
        result.action = "confirm_choice";
        result.reason = "Selected answer verified against all enabled alternatives";
        result.choice_index = Some(best.choice_index);
        result.score = best.score;
        return result;
    } else {
        review.expected = best.choice_index;
        result.reason = "Select highest scoring answer for verification";
    }
    result.action = "preview_choice";
    result.choice_index = Some(review.expected);
    result.review = Some(review);
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn btn(text: &str, y: f32, state: &str) -> SceneItem {
        let mut item = SceneItem::new("button", text);
        item.box_xywh = Some([0.06, y, 0.88, 0.058]);
        item.state = state.into();
        item
    }

    fn event_scene(selected: Option<usize>, tip: Option<&str>, choice1_text: &str) -> Vec<SceneItem> {
        let mut items = vec![
            {
                let mut ff = SceneItem::new("button", "早送り");
                ff.box_xywh = Some([0.79, 0.92, 0.17, 0.038]);
                ff.state = "primary".into();
                ff
            },
            btn("飲み物買っておきました", 0.596, if selected == Some(0) { "primary" } else { "secondary" }),
            btn(choice1_text, 0.676, if selected == Some(1) { "primary" } else { "secondary" }),
        ];
        if let Some(t) = tip {
            let mut tb = SceneItem::new("button", t);
            tb.box_xywh = Some([0.31, 0.520, 0.61, 0.059]);
            tb.state = "secondary".into();
            items.push(tb);
        }
        items
    }

    #[test]
    fn dimmed_small_kana_variation_continues_review() {
        let state = EventEvalState {
            week: 1,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let d0 = decide(&event_scene(None, None, "今日のレッスンメニューです"), &state, None, None, true);
        assert_eq!(d0.action, "preview_choice");
        assert_eq!(d0.choice_index, Some(0));

        let d1 = decide(
            &event_scene(Some(0), Some("特定のPドリンクを選択して獲得"), "今日のレッスンメニユーです"),
            &state,
            None,
            d0.review,
            true,
        );
        assert_eq!(d1.action, "preview_choice");
        assert_eq!(d1.choice_index, Some(1));
        let rev = d1.review.expect("review");
        assert_eq!(rev.previews[0].as_deref(), Some("特定のPドリンクを選択して獲得"));
    }

    #[test]
    fn changed_label_still_triggers_unexpected_change() {
        let state = EventEvalState {
            week: 1,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let d0 = decide(&event_scene(None, None, "今日のレッスンメニューです"), &state, None, None, true);
        let d1 = decide(
            &event_scene(Some(0), Some("特定のPドリンクを選択して獲得"), "別の選択肢です"),
            &state,
            None,
            d0.review,
            true,
        );
        assert_eq!(d1.action, "wait_event_effects");
        assert_eq!(d1.reason, "Event or selection changed unexpectedly");
    }
}
