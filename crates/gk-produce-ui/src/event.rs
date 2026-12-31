//! Compare two-tap event previews. Keep evidence for one uninterrupted
//! controller sequence only. A pending tap is never proof of its effect.
use crate::SceneItem;
use gk_produce::master::ProduceMaster;
use gk_produce::pick::{EventChoiceInput, EventChoiceScore, EventEvalState, rank_event_choices};
use crate::screen::{clean_text, ocr_similar, parse_event_choices};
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

fn label(text: &str) -> String {
    clean_text(text)
}

fn strip_leading_icon_punct(s: &str) -> &str {
    s.trim_start_matches(|c: char| {
        matches!(
            c,
            '」' | '「'
                | '』'
                | '『'
                | '|'
                | '｜'
                | '§'
                | 'ß'
                | '•'
                | '・'
                | '●'
                | '○'
                | '◆'
                | '◇'
                | '■'
                | '□'
                | '△'
                | '▲'
                | '▼'
                | '▽'
                | '☆'
                | '★'
                | '♪'
                | '♫'
        )
    })
}

fn is_non_jp_icon_prefix(c: char) -> bool {
    c.is_ascii() || !('\u{3040}'..='\u{30FF}').contains(&c) && !('\u{4E00}'..='\u{9FFF}').contains(&c) || matches!(c, '县')
}

/// Match two normalized event choice labels via shared digit-strict OCR similarity,
/// converging to any shared icon-free trailing suffix of length >= 4 (or >= 3 when
/// icon-prefix punctuation/noise was dropped on one side) when <= 2 leading glyphs
/// differ, otherwise keeping `prev` to prevent mid-label OCR drift.
fn merge_label(prev: &str, cur: &str) -> Option<String> {
    let pa = strip_leading_icon_punct(prev);
    let pb = strip_leading_icon_punct(cur);
    let ac: Vec<char> = pa.chars().collect();
    let bc: Vec<char> = pb.chars().collect();
    let suf = ac
        .iter()
        .rev()
        .zip(bc.iter().rev())
        .take_while(|(x, y)| x == y)
        .count();
    let rem_a = ac.len() - suf;
    let rem_b = bc.len() - suf;
    let max_len = ac.len().max(bc.len());

    let digits_eq = prev.chars().filter(char::is_ascii_digit).eq(cur.chars().filter(char::is_ascii_digit));
    let short_icon_prefix_match = digits_eq
        && suf >= 3
        && ((rem_a == 0 && rem_b <= 2)
            || (rem_b == 0 && rem_a <= 2)
            || (rem_a == 1
                && rem_b == 1
                && (is_non_jp_icon_prefix(ac[0]) || is_non_jp_icon_prefix(bc[0]))));

    if !ocr_similar(prev, cur) && !ocr_similar(pa, pb) && !short_icon_prefix_match {
        return None;
    }
    if pa == pb {
        return Some(pa.to_owned());
    }
    if rem_a <= 2 && rem_b <= 2 && suf >= 4 && suf * 2 >= max_len {
        Some(ac[ac.len() - suf..].iter().collect())
    } else if short_icon_prefix_match {
        Some(ac[ac.len() - suf..].iter().collect())
    } else {
        Some(prev.to_owned())
    }
}

fn same_label(a: &str, b: &str) -> bool {
    let sa = strip_leading_icon_punct(a);
    let sb = strip_leading_icon_punct(b);
    ocr_similar(a, b) || (!sa.is_empty() && sa == sb)
}

pub fn decide(
    items: &[SceneItem],
    state: &EventEvalState,
    master: Option<&ProduceMaster>,
    prior: Option<Review>,
    supported_scenario: bool,
) -> Decision {
    decide_with_recovery(items, state, master, prior, supported_scenario, false)
}

