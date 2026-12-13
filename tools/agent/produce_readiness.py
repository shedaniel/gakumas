"""Offline interruption census and controller regression gates for the second Agitato run."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "server/tests/agent/fixtures/readiness/interruptions.tsv"
START = "20261212-101342"
FINISH = "20261212-201257"
IDOL = "葛城リーリヤ【Agitato】"


def extract(lines, runs, through):
    """Join a saved journal export to segments. Include every live start, even without a log."""
    files = {}
    for path in sorted(runs.glob("*.json")):
        if START <= path.name[:15] <= through:
            run = json.loads(path.read_text())
            if run["dry_run"]:
                continue
            if (run["idol"], run["scenario"], run["difficulty"]) != (IDOL, "初", "legend"):
                raise ValueError(f"mixed campaign at {path.name}")
            if run["status"] == "running":
                raise ValueError(f"unfinished segment {path.name}")
            files[path.name] = run
    if not files or list(files)[0][:15] != START or list(files)[-1][:15] != through:
        raise ValueError("missing endpoint")
    begin = min(x["started_at"] for x in files.values()) - 2
    end = max(x["updated_at"] for x in files.values()) + 2
    attempts = []
    active = {}
    for line in lines:
        record = json.loads(line)
        ts = int(record["__REALTIME_TIMESTAMP"]) / 1e6
        if not begin <= ts <= end:
            continue
        match = re.search(r"\brun (\d+) produce-play: (.+)", record["MESSAGE"])
        if not match:
            continue
        key = record["_PID"], match[1]
        msg = match[2]
        if msg.startswith("start Play "):
            active.pop(key, None)
            if "dry_run=0" not in msg or f"idol={IDOL}" not in msg:
                continue
            start = datetime.fromtimestamp(ts, UTC).strftime("%Y%m%d-%H%M%S")
            active[key] = {"start": start, "reason": "", "log": None}
            attempts.append(active[key])
            continue
        if key in active:
            if name := re.search(r"\blog=(\S+\.json)", msg):
                active[key]["log"] = name[1]
            if msg.startswith("tap ") and "return from daily reset" in msg:
                active[key]["reset"] = msg.split(" · ")[0]
            if msg == "cancelled" and "waiting for post-produce result transition" in active[key]["reason"]:
                msg += " / " + active[key]["reason"]
            active[key]["reason"] = msg
    if [a["log"] for a in attempts if a["log"]] != list(files):
        raise ValueError("journal and saved segment order disagree")
    for attempt in attempts:
        reason = attempt["reason"]
        if not reason:
            raise ValueError(f"incomplete journal at {attempt['start']}")
        if not attempt["log"]:
            if not reason.startswith(("stopped safely", "could not locate the turn schedule dial")):
                raise ValueError(f"review unrecognised unsaved ending at {attempt['start']}: {reason}")
            if "reset" in attempt:
                reason += " / after " + attempt["reset"]
            yield attempt["start"], "prelog", "-", "-", reason
            continue
        run = files[attempt["log"]]
        if attempt["log"][:15] == FINISH:
            # The completed exit is the endpoint, never another interruption.
            sources = [Path(name).stem for name in files if START < name[:15] < FINISH]
            if (through != FINISH or attempt is not attempts[-1] or run["status"] != "done"
                    or run.get("campaign_sources") != sources or run.get("final_score") != 13607
                    or not run.get("memory_generated") or not reason.startswith("produce complete:")):
                raise ValueError("unverified campaign completion")
            continue
        if run["status"] not in ("stopped", "failed", "guard_blocked"):
            raise ValueError(f"review non-interruption at {attempt['log']}")
        last = run["history"][-1]
        best = (last.get("recommendation") or {}).get("best") or {}
        if best.get("kind") == "wait_training_grid":
            reason += " / " + best["reason"]
        yield attempt["log"][:15], run["status"], str(run["week"]), last["screen"], reason


def snapshot(rows, output):
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(["utc", "status", "logged_week", "screen", "reason"])
    for key, status, week, screen, reason in rows:
        writer.writerow([key, status, week, screen, reason[:138]])


# Reviewed UTC attempt IDs, not guesses from broad terminal strings such as "consult".
# The second column describes the evidence needed, independent of how a test ended.
INCIDENTS = {
    "cancelled": ("101342 102424 110428", "external"),
    "class-description-guard": ("101537", "read"),
    "deselection-hud": ("104807 162024", "read"),
    "battle-timeout": ("105104 145742 145954 163243 190334", "read"),
    "wrong-resume-screen": ("105918 150655", "ambiguous"),
    "delete-loop": ("134007", "read"),
    "card-transition": ("135100", "read"),
    "inventory-toggle": ("135303 135718 141514 143532 161222", "read"),
    "selection-marker": ("140507 141807 142012", "read"),
    "missing-timestamp": ("142236", "read"),
    "title-alias": ("142331", "read"),
    "missing-title": ("142514 142649 142835 143202 160414 165128", "read"),
    "wrong-checkpoint": ("143513", "ambiguous"),
    "exam-hud": ("144935 145051 154357 184534 192823", "read"),
    "unselected-row": ("145411", "read"),
    "schedule-dial": ("150935", "read"),
    "drink-after-search": ("151342 185005", "read"),
    "upgrade-conflict": ("152259 153944 161535 185437 190031 193930", "ambiguous"),
    "changed-preview": ("153756", "ambiguous"),
    "midterm-next": ("154633", "read"),
    "memory-receipt": ("155300", "read"),
    "item-choice": ("155535", "read"),
    "item-receipt": ("160120 162346", "read"),
    "unexpected-deletion": ("162741", "ambiguous"),
    "drink-post": ("164107", "read"),
    "lesson-reward": ("165708", "read"),
    "training-grid": ("170708 174250", "read"),
    "training-menu": ("171526 181929 182346", "read"),
    "training-preview": ("171938 172349", "read"),
    "training-proof": ("174437 174541 180502 182558", "ambiguous"),
    "training-receipt": ("175022 180739 183019", "read"),
    "inventory-open": ("184231", "read"),
    "drink-inventory": ("184654", "read"),
    "trained-hand-change": ("191047 191935", "ambiguous"),
    "trained-effect": ("191558", "ambiguous"),
    "stale-battle-scene": ("192336", "read"),
    "final-next": ("193028", "read"),
    "retry-confirmation": ("193519", "ambiguous"),
    "status-overlay": ("194613", "read"),
    "generated-copies": ("195138", "ambiguous"),
    "deselection-stage": ("195427", "read"),
    "daily-reset": ("195812", "read"),
    "reset-title": ("200239", "read"),
    "reset-login": ("200357", "read"),
    # Cancelled during 100 consecutive waits on the clipped completion button.
    "completion-next": ("200548", "read"),
}

# Context at the interruption, distinct from stale end-of-segment week counters.
WEEKS = {"143513": 7, "143532": 10, "144935": 10, "145051": 10, "150655": 10,
         "150935": 10, "153756": 10, "154357": 10, "174437": 17, "184231": 18, "184534": 18,
         "192823": 18, "200239": 18, "200357": 18}

# A check can prove a component, an appropriate hold, or a bounded sequence of actions.
# A restart from a checkpoint is never a continuous replay.
W6_CARD = ("reward_transitions.w6_receive_once_through_class_effects_to_schedule",
           "reward_transitions.w6_unverified_receipt_never_becomes_an_event_choice")
W10_RANKING = ("reward_transitions.w10_local_next_then_memory",
               "reward_transitions.w10_uncertain_next_never_retries")
W16_REWARD = ("produce_readiness.w16_drink_reward", "reward_transitions.w16_linked_points_resume_drink_once",
              "reward_transitions.w16_points_authority_is_narrow",
              "reward_transitions.other_lesson_points_then_w16_drink_control")
W17_TRAINING = ("training_journey.two_trained_copies_enter_final_once",
                "training_journey.repeated_menus_partial_debit_and_delayed_receipts",
                "training_journey.unproven_training_never_charges_again_or_enters_final")
W18_RETRY = ("exam_recovery_journey.retry_last_turn_reaches_next_verified_play",
             "exam_recovery_journey.conflicting_second_copy_leaves_all_zones_intact",
             "exam_recovery_journey.carry_needs_complete_evidence",
             "exam_recovery_journey.corrected_slot_expires_with_the_observation")
ROLLOVER = ("post_exam_run.rollover_to_completion",
            "post_exam_run.changed_payment_and_destructive_prompt_never_commit")
ARCHIVE = "historical receipts"
CHECKS = {
    ARCHIVE: ("verified", "produce_readiness.recorded_campaign_receipts"),
    "card-transition": ("sequence", *W6_CARD),
    "class-description-guard": ("component", "selected_schedule.class_preview_without_select_waits_for_a_control",
                                "selected_schedule.selected_tile_uses_visible_picture_even_without_title",
                                "produce_guard.blind_confirm_blocked_on_caution_keywords_and_unexpected_dialogs"),
    "deselection-hud": ("component", "lesson_hud.preview_hp_cannot_override_two_fresh_unselected_reads",
                        "preview_score.held_before_countdown_survives_missed_goal_label"),
    "battle-timeout": ("resume", "timeout_journey.five_timeouts_to_recorded_action_and_visible_effect",
                       "late_hud.five_stops_recover_from_fresh_evidence",
                       "late_hud.w10_t4_closes_verified_overlay_once_then_observes",
                       "late_hud.stale_frames_repeated_dialog_and_hard_fault_never_trigger_input"),
    "wrong-resume-screen": ("hold", "resume_lesson.resume_refuses_a_home_frame_without_taps"),
    "delete-loop": ("sequence", "shop_journey.partial_delete_grid_returns_to_shop_once",
                    "shop_journey.w5_changed_level_in_preview_cannot_remove_base_copy",
                    "controller_recovery_chain.w5_misclassified_spending_body_never_becomes_another_preview"),
    "inventory-toggle": ("sequence", "inventory_reentry.grid_recovers_without_repeating_a_tap",
                         "inventory_reentry.missing_or_conflicting_evidence_preserved_and_never_retried"),
    "selection-marker": ("sequence", "controller_recovery_chain.multiple_transient_losses_then_a_stale_dialog"),
    "missing-timestamp": ("component", "w7_recovery.title_alias_and_timestamp_free_reader"),
    "title-alias": ("component", "w7_recovery.title_alias_and_timestamp_free_reader"),
    "missing-title": ("component", "w7_recovery.swallowed_preview_rechecks_entire_hand_and_status",
                      "card_read_recovery.unreadable_preview_dismisses_only_the_anchored_card",
                      "lift_similarity.exact_archived_stage_and_owner", "preview_matrix.play_loop_reprices_before_any_play"),
    "wrong-checkpoint": ("hold", "resume_lesson.resume_lesson_requires_exact_interrupted_session"),
    "exam-hud": ("component", "exam_settle.first_post_status_read_must_fully_corroborate_the_prior",
                 "exam_resume.slow_return_after_final_schedule", "exam_resume.independent_score_fallback"),
    "unselected-row": ("component", "exam_settle.crowded_hand_recovers_five_slots_but_cannot_claim_exact_labels"),
    "schedule-dial": ("component", "exam_resume.exam_dial_with_varying_stage_background"),
    "drink-after-search": ("component", "road_drink_targets.live_replans_without_input_on_transient_drink_hud",
                           "battle_inventory_live.retry_only_reads_an_incomplete_modal_once"),
    "upgrade-conflict": ("component", "preview_matrix.play_loop_reprices_before_any_play",
                         "exam_resume.upgrade_hidden_strip_requires_exact_tooltip_and_raised_slot",
                         "exam_resume.upgrade_in_crowded_hand_without_tile_still_verifies",
                         "card_read_recovery.recorded_upgrade_corrects_before_any_play",
                         "card_read_recovery.recorded_ambiguous_lift_can_be_dismissed_once_and_reranked",
                         "card_read_recovery.exact_temporary_upgrade_corrects_only_the_observed_slot",
                         "card_read_recovery.independent_stable_hud_recovery"),
    "changed-preview": ("hold", "preview_matrix.inconsistent_preview_never_authorizes_input"),
    "midterm-next": ("resume", *W10_RANKING, "postmidterm_receipts.midterm_result_with_log_and_no_button"),
    "memory-receipt": ("component", "postmidterm_receipts.memory_receipt_does_not_duplicate_on_retry"),
    "item-choice": ("component", "postmidterm_receipts.reward_uses_detected_tile_with_best_value"),
    "item-receipt": ("component", "postmidterm_receipts.earned_primary_title_may_advance_without_another_control",
                     "produce_sequences.decorated_item_receipt_advances_once_then_stops_on_changed_dialog"),
    "unexpected-deletion": ("resume", "shop_journey.interrupted_w13_payment_cancels_both_layers_and_preserves_deck"),
    "drink-post": ("component", "produce_readiness.delayed_drink_post",
                   "road_drink_targets.drink_never_confirms_an_unknown_secondary_dialog"),
    "lesson-reward": ("resume", *W16_REWARD),
    "training-grid": ("component", "training_grid.partial_grid_upgrades_one_copy_and_keeps_multiplicity"),
    "training-menu": ("component", "training_menu.verified_selected_grid_opens_only_the_menu",
                      "training_menu.option_names_and_prices_are_paired_across_separate_boxes"),
    "training-preview": ("component", "training_menu.selected_preview_matches_one_effect_and_debit_before_review",
                         "training_debit.retained_preview_requires_verified_chain"),
    "training-proof": ("component", "training_debit.cumulative_receipt", "training_debit.mismatch_blocks",
                       "training_zero.require_two_independent_images_and_a_fresh_execution"),
    "training-receipt": ("component", "training_debit.completion_uses_attested_debit_only",
                         "training_instances.recorded_two_receipts_leave_untrained_twin_unchanged"),
    "inventory-open": ("component", "inventory_reentry.current_list_needs_no_tab_or_top_scroll"),
    "drink-inventory": ("component", "battle_inventory_live.annotated_drink_slot_compaction_and_status_overlay",
                        "drink_recovery.missing_first_slot_requires_same_hud_and_complete_positive_second_read"),
    "trained-hand-change": ("component", "late_hud.t11_clipped_shield_uses_two_detected_digits",
                            "late_hud.t11_stale_genki_must_be_rechecked_after_training_preview",
                            "training_instances.same_turn_copy_evidence_cannot_cross_draw_or_substitution",
                            "late_hud.second_t12_decision_rechecks_delayed_score_without_playing",
                            "late_hud.unverified_or_changed_t11_cannot_release_preview",
                            "battle_inventory_live.resume_preserves_verified_duplicate_preview_checks"),
    "trained-effect": ("component", "late_hud.moving_two_card_hand_cannot_validate_stale_slot",
                       "training_instances.live_previews_rebind_swapped_copies_and_rank_slots",
                       "card_read_recovery.mixed_title_disagreement_is_recoverable_without_confirmation"),
    "stale-battle-scene": ("hold", "late_hud.stale_frames_repeated_dialog_and_hard_fault_never_trigger_input"),
    "final-next": ("component", "final_retry.clipped_sixth_requires_five_distinct_higher_scores",
                   "final_retry.keep_final_rechecks_own_next_button_and_cannot_advance_twice"),
    "retry-confirmation": ("sequence", *ROLLOVER, "review_resume.intact_free_reroll_receipt",
                           "review_resume.mismatched_retry_receipt",
                           "final_retry.ticket_confirmation_requires_the_same_pending_reservation"),
    "status-overlay": ("component", "exam_resume.status_close_is_not_a_diagonal_text_glyph",
                       "exam_resume.status_overlay_requires_circle_and_status_lines"),
    "generated-copies": ("component", "training_instances.generated_sleepy_metadata_is_not_a_training_effect"),
    "deselection-stage": ("resume", "exam_recovery_journey.195427_deselection_resumes_to_verified_play"),
    "daily-reset": ("resume", *ROLLOVER, "day_reset.exact_controls", "day_reset.ignore_only_proven_completed_trace"),
    "reset-title": ("resume", *ROLLOVER, "day_reset.exact_controls"),
    "reset-login": ("resume", *ROLLOVER, "day_reset.exact_controls"),
    "completion-next": ("resume", *ROLLOVER, "day_reset.clipped_completion_needs_both_color_and_receipt"),
    "W1 setup/change": ("component", "produce.scenario_select_targets_legend_and_skips_regular_pro_master",
                        "slot20.real_setup_reads_classify", "slot20.rental_picker_skips_plan_mismatch_row",
                        "slot20.equip_challenge_flow", "produce.setup_wizard_steps_and_step4_never_touches_boost_items",
                        "change_receipt.controller_advances_by_change_line_after_verified_receipt"),
    "W2 class/redraw": ("component", "selected_schedule.class_preview_without_select_waits_for_a_control",
                        "offer_reroll.reroll_confirmation_needs_two_matching_counts",
                        "offer_reroll.guarded_tap_reroll_gate_blocks_cost_cues_and_audits"),
    "W3 supply": ("sequence", "produce_sequences.saved_six_scene_supply_sequence"),
    "W4 SP Visual": ("component", "lesson_hud.preview_hp_cannot_override_two_fresh_unselected_reads"),
    "W5 shop": ("sequence", "shop_journey.changed_preview_cancels_and_does_not_reopen_service"),
    "W6 class/reward": ("sequence", *W6_CARD, "produce.live_week6_commu_primary_speaker_and_merged_skip",
                        "produce.card_pick_two_step_preview_does_not_duplicate_add_card"),
    "W7 Dance": ("sequence", "controller_recovery_chain.multiple_transient_losses_then_a_stale_dialog"),
    "W8 rest": ("component", "produce.week11_rest_confirm_modal_and_late_produce_flow"),
    "W9 training": ("component", "training_grid.training_does_not_exit_while_waiting_for_card_tiles"),
    "W10 midterm/rewards": ("resume", *W10_RANKING, "legend_reward.legend_matches_preview_and_modal_not_background"),
    "W11 outing/rest": ("sequence", "produce.week11_rest_confirm_modal_and_late_produce_flow",
                         "activity_schedule.flicker_restores_only_the_chosen_control",
                         "activity_schedule.does_not_replace_or_repeat_a_missing_selection",
                         "activity_schedule.failed_midterm_does_not_correct_week",
                         "campaign_replay.sparse_campaign"),
    "W12 SP Visual": ("sequence", "inventory_reentry.grid_recovers_without_repeating_a_tap"),
    "W13 shop": ("sequence", "shop_journey.wrong_upgrade_payment_backs_out_of_selected_picker_without_retry"),
    "W14 SP Visual": ("component", "produce.week14_turn_end_confirm_modal_and_garbled_clear_hud"),
    "W15 class": ("component", "event_review.compare_current_previews_then_recheck_winner"),
    "W16 Dance": ("resume", *W16_REWARD),
    "W17 training": ("sequence", *W17_TRAINING, "training_guard.bound_training_is_one_shot",
                     "training_instances.recorded_two_receipts_leave_untrained_twin_unchanged"),
    "W18 final": ("component", "exam_entry.resume_adopts_verified_absolute_values_once",
                  "battle_inventory_live.retry_only_reads_an_incomplete_modal_once",
                  "late_hud.verified_terminal_never_resumes_a_copy_decision",
                  "card_read_recovery.exclusion_retains_another_legal_card_and_only_then_ranks_skip",
                  "card_read_recovery.fallback_skip_needs_one_live_enabled_control"),
    "W18 retry last play": ("resume", *W18_RETRY),
    "ranking/retry": ("sequence", *ROLLOVER, "final_retry.linked_final_recovers_only_a_completely_verified_hidden_prefix",
                      "final_retry.linked_opening_requires_same_run_and_actual_first_turn",
                      "retry_variants.short_retry_preserves_two_confirmed_upgrades_only",
                      "retry_variants.unseen_upgrade_never_carries_to_a_new_attempt",
                      "retry_variants.no_correction_on_contradictory_readings",
                      "final_retry.unverified_payment_has_no_action",
                      "produce_sequences.changed_payment_blocks_even_with_a_stale_frame", "final_retry.controller_retries_only_once_and_restores_opening_inventory",
                      "produce_sequences.fresh_repeat_must_not_reissue_next",
                      "produce_sequences.persistent_unresolved_control_is_a_hold"),
    "day change/reopen": ("resume", *ROLLOVER, "day_reset.exact_controls", "day_reset.ignore_only_proven_completed_trace"),
    "judgement/ending": ("sequence", "produce_readiness.saved_grade_from_score", "produce.post_produce_ending_mv_60_empty_frames_waits_and_finishes_cleanly",
                         "produce.post_produce_result_sequence_records_rank_score_memory_and_advances_banners"),
    "photo/memory/exit": ("sequence", "produce.full_memory_generation_and_reveal_sequence_completes_without_restarting",
                           "result_evidence.overwrite_remains_blocked_even_with_visible_next",
                           "result_evidence.unreadable_or_ambiguous_photo_next_is_never_a_tap",
                           "produce.post_produce_friend_follow_modal_cancels_and_never_misclassifies_as_rental_picker"),
    "sparse W1–18 replay": ("sequence", "campaign_replay.sparse_campaign",
                               "campaign_stress.seeded_route", "campaign_stress.unsafe_route",
                               "post_exam_run.exit_evidence_never_replays_input"),
    "archived continuity": ("resume", "campaign_continuity.every_recorded_interruption_and_final_checkpoint",
                            "campaign_continuity.durable_roundtrip_many_restarts_and_zero_values",
                            "campaign_continuity.lost_provenance_cannot_silently_reset_state",
                            "campaign_continuity.old_archive_does_not_gain_a_false_empty_source_chain",
                            "w7_recovery.replay_stopped_135303_and_135718"),
    "fresh Home after exit": ("unsupported",),
    "continuous W1 through lobby": ("unsupported",),
}


def incidents(path=LEDGER):
    index = {}
    for name, (keys, kind) in INCIDENTS.items():
        for key in keys.split():
            utc = "20261212-" + key
            if utc in index:
                raise ValueError(f"duplicate classification at {utc}")
            index[utc] = name, kind
    with path.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    ids = [row["utc"] for row in rows]
    if ids != sorted(set(ids)) or not index.keys() <= set(ids):
        raise ValueError("missing, duplicated or unsorted ledger rows")
    for row in rows:
        row["class"], row["kind"] = index.get(row["utc"], ("unreviewed", "unknown"))
        logged = int(row["logged_week"]) if row["logged_week"] != "-" else "?"
        row["week"] = WEEKS.get(row["utc"][9:], logged)
    return rows


def node(name):
    module, function = name.split(".")
    return f"tests/agent/test_{module}.py::test_{function}"


class Results:
    def __init__(self):
        self.tests = defaultdict(list)

    def pytest_runtest_logreport(self, report):
        key = report.nodeid.split("[", 1)[0]
        if report.when == "call" or not report.passed:
            self.tests[key].append("skipped" if hasattr(report, "wasxfail") else report.outcome)


def run_checks():
    import pytest
    import cv2
    cv2.setNumThreads(1)
    results = Results()
    nodes = sorted({node(name) for _, *names in CHECKS.values() for name in names})
    code = pytest.main(["-q", "-rs", "--tb=short", "-p", "no:cacheprovider", *nodes], plugins=[results])
    return results.tests, int(code)


def gate(name, tests):
    evidence, *checks = CHECKS.get(name, ("unsupported",))
    states = [result for check in checks for result in tests.get(node(check), ["missing"])]
    if not states:
        return "unsupported"
    if "failed" in states:
        return "failed"
    if any(state != "passed" for state in states):
        return "incomplete"
    return evidence


def newer_segments(cutoff):
    """Flag later files from this campaign. Do not infer missing journal reasons."""
    for path in sorted((ROOT / "data/produce/runs").glob("*Agitato*.json")):
        if path.name[:15] > cutoff:
            run = json.loads(path.read_text())
            if not run["dry_run"] and (run.get("campaign_origin") or "").startswith("20261212-101537-"):
                yield path.name[:15]


def report(rows, tests, code, newer=()):
    counts = Counter(r["status"] for r in rows)
    classes = Counter(r["class"] for r in rows)
    outcomes = {name: gate(name, tests) for name in dict.fromkeys([*classes, *CHECKS])}
    # A sequence tests a bounded part of the controller. Only a complete campaign
    # replay, including all recoverable cases, could discharge the remaining gap.
    campaign = "continuous W1 through lobby"
    required = set(outcomes) - {"cancelled", campaign, ARCHIVE}
    ready = (code == 0 and not newer and outcomes[ARCHIVE] == "verified"
             and outcomes[campaign] == "continuous"
             and all(outcomes[k] == "sequence" for k in required))
    print(f"{'READY' if ready else 'BLOCKED'} through {FINISH} UTC  pytest={code}")
    if newer:
        print("Unreviewed later segments outside the ledger:", " ".join(newer))
    print(f"{len(rows)} interruptions: {len(rows)-counts['prelog']} saved + {counts['prelog']} before save (*)")
    cancelled = sum(r["reason"].startswith("cancelled") for r in rows)
    print(f"Live: {counts['failed']} failed, {counts['guard_blocked']} guard blocked, "
          f"{counts['stopped']} stopped (including {cancelled} cancellations), {counts['prelog']} pre-log")
    print(f"{len(rows)-cancelled} non-cancelled interruptions. The cancelled completion stall is also gated.")
    print(f"Historical receipts: {outcomes[ARCHIVE]} (one free retry, S 13,607, memory, completed exit). "
          "Home observed separately.")
    failures = [r for r in rows if r["kind"] in ("read", "ambiguous")]
    distinct = len({r["class"] for r in failures})
    print(f"{len(failures)} classified stops including the completion stall: {distinct} classes + "
          f"{len(failures)-distinct} repeats")
    for kind in ("read", "ambiguous", "external", "unknown"):
        group = [r for r in rows if r["kind"] == kind]
        names = Counter(r["class"] for r in group)
        if not names:
            continue
        print(f"{kind}: {len(group)} occurrences, {len(names)} classes, {len(group)-len(names)} repeats")
        for name, count in names.most_common():
            ids = " ".join(f"W{r['week']}/{r['utc'][9:]}" + ("*" if r["status"] == "prelog" else "")
                           for r in group if r["class"] == name)
            print(f"  {count:2} {name:26} {outcomes[name]:12} {ids}")
    print("Offline route controls (include reconstructed and injected observations, no continuity implied)")
    for name in CHECKS:
        if name not in INCIDENTS and name != ARCHIVE:
            print(f"  {name:32} {outcomes[name]}")
    return int(not ready)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", type=Path, metavar="JOURNAL", help="emit TSV from offline journal export")
    parser.add_argument("--through", default=FINISH, help="last finished segment for --extract")
    args = parser.parse_args()
    if args.extract:
        with args.extract.open() as source:
            snapshot(extract(source, ROOT / "data/produce/runs", args.through), sys.stdout)
        return 0
    rows = incidents()
    os.chdir(ROOT / "server")
    sys.path.insert(0, str(ROOT / "server"))
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "RAYON_NUM_THREADS",
                "GK_RUST_WORKERS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        os.environ[key] = "1"
    os.environ["GK_DATA"] = str(ROOT / "data")
    os.environ.pop("PYTEST_ADDOPTS", None)
    return report(rows, *run_checks(), newer=list(newer_segments(FINISH)))


if __name__ == "__main__":
    sys.exit(main())