pub fn decide_with_recovery(
    items: &[SceneItem],
    state: &EventEvalState,
    master: Option<&ProduceMaster>,
    prior: Option<Review>,
    supported_scenario: bool,
    safe_default: bool,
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
        let merged_labels: Option<Vec<String>> = if prev.labels.len() == review.labels.len() {
            prev.labels
                .iter()
                .zip(&review.labels)
                .map(|(a, b)| merge_label(a, b))
                .collect()
        } else {
            None
        };
        if let Some(labels) = merged_labels.filter(|_| {
            prev.week == review.week
                && prev.plan == review.plan
                && prev.enabled == review.enabled
                && prev.previews.len() == n
                && Some(prev.expected) == selected
        }) {
            review = prev;
            review.labels = labels;
        } else {
            problem = Some("Event or selection changed unexpectedly");
        }
    }
    if event.ambiguous_selection
        || selected.is_some_and(|i| !review.enabled.get(i).copied().unwrap_or(false))
        || review
            .labels
            .iter()
            .enumerate()
            .any(|(i, s)| s.is_empty() || review.labels[..i].iter().any(|p| same_label(p, s)))
    {
        problem = Some("Ambiguous or disabled event selection");
    }
    if problem.is_none() {
        if let Some(i) = selected {
            if let Some(t) = event.choice_tooltips.get(&i) {
                let tip = clean_text(t);
                if review
                    .previews[i]
                    .as_ref()
                    .is_some_and(|old| gk_produce::resolve::fold_key(old) != gk_produce::resolve::fold_key(&tip))
                {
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
    // Preserve all layout, continuity and duplicate checks above. Within each
    // cost class the ranked list already has the highest expected score first.
    let best = if safe_default {
        let resolved = result.ranked.iter().filter(available).filter_map(|row| {
            let id = row.matched_effect_id.as_ref()?;
            let entry = master?.events.suggestions.iter().find(|s| &s.id == id)?;
            (row.score.is_some()
                && entry.p_point_cost <= state.p_points
                && entry.stamina_cost <= state.stamina)
                .then_some((entry.p_point_cost != 0, row))
        });
        let Some((_, winner)) = resolved.min_by_key(|(paid, _)| *paid) else {
            return result;
        };
        winner
    } else {
        best
    };
    if let Some(row) = unknown.filter(|_| !safe_default) {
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
        result.reason = if safe_default {
            "Selected resolved event effect verified"
        } else {
            "Selected answer verified against all enabled alternatives"
        };
        result.choice_index = Some(best.choice_index);
        result.score = best.score;
        return result;
    } else {
        review.expected = best.choice_index;
        result.reason = "Select highest scoring answer for verification";
    }
    if safe_default {
        result.reason = "Choose a resolved enabled event effect";
        result.score = best.score;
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

    #[test]
    fn short_choice_leading_icon_noise_converges() {
        let state = EventEvalState {
            week: 1,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let mut s0 = event_scene(None, None, "ßストレス解消に付き合う");
        s0[1] = btn("」見守る", 0.516, "secondary");
        s0[2] = btn("ßストレス解消に付き合う", 0.596, "secondary");
        let d0 = decide(&s0, &state, None, None, true);
        assert_eq!(d0.action, "preview_choice");
        assert_eq!(d0.choice_index, Some(0));

        let mut s1 = event_scene(Some(0), Some("特定のPドリンクを選択して獲得"), "ストレス解消に付き合う");
        s1[1] = btn("县見守る", 0.516, "primary");
        s1[2] = btn("ストレス解消に付き合う", 0.596, "secondary");
        s1[3].box_xywh = Some([0.178, 0.407, 0.744, 0.092]);
        let d1 = decide(&s1, &state, None, d0.review, true);
        assert_eq!(d1.action, "preview_choice");
        assert_eq!(d1.choice_index, Some(1));
        let rev = d1.review.expect("review");
        assert_eq!(rev.labels[0], "見守る");
        assert_eq!(rev.labels[1], "ストレス解消に付き合う");
    }

    #[test]
    fn unseen_leading_icon_noise_converges_and_continues_review() {
        let state = EventEvalState {
            week: 1,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let d0 = decide(
            &event_scene(None, None, "§負けないアイドルにする"),
            &state,
            None,
            None,
            true,
        );
        assert_eq!(d0.action, "preview_choice");
        assert_eq!(d0.choice_index, Some(0));

        let d1 = decide(
            &event_scene(Some(0), Some("特定のPドリンクを選択して獲得"), "目|負けないアイドルにする"),
            &state,
            None,
            d0.review,
            true,
        );
        assert_eq!(d1.action, "preview_choice");
        assert_eq!(d1.choice_index, Some(1));
        let rev = d1.review.expect("review");
        assert_eq!(rev.labels[1], "負けないアイドルにする");
        assert_eq!(rev.previews[0].as_deref(), Some("特定のPドリンクを選択して獲得"));

        let d2 = decide(
            &event_scene(Some(1), Some("Pポイント+80"), "』負けないアイドルにする"),
            &state,
            None,
            Some(rev),
            true,
        );
        assert_eq!(d2.action, "preview_choice");
        assert_eq!(d2.choice_index, Some(0));
        assert_eq!(d2.review.expect("review").labels[1], "負けないアイドルにする");
    }

    #[test]
    fn short_suffix_or_duplicate_icon_rows_still_rejected() {
        let state = EventEvalState {
            week: 1,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let d0 = decide(&event_scene(None, None, "赤にする"), &state, None, None, true);
        let d1 = decide(
            &event_scene(Some(0), Some("特定のPドリンクを選択して獲得"), "青にする"),
            &state,
            None,
            d0.review,
            true,
        );
        assert_eq!(d1.action, "wait_event_effects");
        assert_eq!(d1.reason, "Event or selection changed unexpectedly");

        let mut dup = event_scene(None, None, "負けないアイドルにする");
        dup.push(btn("§負けないアイドルにする", 0.516, "secondary"));
        let d_dup = decide(&dup, &state, None, None, true);
        assert_eq!(d_dup.action, "wait_event_effects");
        assert_eq!(d_dup.reason, "Ambiguous or disabled event selection");
    }

    #[test]
    fn mid_label_and_preview_ocr_drift_continue_while_numeric_changes_reject() {
        let state = EventEvalState {
            week: 3,
            plan: Some("センス".into()),
            ..EventEvalState::default()
        };
        let d0 = decide(
            &event_scene(None, None, "似合いそうですね"),
            &state,
            None,
            None,
            true,
        );
        assert_eq!(d0.action, "preview_choice");
        assert_eq!(d0.choice_index, Some(0));

        let d1 = decide(
            &event_scene(
                Some(0),
                Some("特定のPドリンクを選択して獲得 Pポイント+100"),
                "似合いそうですれ",
            ),
            &state,
            None,
            d0.review,
            true,
        );
        assert_eq!(d1.action, "preview_choice");
        assert_eq!(d1.choice_index, Some(1));
        let rev1 = d1.review.expect("review");
        assert_eq!(rev1.labels[1], "似合いそうですね");

        // Complete review of option 1 so planner re-selects higher-scoring option 0 (expected=0).
        let d2 = decide(
            &event_scene(Some(1), Some("Pポイント+30"), "似合いそうですね"),
            &state,
            None,
            Some(rev1),
            true,
        );
        assert_eq!(d2.action, "preview_choice");
        assert_eq!(d2.choice_index, Some(0));
        let rev2 = d2.review.expect("review");

        // Re-reading choice 0 with kana-folded drift keeps continuity, while kanji or numeric swaps reject.
        let d_kana = decide(
            &event_scene(
                Some(0),
                Some("特定のPドりンクを選択して獲得 Pポイント+100"),
                "似合いそうですね",
            ),
            &state,
            None,
            Some(rev2.clone()),
            true,
        );
        assert_eq!(d_kana.action, "confirm_choice");

        let d_kanji = decide(
            &event_scene(
                Some(0),
                Some("特定のPドリンクを選択して獲待 Pポイント+100"),
                "似合いそうですね",
            ),
            &state,
            None,
            Some(rev2.clone()),
            true,
        );
        assert_eq!(d_kanji.action, "wait_event_effects");
        assert_eq!(d_kanji.reason, "Event preview changed");

        let d_num = decide(
            &event_scene(
                Some(0),
                Some("特定のPドリンクを選択して獲得 Pポイント+80"),
                "似合いそうですね",
            ),
            &state,
            None,
            Some(rev2),
            true,
        );
        assert_eq!(d_num.action, "wait_event_effects");
        assert_eq!(d_num.reason, "Event preview changed");
    }

    #[test]
    fn outing_recovers_unaffordable_dimmed_text_choices_and_confirms_sole_enabled_choice() {
        let mut hdr = SceneItem::new("button", "おでかけ");
        hdr.box_xywh = Some([0.0444, 0.0292, 0.2222, 0.0917]);
        hdr.state = "secondary".into();
        let mut ff = SceneItem::new("button", "早送り");
        ff.box_xywh = Some([0.7889, 0.9187, 0.1741, 0.0375]);
        ff.state = "primary".into();
        let mut cost_p0 = SceneItem::new("button", "P");
        cost_p0.box_xywh = Some([0.7926, 0.5, 0.1352, 0.0344]);
        cost_p0.state = "dim".into();
        let mut cost_80 = SceneItem::new("text", "-80");
        cost_80.box_xywh = Some([0.85, 0.5031, 0.0741, 0.0271]);
        let mut cost_p1 = SceneItem::new("text", "P");
        cost_p1.box_xywh = Some([0.8, 0.5833, 0.0463, 0.0219]);
        let mut c0_txt = SceneItem::new("text", "切磋琢磨できていますね");
        c0_txt.box_xywh = Some([0.1278, 0.5302, 0.4944, 0.0281]);
        let mut c1_txt = SceneItem::new("text", "仲良しなんですね");
        c1_txt.box_xywh = Some([0.1315, 0.6104, 0.3574, 0.0281]);
        let mut trouble_txt = SceneItem::new("text", "トラブル追加");
        trouble_txt.box_xywh = Some([0.6907, 0.6594, 0.2352, 0.0312]);
        let mut c2_btn = SceneItem::new("button", "上手くやれているようですね");
        c2_btn.box_xywh = Some([0.0741, 0.675, 0.8519, 0.0583]);
        c2_btn.state = "secondary".into();
        let mut dlg = SceneItem::new("text", "いいですね。葛城さんは、");
        dlg.box_xywh = Some([0.1019, 0.7635, 0.4315, 0.0271]);

        let items = vec![
            hdr.clone(),
            ff.clone(),
            cost_p0.clone(),
            cost_80.clone(),
            cost_p1.clone(),
            c0_txt.clone(),
            c1_txt.clone(),
            trouble_txt.clone(),
            c2_btn.clone(),
            dlg.clone(),
        ];
        let parsed = parse_event_choices(&items);
        assert_eq!(parsed.choices.len(), 3);
        assert_eq!(parsed.choices[0].text, "切磋琢磨できていますね");
        assert_eq!(parsed.choices[0].state, "dim");
        assert_eq!(parsed.choices[1].text, "仲良しなんですね");
        assert_eq!(parsed.choices[1].state, "dim");
        assert_eq!(parsed.choices[2].text, "上手くやれているようですね");
        assert_eq!(parsed.choices[2].state, "secondary");

        // Mixed flicker: choice 1 flips to `button state="dim"` while choice 0 stays `text`.
        let mut c1_dim_btn = SceneItem::new("button", "仲良しなんですね");
        c1_dim_btn.box_xywh = Some([0.0741, 0.5833, 0.8519, 0.0708]);
        c1_dim_btn.state = "dim".into();
        let mut items_mixed = items.clone();
        items_mixed[6] = c1_dim_btn;
        let parsed_mixed = parse_event_choices(&items_mixed);
        assert_eq!(parsed_mixed.choices.len(), 3);
        assert_eq!(
            parsed_mixed.choices.iter().map(|c| c.state.as_str()).collect::<Vec<_>>(),
            vec!["dim", "dim", "secondary"]
        );
    }
}
