# Architecture

The goal is an ML agent that plays 学マス (Gakuen Idolmaster, DMM PC version) on this headless box. It recognises each game screen and decides what to tap.

## Milestones

Tracked in [roadmap.md](roadmap.md) (M1 headless host/road baseline `done`, M2 Android ADB host + master rules `in flight`, M3 Rust core, M4 autonomous `定期公演『初』` produce, M5 continuous multi-scenario farming).

## Processes

All are systemd **user** units, symlinked from `ops/`:

| Unit | Runs | Notes |
|---|---|---|
| `gk-compositor` | `weston --backend=headless --renderer=gl` | Wayland socket `gk-wl` |
| `gk-display` | rootful `Xwayland :101` | Requires the compositor. See [display.md](display.md) |
| `gk-display-dummy` | rootless Xorg dummy `:101` | Software fallback. Conflicts with the two above |
| `gk-gateway` | `server/.venv/bin/gk-gateway` (Starlette/uvicorn) | `0.0.0.0:7000`, no auth by design (tailnet only) |
| `gk-gamehost` | `server/.venv/bin/gk-gamehost` | Legacy X11/Proton game host: supervises `gk-game`, captures via `x11grab` VAAPI, injects XTest input |
| `gk-gamehost-adb` | `server/.venv/bin/gk-gamehost` (`GK_BACKEND=adb`) | Primary Android ADB game host: supervises the phone package via `scrcpy-server v5.0.1`, passthrough H.264 + Opus audio, Unix-socket BGR frames (`$GK_DATA/gamehost-frame.sock`), and zero-fling touch injection. Safe to restart (keeps phone state); needs no `gk-display` or `gk-compositor` |
| `gk-perception` | `server/.venv/bin/gk-perception` | Grabs game frames from the ADB frame socket (~5 ms median) or X11 (~28 ms), publishes `scene` messages. Runs at `Nice=10` so OCR bursts yield to the game |
| `com.gakumas.ocr` (Mac, launchd) | `server/.venv/bin/gk-ocr` | Optional. Does perception's reads over HTTP on :7001 when `GK_OCR_URL` points at it |
| `gk-actions` | `server/.venv/bin/gk-actions` | Runs procedures (collect 活動費, claim missions…) when the console asks |
| `pipewire`, `wireplumber`, `pipewire-pulse` | the distro's user units | Game sound. WirePlumber links the game's streams to the `gk-game` null sink; ffmpeg records its monitor through pipewire-pulse. See Streaming, Audio |
| `gk-game` | transient, made by the game host with `systemd-run` | DGPFL `cli.py launch gakumas --no-update`. It is a separate unit so the game survives game-host restarts. Output goes to `data/logs/game.log` |

Restarting `gk-gamehost` adopts a running X11 game; restarting `gk-gamehost-adb` reconnects cleanly without wiping phone state. Restarting `gk-display` or `gk-compositor` kills the X11 game.

## Code

- [config.py](../server/gk/config.py) holds all settings. Each one can be overridden by env: `GK_DATA`, `GK_DISPLAY`, `DGP_PROTON`, `STEAM_COMPAT_DATA_PATH`, `GK_HOST`, `GK_PORT`, `GK_FPS`, `GK_JPEG_Q`, `GK_AUDIO_SOURCE` (pulse source for game sound, default `gk-game.monitor`; `lavfi:<graph>` such as `lavfi:sine=440` plays a test tone instead) and `GK_AUDIO_KBPS` (Opus bitrate, default 64).
- [server/gk/gamehost/](../server/gk/gamehost):
  - `display.py` starts `gk-display` and waits for the socket.
  - `game.py` launches, adopts, kills and auto-restarts the game, with backoff after quick deaths. It always sets `DISABLE_RTKIT=1`, so that PipeWire's module-rt does not set the game's `RLIMIT_RTTIME` to 0, which gets it SIGKILLed (display.md). Extra game env comes from `GK_GAME_ENV="K=V;K2=V2"`. Keys outside the pass-through list (`DGP_`, `STEAM_`, `PROTON_`, `WINE*`, `DXVK_`, `LD_` and a few named ones) reach the game only through it.
  - `capture.py` finds the game window (an X root child with "gakumas" in its name/class) and runs ffmpeg on that region. It also handles stream settings and adaptive bitrate, and starts each stream's audio encoder while that viewer has sound on.
  - `audio.py` creates the `gk-game` PipeWire null sink and builds the Opus encoder command (see Streaming, Audio).
  - `inputs.py` injects XTest mouse and keys. The mouse stands in for touch.
  - `adb.py` implements the M2 Android ADB backend (`AdbDisplay`, `AdbGame`, `AdbCapture`, `AdbInjector`) over `scrcpy-server v5.0.1` — hardware H.264 passthrough + Opus audio, persistent low-latency `ffmpeg` BGR decoder feeding `$GK_DATA/gamehost-frame.sock`, `wm size` override/reset, phone health polling (battery, temperature, charging, screen), and zero-fling touch/wheel injection.
  - `main.py` connects to the gateway bus and selects `adb` or `x11` from `GK_BACKEND`.
- [server/gk/agent/](../server/gk/agent)
  - `frames.py` grabs canonical `540×960` / `960×540` lossless BGR frames from `$GK_DATA/gamehost-frame.sock` (~5 ms median, headless with no X11) when `GK_BACKEND=adb`, or straight from X11 (~28 ms) in `x11` mode.
  - `vision.py` is the recogniser. It turns one frame into elements (see below).
  - `refs/*.png` are icons OCR cannot name, matched by template. The file name is the element's text.
  - `scene.py` reads a scene: OCR-tolerant text matching, the screen name, what the home screen shows.
  - `perception.py` and `actions.py` are the two services (`actions.py` `close_dialog` / `home` also recovers from `日付変更`, `通信エラー`, and `データ更新`/`デタ更新` popups by tapping `タイトルへ`).
  - `ocrserver.py` is `gk-ocr`, the recogniser over HTTP for the Mac helper (see Remote reads below).
  - `road.py` plays アイドルへの道 battles (see アイドルへの道 battles below). `ahead.py` runs a battle's next search before the read that confirms its state, `timing.py` keeps the per-play clock, and `doom.py` says when a try cannot reach its target (Battle timing).
  - `produce_guard.py` is a thin Python facade over the shared Rust `gk-produce::guard` engine (`gk_py.guard_classify_danger`, `gk_py.guard_check_tap`, `gk_py.PyProduceGuard`), preserving the Python API (`classify_danger`, `check_tap`, `ProduceGuard`, `GuardBlocked`, `DangerMatch`, `DangerReport`) while keeping all rule tables and classification in Rust (`crates/gk-produce/src/guard.rs`). It aborts automated produce runs before tapping jewel/石 spend, AP回復/APドリンク, real-money/ショップ purchases, ガシャ, メモリー削除/変換, おまかせ編成, 獲得量上昇アイテム or blind confirms on unexpected/risky popups, while permitting verified in-produce 相談/特別指導 spending with Pポイント (including selected-item state, `交換確認`, `相談終了確認`, `特別指導開始確認`/`特別指導終了確認`, `プロデュース再開`, and in-produce `強化`/`削除` card pickers, ignoring emoji-only icon-OCR dialog noise when a safe confirm title is present), bare Home passive chrome (still hard-blocking Home taps touching `ショップ`/`ガシャ`/`ガチャ`/`パス`/`ジュエル`/`購入`), and safe first-run produce setup modals (`レンタル可能`, `ボイス再生確認`, `コミュ早送り設定`, `演出スキップ設定`, `サポートイベント設定`, `獲得ガイド表示設定`), recording structured tap audit entries.
  - `produce.py` is the thin M4 **定期公演『初』 レジェンド (Legend)** desktop tap-planning and control-loop glue (`scout_scene`, `ProduceState`, `_run_battle_handoff`, `produce-scout`, `produce-play`) over the shared Rust `gk-produce::screen` classifier and parsers (`inspect_produce_screen`, `classify_produce_screen`, `parse_week_status`, `parse_card_offers`, `parse_drink_offers`, `parse_deck_picker`/`parse_upgrade_pick`/`parse_delete_pick`/`parse_change_pick`, `parse_consult_screen`, `parse_event_screen`/`parse_event_choices`, `parse_result_screen`, `extract_bottom_bar_drinks`, `parse_battle_hud` all delegate directly to `gk_py`): targets `初` レジェンド exclusively (18 weeks, midterm week 10, Vo/Da/Vi stat cap 3000, レジェンドレッスン / 特別指導; skips Regular / Pro / Master). Calibrated against live 540×960 captures through full end-to-end Run #1 completion (Weeks 1–18, ending/memory generation & reveal, return to Home):
    - 18 canonical screen classes (classified in `crates/gk-produce/src/screen.rs` with zero Python dependencies): `danger`, `lobby` (including bare Home frames missing `プロデュース中` OCR via shared `guard.rs` widget + bottom-nav detection so Home `親愛度` never triggers `popup_reward`), `scenario_select` (both RPM and Legend lobbies — excludes `P評価ランク実績` from `result`; on RPM mode taps the `⇄` Legend toggle at px `(65, 590)` / `(0.1206, 0.6152)` before tapping `レジェンド LEGEND 20` at `(0.50, 0.708)`), `setup_wizard` (`1.アイドル選択`, `2.サポート選択`, `3.メモリー選択`, `4.開始確認`/`4.最終確認`, `rental_picker`, `support_picker`, `memory_picker`, and `challenge_item_picker` — navigates presets to agent-managed slot `20/20` via shortest-path interior swipe without editing slots `1..19`, equips the `チャレンジPアイテム` on step 2 and writes slot `20/20` from the loadout search's winner through `gk.agent.slot20` (Slot 20 writer below), refuses to start a Legend run with an empty Challenge slot on `4.開始確認`, advances via `次へ` `(0.50, 0.854)`, never touches `獲得量上昇アイテム`/`使う` checkboxes, and only taps `プロデュース開始` when AP `N→M` is sufficient), `setup_modal` (first-run settings, `スキルカード詳細`/`Pドリンク詳細`/`Pアイテム詳細` via `閉じる`, `特別指導開始確認`/`相談開始確認` via `開始する`, `プロデュース再開` via `再開する`, `再挑戦確認` via `プロデュース終了`, `メモリーフォト保存確認` via `決定`, `ターン終了`/`夕ーン終了` modal confirm), `popup_reward` (`メモリー効果`, P-item/single-card/trouble-card reveals with `acquired_item`/`acquired_card` extraction, `活動支給`/`差し入れ` center gift-banner targeting `supply_gift_target` never matching top-left `cy < 0.15` headers, post-exam `判定` + `合格`/`不合格`, post-produce `親愛度`/`プロデューサーLv`/`ミッション達成`/`獲得報酬`), `week_schedule` (`中間まで N週` / `最終まで N週`, top-center P-coin balance `x∈[0.38,0.63], y∈[0.06,0.115]`, 3-column `/3000` stat rings, `Vo.レッスン`/`Da.レッスン`/`Vi.レッスン`/`レジェンドレッスン`/`追い込みレッスン`/`授業`/`おでかけ`/`相談`/`特別指導`/`活動支給`/`休む` with two-tap `SELECT` confirmation), `event_choice` (choice pills in `y ∈ [0.46, 0.78]`, filtering speaker tags/rank circles/tooltips, two-tap preview -> orange `primary`/`>>` confirm), `drink_pick` / `card_pick` (real 2-step `受け取るPドリンク`/`受け取るPアイテム`/`受け取るスキルカード` pickers, post-midterm 5-card `SELECT 獲得`, 4-row `Pドリンク所持上限` overflow modal, cap-blocked decline), `consult` (selected-item `交換する` -> `交換確認` -> `交換`, `交換済`/`dim` filtering, `終了` -> `相談終了確認`/`特別指導終了確認` bottom-right `決定`/`終了する` excluding dimmed `…終了確認` headers, plus `特別指導` hub card selection via `customize_el`/`upgrade_el`, 3-option picker `custom_options`, and `カスタマイズ確認` + `Pポイント` modal confirming into `ProduceState.custom_cards` → `to_state_cfg()["custom"]`, capped at 2 customizations per visit), `upgrade_pick` / `delete_pick` / `change_pick` (unified `parse_deck_picker` filtering trouble cards and dimmed tiles, stripping `+` base names, protecting unique SSR signatures), `lesson_or_exam`, `exam_ranking` (`1st`..`6th` + `次へ`, skipping `再挑戦`), `result` (evaluation, memory photo select, memory generate, reveal, generated memory detail, `プロデュース完了`), and `unknown` (including `お仕事` top-left header + `home`/`back` bottom nav; separate `loading_streak` up to 85 at `0.55s` polling / 240 post-produce for the 130s ending MV, `hud_transition_streak` up to 10 with guarded upper-center animation-skip taps at `ANIMATION_SKIP_POINT=(0.50, 0.28)` capped at `ANIMATION_SKIP_MAX_STREAK=6` and `0.40s` settle—never firing on loading/network/post-produce/danger/dialog/system-interrupt frames—falling back to `HUD_SAFE_TAP_POINT=(0.50, 0.72)` on static HUDs, vs 4 for non-HUD unknown screens, plus action-aware post-tap settle alignment: `0.35s` dialogue, `0.38s` fast taps/1st-tap previews, `0.80s` heavier transitions).
    - Delegates pure screen parsing/classification (`gk-produce::screen`), safety guardrails (`gk-produce::guard`), masterdata (`gk-produce::master`), and coupled-deal decisions (`gk-produce::pick`) to Rust `gk_py`:
    - **Card-offer reroll (live).** `parse_card_offers` also returns `rerolls_left` (an `あとN回` label inside or within 0.2 x / 0.12 y of the `再抽選` button; `0` when the button is dim; `None` when unreadable, in which case the agent assumes a run budget of 1 via `ProduceState.offer_rerolls_used`). `scout_scene` (`_card_offer_decision`) calls `produce_pick.decide_card_offer` only when `GK_OFFER_REROLL` is not `0` (default on), a reroll is left, the per-page counter (`ProduceState.offer_rerolls_page`, reset on confirm/skip) is 0 and `card_reroll_allowed(view)` passes. A `reroll` verdict yields `recommendation.action = "reroll_offer"` and a planned tap with `card_reroll: true`; the loop taps it through `guarded_tap(..., card_reroll=True)`, bumps the counters and simply re-reads and decides again on the new offers. `take`/`skip` carry the verdict in `recommendation.reroll`; a skip now sets `recommendation.action = "skip_card"`.
    - **Is a reroll free?** The generic guard only treats `再抽選` as a caution keyword (it blocks blind confirm taps next to it), so it is not forbidden, but nothing in the repo or run logs proves it is free (the screen shows `あとN回`, a limited per-run count, and no currency). So the reroll goes through a stricter gate, `gk-produce::guard::check_card_reroll_tap` (`gk_py.guard_check_card_reroll`, `ProduceGuard.check_card_reroll`, `produce_guard.card_reroll_allowed`): allowed only when the scene has no danger, shows the offer chrome (`獲得ガイド` / `カード除去`), the button is a bare `再抽選` (optionally `あとN回`), no other dialog than the `スキルカード獲得` header is open and no currency/purchase/confirm cue (`ジュエル`, `有償`, `無償`, `課金`, `マニー`, `コイン`, `チケット`, `購入`, `AP`, `円`, `¥`, `不足`, `確認`, `はい`, `いいえ`) is on screen. Anything else raises `GuardBlocked` category `reroll_unverified` at tap time and, at decision time, just disables rerolling for that page. If a paid confirmation dialog ever appeared after the tap, the normal guard (`danger`/`unexpected_popup`) aborts the run.
      - **Idol plan & bias:** `ProduceState` (plus `setup_wizard` step-1 header OCR) auto-detects `plan` (`センス`/`ロジック`/`アノマリー`), `specialty`, `family`, signature P-item (including Agitato `天性の才能` compiled in `rules/items.json`), and Vo/Da/Vi target weights (`produce_pick.idol_stat_weights`) via `produce_master.idol_plan(...)` and `exam_spec("final", ...)`.
      - **Battle handoff (`_run_battle_handoff`):** Hands active lessons and exams to `road.play_battle` (passing `drinks`, `drink_coords=PRODUCE_DRINK_SLOTS` `((45, 912), (110, 912), (175, 912))`, `is_lesson`, `clear_score`, `perfect_score`, `objective="lesson"` for lessons / `"mean"` for exams, `guard`, and `battle_spec`, then syncing remaining `drinks`, `stamina`, `deck`, and `items` back into `ProduceState` via `battle_result`). For lessons, prefers Rust-parsed HUD `CLEARまで`/`PERFECTまで` (`parse_battle_hud`) and falls back to `produce_master.lesson_spec(week, sp=..., family=...)`. For midterm (W10) and final (W18) exams, passes exact turn counts, criteria weights, piecewise score curves (`exam_spec.score_mults`), and rival rank targets into `road.play_battle` and `ProduceState.last_battle_spec`. Every `battle_spec` also carries the run's `deck`; `road.deck_with_spec_fallback` plays from it (step 「deck read N cards, the produce run has M …」, warn) when the battle's pile read finds fewer cards, because on Android the produce battles' pile read came back empty or nearly so on 2026-12-11 (the midterm's stage file has `deck: []`, a lesson read 1 card of 22). The live pass line `pass_target_score` is still the master 3rd place without the Challenge P-items' rival multiplier (Produce emulator results).
      - **Event choices** use Rust `rank_event_choices` with the screen text, preview tooltips and current produce state. The Python host includes `recommendation.ranked[]` in the event and live payload. Each row carries `kind=event`, `target`, zero-based original `choice_index`, `score`, `matched_effect_id`, `trouble_penalty`, `reason` and `available`. The first available row in score order supplies `action=choose`, `choice`, `choice_index` and `score`. Dim rows cannot be selected or confirmed. All dim gives `action=no_available_choice` with no tap. An enabled preview already selected uses `confirm_choice` without rescoring.
      - **Consult prices (`parse_consult_screen`):** Rust `parse_consult_shop` falls back to `ProduceMaster::consult_cost(...)` (by action/count or item rarity) when OCR misses an upgrade, delete, card, or drink price.
    - **Download waits.** On an unknown scene, the desktop loop accepts the status labels `データダウンロード中` and `データダウロード中` alongside a percentage and the observed loading graphic OCR `J一NO`, even when detected as buttons. Other controls, tiles, dialogs and system interrupts disqualify this exception. The existing loading limit is 85 frames (240 after produce). Ambiguous fragments alone still count toward the four-frame strict stop. If an unknown, loading or in-produce transition exhausts its limit, the last event’s `reason` records the wait type, count, limit and final scene summary before writing both JSON and JSONL.
    - Gates every screen and tap through `produce_guard.ProduceGuard` and persists structured JSON/JSONL run logs to `$GK_DATA/produce/runs/` for `#/produce`.
- [server/gk/exam/](../server/gk/exam) is the exam/stage battle engine: card text → effects, a simulator and a search policy. `tools/exam/compile_rules.py` compiles `rules/cards.json`, `rules/items.json` and `rules/drinks.json` directly from pinned `$GK_DATA/master/` (attaching icon paths and OCR-name aliases from `zukan.json` when present, retiring the OCR card overrides in `overrides.json`). `gbench.py` compiles card customisations from `$GK_DATA/master/customs.json` (including `LessonCountAdd` on `ExamLesson*` effects with trailing parentheticals, reaching 163/163 `ok` on `idolroad`), defaults `hajime` lesson problems (`scene.kind == "lesson"`) to flat `1.0` multipliers with `is_lesson=True` (eliminating all `no` problems across all 4 sets), and maps P drinks from `$GK_DATA/master/drinks.json` (33/33 `ok` after `初星スペシャル青汁X` `play_gen_upgraded`). `直接効果で` triggers are direct-effect scoped, `低下状態回復` cures debuffs LIFO (confirmed on stages 23/26), `不安` uses `0.667` (`examBlockAddDownPermil`), `再演` (`Effect::Replay`, `ExamStatusEnchantEncore`) installs a once-per-card self-replay trigger with `limit` and `per_turn` caps (cost-free replay without re-installing `Replay`, plus `TriggerEvent::EveryTurns` turn-interval firing), `NextCost` supports optional card filters (`active`/`mental`/`name:<card>`, fixing `奇跡を起こした一番星` and `憧れのはじまり`), `ScorePct` supports `per: "removed:<name>"` (`最初の鳥`), `TurnBuff::ResCostUp` (`res_cost_up` / `強化状態コスト増加`) doubles resource costs (`止まない嵐`, `世界を魅了する姿`), `Zone` supports `pad_deck_basic` (`H.I.F応援棒`), `remove_basic` + `Cond::DeckRarityGe` (`ガラスはつみ(黒)`, `はつぼしメダル(黒)`, `はつぼし記章`), `play_gen_upgraded` (`初星スペシャル青汁X`), and `move_named` from `removed` (`世界を魅了する姿`), `Effect::Heal` tags cards with `heal` (`これでばっちり`), P drinks execute without spending `plays_left` (`DRINK_BASE - slot`, `direct=False`), and produce lesson mode (`is_lesson`, `clear_score`, `perfect_score`) exits immediately on `perfect_score` while preserving stamina and rewarding remaining HP in search. `produce_master.py` and `produce_pick.py` are thin Python facades over the shared Rust `gk-produce` crate (`gk_py.PyProduceMaster` and `gk_py.produce_*`), keeping zero duplicated produce masterdata/decision logic in Python while preserving full backwards-compatible Python APIs (`week_schedule`, `lesson_spec`, `exam_spec`, `consult_cost`, `event_choice_effects`, `idol_plan`, `recommend_challenge_p_items`, `rank_for_score`, `idol_stat_weights`, `eval_deck`, `rank_card_picks`, `rank_upgrades`, `rank_deletions`, `rank_drink_picks`, `recommend_week_action`, `score_event_choice`, `rank_event_choices`). See Exam engine below.
- [crates/](../crates) is the shared Rust workspace (`gk-rules`, `gk-exam`, `gk-produce`, `gk-py`):
  - `gk-rules`: pure-Rust rule AST/loader deserializing `server/gk/exam/rules/{cards,items,drinks}.json` verbatim.
  - `gk-exam`: flat allocation-light battle simulator + CRN racing search (with P-drinks and produce lesson mode) + distilled MLP inference (`PyDistillModel` wrapping `Arc<DistillModel>`) + coupled-deal deck evaluator. A state may carry an optional **`BattleUtility`** (`state.rs`; `State::set_utility`, cloned with the state into every search): `hp_weight` (評価値 per surviving HP), `drink_weight` (per unused P-drink), `clear_bonus`, and a `ScoreCurve` (`Linear`, or `Piecewise` segments with a `fail_score` below which the clear bonus is lost: `ScoreCurve::legend_midterm(fail_score)` and `legend_final()` are the exact 初 レジェンド exam 評価値 curves). Searches then rank by `terminal_utility` (lessons: `lesson_outcome` with the utility's HP/drink weights instead of the defaults 10/200; exams: `BattleUtility::eval`) and `eval_interior` at the horizon. Without one, everything is raw score as before. A state may also carry **support card upgrades** (`State::set_support_upgrades(&[SupportUpgrade {permil, turn_type, key}])`): each card entering the hand rolls `ExamRng::support_roll(turn, inst, key) < permil` per support not yet spent this turn (turn type matching, or any when `None`) and a success upgrades it for the battle (スキルカードサポート; Produce loadouts). A plain RNG draws the roll from its stream (`gen_range(1000)`); a coupled `KeyedRng` hashes `(seed, key, turn, reshuffle cycle, card name, copy)` instead, so the main stream (shuffles, random effects) never depends on which supports are equipped. `build_keyed_state_with(…, prep)` runs `prep` on the state before turn 1 is dealt, so upgrades set there roll on the opening hand too.
  - `gk-produce`: portable (zero Python dependencies, ready for desktop PyO3 and Android JNI/UniFFI) produce core — all 4 Phase 3 pillars complete:
    - `master.rs`: `ProduceMaster::from_json`/`from_file`, `week_schedule`, `lesson_spec`, `exam_spec` with `score_mults` (the game's exam % formula: curve ‰ rounded up, the 審査基準 shortfall factor, +100 %, then ceil(× `PRODUCE_EXAM_MULT_SCALE` 1.5); see Produce emulator results, Exam multiplier formula) and `target_score`, `consult_cost`, `event_choice_effects` with Ratcliff–Obershelp similarity, `idol_plan`, `rank_for_score`, `scenario_meta`, `stat_cap` 3000.
    - `pick.rs`: `idol_stat_weights`, `eval_deck`, `rank_cards`, `rank_upgrades`, `rank_deletes`, `rank_drinks` executing coupled-deal rollouts multi-threaded in pure Rust with optional `&DistillModel` and zero Python round-trips (~24–54 ms per 32-deal decision on 20-card decks including P-drinks), `recommend_week_action`, `score_event_choice`, `rank_event_choices`, plus the HP value model:
      - `marginal_hp_eval(week, total_weeks, midterm_week, stamina, max_stamina, rests_left)`: hand-built expected 評価値 of one more HP at this point of a Legend run (pre-Midterm drains and the +70 % pre-exam heal cap; zero recovery after W10 and the W12–W16 budget; `0` in the Final week; scaled up when 休む uses run out).
      - `battle_utility_for_week(week, total_weeks, midterm_week, is_lesson, stamina, max_stamina, rests_left, fail_score, clear_bonus)`: lessons get `hp_weight = 0` (since 2026-12-12, Produce emulator results, Stat planner: pricing surviving HP at `marginal_hp_eval` made the lesson search miss PERFECT with HP to spare; 0 measured +233 / +298 評価値 over 150 CRN runs), `drink_weight = 200` as fallback when no per-slot forecast is available (Lesson drink forecast below), linear score; the Midterm gets `legend_midterm(fail_score)` with `clear_bonus` 504; the Final `legend_final()` with `clear_bonus` 1700. **Both exams put `hp_weight = drink_weight = 0`**: pricing HP at `marginal_hp_eval` (~20–34/HP) and drinks at 160 in the Midterm made the search hoard them (Midterm score −4.5k, pass 87 % → 72 %, net ≈ −1000 評価値 over 150 CRN runs), and zero matched "no utility" within noise.
      - `recommend_week_action` with `WeekHeuristicParams::use_hp_opt` (default `true`; `WeekStatus.rests_left`, default 2 when absent): 休む / おでかけ score the integrated `marginal_hp_eval` of the HP they restore instead of the fixed stamina floor bonus, lessons and 授業 pay 0.25 × the HP they spend, 活動支給 is valued higher while P-points are below 2× the consult threshold, and lesson / 授業 / 追い込み stat gains are valued by `StatPlanner` (`WeekHeuristicParams::use_stat_plan`, default `true`): the option's score is 75 (授業 80, 追い込み 220) + Δ(expected final 評価値) / 2.1, with no flat SP bonus (the SP gain is in the value). `use_stat_plan = false`, and any master without exam configs, keeps the old `stat_marginal_value` (`0.55 + 0.45·w` idol weights, deficit factor, lag boost, SP +60). `use_hp_opt = false` is the old HP heuristic.
      - `StatPlanner::new(master, idol, StatPlanInputs)` / `value(stats)` / `value_after(stats, gain)`: `J(stats)` = the best expected final 評価値 over every way to spend the remaining schedule's stat gains (each later レジェンドレッスン to one stat at its expected SP/normal PERFECT + `lesson_limit_up`, split `equal_all_three`; each later 授業 (+100 / 150 / 200 by event phase) to one of the two top-criterion stats; all × (1 + growth %); gains past 3000 overflow to the other stats). 評価値 = 2.1 × Σ min(stat, 3000) after the exam rank stat bonuses + `midterm_eval_legend` + `final_eval_legend` + `final_rank_bonus`. Exam score = `K · Σ_t mult(type_t) · e^r`: `exam_score_mults` (curve, 審査基準 shortfall factor, ×1.5), turn counts from `exam_turns`, `K` = `STAT_PLAN_MIDTERM_K` 280 / `STAT_PLAN_FINAL_K` 800, `r` over 32 equally likely emulator residuals (`STAT_PLAN_MIDTERM_RESIDUALS` / `STAT_PLAN_FINAL_RESIDUALS`, fat left tail). Rank: each master rival uniform in [min, max] × the rival multiplier (`STAT_PLAN_RIVAL_MULT_MIDTERM` 1.67 / `_FINAL` 2.01, the three Challenge P-items). A failed midterm ends the run (2.1 × stats + 0.22 × score); a passed one adds the expected rank stat bonus. Pre-midterm gains are enumerated against the midterm, post-midterm ones against the final (distinct sums only; ≤ 17 ms at W1, µs by W16). `WeekStatus` inputs (all optional): `growth_pct` (default the idol's growth), `sp_rate` (default 0.5), `lesson_limit_up` (default: a lesson option's `expected_gain` − master PERFECT, else 0), `rival_mult_midterm` / `rival_mult_final`. The emulator passes all of them; the live agent passes `lesson_limit_up` = 30 × equipped Challenge P-items.
    - `reroll.rs`: skill-card **offer reroll** decision (`decide_offer_reroll`, pure core `decide_from_values`, `RerollParams`, exposed as `gk_py.produce_decide_offer_reroll` / `produce_pick.decide_card_offer`). One coupled `rank_cards` call rolls out the current offers plus a deterministic sample (24) of the offer pool (same plan or フリー, not upgraded / トラブル / 基本 / signature / legend, same rarities as the offers) so every Δ shares the same deals. `ev_reroll` is the exact expected best-of-3 Δ over a fresh draw without replacement from the sampled Δs, floored at 0 when skip is allowed. Rule: **reroll iff `ev_reroll − best_offer_Δ > reserve_cost + 0.5·se(best)`**; `reserve_cost` is 0 unless it is the last reroll, then it is the option value of keeping it (`E[max(0, ev − B)]`, B = best-of-3 of a future page), so the only reroll is not burned on a mediocre page while two or more are spent freely. At most 1 reroll per page (hiro keeps the same cap). With 0 rerolls or the page cap hit only the offers are ranked (no pool rollouts, no extra cost). Returns `{action: take|skip|reroll, pick, best_delta, ev_reroll, reserve_cost, threshold, rerolls_left, pool_size, reason, ranked}`. Not modelled in `sim.rs` (see below).
    - `rating.rs`: exact Legend 評価値 (`eval_legend`, midterm/final curves, rank stat bonuses, grade thresholds).
    - `sim.rs` + `bin/produce_sim.rs`: the offline 18-week produce emulator (masterdata schedule, lessons, exams with rivals, events, 相談 / 特別指導, card/drink picks through the same `pick.rs` calls as live). Battles are played turn by turn with `gk_exam::evaluate` (`Objective::Lesson` / `Mean`, the hidden pile shuffled per decision; lessons `deals · 2` clamped to 16–48 rollouts per decision or `lesson_rollouts`, the midterm and final `exam_rollouts`, default 128). Exams use `ExamSpec::score_mults`, turn types from the 審査基準 weights (`pick::exam_turns`), and rivals scaled by the Challenge P-items' triggers so far (`ChallengeLoadout::rival_mult_after`); Legend lessons give the clear score to the chosen stat and split the rest in thirds over Vo/Da/Vi. Each exam is recorded in `ProduceRunResult.exams` (`ExamTrace`: stats, 体力, deck, drinks, multipliers, turn types, rival multiplier, drawn rivals, pass line, score, rank). `ProduceSimConfig` has `support` (`SupportLoadout`, `SupportLoadout::agitato_live_preset()`), `challenge` (`ChallengeLoadout`), `deals`, `use_battle_utility` (default `true`: `battle_utility_for_week` in every battle and `use_hp_opt` in the schedule; `false` is the baseline). `run_batch` gives CRN-paired seeds: each week reseeds three streams from `(seed, week)`, the world (offers, SP rolls), the loadout's procs (trigger / enchant chances) and decisions (rollout seeds keyed by `(week, decision index)`, battle seeds by week), so two loadouts on one seed see the same world until their decisions differ. Battles use the coupled keyed RNG (`build_keyed_state_with(…, coupled = true)`): the deal follows card identity and the support-upgrade rolls have their own keyed streams, so the same deck deals the same cards whatever the supports. `ProduceSimConfig.producer_level` (default 60, `--plv`) drops cards with `unlock_plv` above it from every offer pool (Skill-card offers). Each run also records `support_events` (week, source, number, deleted cards) and `trigger_fires` (source, text, count of every map trigger that fired). A real support card + memory loadout and the loadout search are `loadout.rs` / `loadout_search.rs` (Produce loadouts below). CLI: see docs/setup.md, Produce emulator and Loadout search.
    - `guard.rs`: `SceneItem`, `GuardPolicy`, `GuardDecision`, `DangerMatch`, `DangerReport`, `GuardAuditEntry`, `classify_danger`, `check_tap`, `ProduceGuard` with `blocked_count`/`block_events`, OCR+NFKC normalization, Home chrome exemption with forbidden Home tap blocking, and verified in-produce `相談`/`特別指導` exemptions.
    - `resolve.rs`: masterdata name resolver (`MasterResolver`, OCR names → masterdata ids; see Master data, OCR names resolve to masterdata).
    - `screen.rs`: pure OCR-box → structured-screen classifier (`inspect_produce_screen`, `classify_produce_screen` across all 18 canonical `ScreenKind` states, with bare Home / `お仕事` sub-screen non-popup guards, `活動支給` center gift-banner target extraction, and `特別指導` hub / 3-option picker / `カスタマイズ確認` / `特別指導終了確認` handling) and parsers (`parse_week_status`, `parse_card_offers`, `parse_drink_offers`, `parse_deck_picker`, `parse_consult_shop` exposing `CustomOptionRow`, `customize_el`, `cancel_el`, `is_custom_picker`, `is_customize_confirm`, `parse_event_choices`, `parse_result_screen`, `extract_bottom_bar_drinks`, `parse_battle_hud`, `find_consult_exit`, `find_supply_gift_target`, `score_overflow_row_text`, backed by `ScreenCatalog` built once inside `PyLibrary`).
  - `gk-py`: PyO3 `cdylib` (`target/release/libgk_py.so`) exposing `PyLibrary` (`Arc`-backed rule maps + `ScreenCatalog`), `PyDistillModel`, `PyExam` (with `battle_utility` getter / `set_battle_utility(dict | None)`, and a `battle_utility=` dict argument on `evaluate`, `beam_evaluate`, `evaluate_spread`, `evaluate_choices`; the dict is `{kind: "lesson"|"linear"|"midterm"|"final", fail_score, hp_weight, drink_weight, clear_bonus}`), `PyProduceMaster`, `PyProduceGuard`, `PyMasterResolver`, `rollout_deck`, `produce_*` (including `produce_marginal_hp_eval` and `produce_battle_utility_for_week`, which returns that dict), `guard_classify_danger`/`guard_check_tap`, and the `screen.rs` classifier/parsers (`inspect_produce_screen`, `parse_*`, `extract_bottom_bar_drinks`, `find_consult_exit`, `find_supply_gift_target`, `score_overflow_row_text`) dynamically loaded by `server/gk/exam/_rust.py` into `search.py`, `produce_master.py`, `produce_pick.py`, `produce_guard.py`, `produce.py`, and `memsets.py` (`cargo build --release -p gk-py`, `cargo test --workspace`). `_rust.py` auto-discovers the distilled rollout policy (`$GK_DATA/models/q_v2.npz` → `~/.cache/gk-research/q_v2.npz` → heuristic fallback; cached in memory with zero per-call disk I/O), controlled by `GK_DISTILL_POLICY` (explicit path or `none`/`0` for heuristic-only) and `GK_DISTILL_PLANS` (default hybrid `アノマリー,センス` for timed search at `budget < 0.5s`, all 3 plans at `budget >= 0.5s`, fixed `max_rollouts`, and greedy rollouts in `produce_pick.py` / `memsets.py`).
- [app.py](../server/gk/gateway/app.py) is the hub, websockets, HTTP API and the built web UI from `web/dist`.
- `web/` is the React console. Its own rules are in [web/AGENTS.md](../web/AGENTS.md).

**Target structure & language boundary:** Runtime logic is converging on a single shared Rust workspace (`crates/` — master rules, battle engine, search, produce advisor, and eventually HUD/ONNX perception via `ort`) bound via PyO3 to desktop Python and UniFFI to an optional thin, read-only Android suggestion overlay (`MediaProjection` + `SYSTEM_ALERT_WINDOW`, no `AccessibilityService`). "Lite" mobile mode is a runtime budget knob, not a second codebase; automated runs stay on Linux/macOS, `web/` stays TypeScript, and Python remains for offline ML training and transitional desktop glue. Keep `server/gk/exam/` (and future produce brain) pure with no imports from `agent/`, `gamehost/` or `gateway/`. See [roadmap.md](roadmap.md) § Architecture & language convergence.

## Wire protocol

The source of truth is [proto.py](../server/gk/proto.py), mirrored in `web/src/lib/proto.ts`.

- **Text** messages are JSON envelopes `{"topic", "seq", "ts", "payload"}`.
- **Binary** (media) messages have a 14-byte header `struct "<BBHHd"` (kind, flags, width, height, capture time), then the payload.
  - kind 1 is JPEG. Kind 2 is an H.264 access unit, Annex B. Kind 3 is one VP9 frame, as IVF carries it. Kind 4 is an HEVC access unit, Annex B. Kind 5 is one Opus packet (48 kHz stereo, 20 ms; width and height 0, always flagged key).
  - flags bit0 marks a keyframe. Bit1 marks a snapshot, a low-rate JPEG kept for `/api/frame.jpg` and never sent to browsers.

| Endpoint | Who | What |
|---|---|---|
| `/ws/bus?role=gamehost` | game host (local only) | status and media out (media prefixed with a `<I` stream id); input, control, `stream-open`/`stream-settings`/`stream-close` and congestion in |
| `/ws/rpc` | browsers, agents | `ping`, `input`, `control`, `action` (`{"run": id, "args"}`, `{"queue_add": id, "args"}`, `{"queue_remove": item_id}`, `{"queue_clear": true}`, or `{"cancel": true, "clear_queue"?: false}`); receives `status`, `scene`, `actions`, `action-run`, `action-queue`, `exam-live` and logs (the latest `actions`, `action-run`, `action-queue` and `exam-live` are replayed on connect) |
| `/ws/media?s=<settings json>` | browsers | One encoder per socket. First a text hello `{"stream": id}`, then media frames (video, and Opus packets while `audio` is on). In: `{"ack": <frame ts>}` per frame received (audio packets too), and `{"settings": {...}}` to change this viewer's stream; `{"settings": {"audio": true}}` turns this viewer's sound on without touching its video. Closed with code 4000 after 20 s without acks |
| `GET /api/frame.jpg` | anyone | latest snapshot |
| `GET /api/status` | anyone | latest game, display and capture status |
| `GET /api/scene` | anyone | latest `scene` from perception |
| `GET /api/actions/queue`, `POST /api/actions/queue`, `DELETE /api/actions/queue/{item_id}`, `DELETE /api/actions/queue` | console, scripts | inspect, enqueue (`{"proc", "args"}`), remove one item, or clear `gk-actions`' in-memory FIFO run queue; mutations forward over the `actions` bus (503 when `gk-actions` is offline) |
| `POST /api/open-url` | `tools/game-bin/xdg-open` (local only) | body is a URL. Browsers receive `{"topic": "open-url", "payload": {"url"}}` and show it as a card over the live view with an Open button |
| `GET /api/exam/live` | live assist view | the latest `exam-live` payload (see Exam live feed), or `{active: false, source: null, …}` before any |
| `GET /api/produce/live` | live assist view | the latest `produce` payload from `produce-play` (see Produce live feed), or `{active: false, status: "idle", run_id: null, …}` before any |
| `GET /api/zukan` | P図鑑 view | the catalogue the `zukan-read-*` actions built, or 404 before the first one. `{"updated": <unix s>, "kinds": {"card", "item", "drink": [{id, name, effects[], tags[], type, unlock, truncated, upgraded, icon, panel, card? , rarity?}]}}` (`card` on skill cards, `rarity` on items and drinks; see Card fields). `type` is the plan type (フリー/センス/ロジック/アノマリー or empty), `unlock` the 解放PLv or null, `tags` limits such as 重複不可 and レッスン中1回, `upgraded` true for 強化 cards |
| `GET /zukan/<path>` | P図鑑 view | the PNGs an entry's `icon` (`icons/<kind>/<n>.png`, ~108 px art) and `panel` (`panels/<kind>/<n>.png`, the game's 512×220 detail panel) name |
| `GET /api/statuses` | console (status chips) | the exam status catalogue `tools/exam/status_icons.py` built, or 404 before its first run: `{"updated", "page", "statuses": {name: {text, icon, icon_from, bad}}}`. `name` is the game's (好調, パラメータ上昇量増加, メタモルフォーゼ（支度）…), `text` the game's explanation as quoted on the wiki `page` (null for hand-labelled icons), `icon` a path under `/status/`, `icon_from` `game` (cropped from the battle's status list) or `wiki`, `bad` true for 低下状態 |
| `GET /status/icons/<file>.png` | console | a status icon the catalogue names (96×96 RGBA) |
| `GET /api/memories` | Memories view | idols with a memory catalogue (`<data>/road/memories/<idol>.json`): `[{idol, file, memories, groups: [{p_idol, plan}], scraped, stage, mtime, ranked_stages}]`. `file` is the name the other routes take; `ranked_stages` the stages with a cached ranking under `road/memsets/`. Read-only (`server/gk/gateway/memweb.py`) |
| `GET /api/memories/<idol>` | Memories view | that catalogue as stored (format: [research/memory-catalogue.md](research/memory-catalogue.md)) plus `mtime` and, per memory, `preview` (the preview panel the scraper kept, `memories/<idol>/preview/<key>.png`, or null; older catalogues have none). A `thumb` whose file is missing reads null. A card whose `custom` is a customisation record (Card customisations) is sent with `custom` as its customised lines and the record under `custom_effects`. 404 for an idol without a catalogue |
| `GET /api/memories/<idol>/rankings?top=30` | Memories view | the set ranker's caches (`road/memsets/<idol>-<stage>-<catalogue mtime>[-rerank\|-chosen\|-reads].json`, written by `memform`), per stage the newest catalogue mtime (the current catalogue's when there is one): `{idol, catalogue_mtime, stages: [{stage, mtime, current, older, files, meta, baseline, finalists, sets, rerank, measured, chosen}]}` or `{stage, …, error}` for a file that does not parse (still being written). `sets` is the top `top` (1–500) ranked sets plus any finalist below them, each `{key, main, subs, plan, power, deck, mults, stats, stamina, pct_source, pct_how, pct_beyond, extrapolated, pct_unresolved, pct_other_stage, missing_pct, greedy, greedy_held_out, race, notes, items, same_battle, rank, deck_vs_baseline}`; `rank` is 0-based in the full ranking. `deck_vs_baseline` `{in, out}` is computed here against the ranking's ステージ総合力 set (the rerank file has no baseline of its own, so its stored diff is useless). `pct_other_stage` is true when a % came from another stage's read (`…@stage N`). `meta` holds the run's settings, `stability`, `bases`, `warnings`, `stage_table` (the ranker's exam config: `{stage, config, how, basis, notes}` or null when the % was fitted) and `total_sets`. `pct_source` is `computed` for a % computed from that config, and `pct_how` says how the config was found (identified / capture / derived). `rerank` `{sets, stability, warnings, finalists}` is the re-rank with the read %, `measured` the preview reads per key, `chosen` `{order, baseline, at}` the order live runs try (the first is formed first). 404 for an idol without a catalogue |
| `GET /api/road/overview` | Road view | aggregated アイドルへの道 progress across all 14 idols (`IDOLS`) and stages 1–27 from `<data>/road/` (`scout/`, `stages/`, `deals/`, `traces/`, `memories/`, `memories.json`, `memsets/`, `current.json`) and optional `<data>/master/road.json` rivals/schedules. Read-only (`server/gk/gateway/roadweb.py`): `{stages, max_score_stages, scout_read, current, master_commit, totals: {idols, unlocked, stars, max_stars, traces, deals}, idols: [{idol, locked, cleared, scout_cleared, best_stage, stars, max_stars, schedule, recommended, memory_count, memory_file, memory_scraped, ranked_stages, traces_count, latest_trace, stages: [{stage, max_score, cleared, pass_status, best_score, best_rank, target_rank1, target_rank3, pass_rank, tries, has_stage_config, has_ranking, turns, mults, latest_trace, recent_traces, deals}]}]}`. `pass_status` is `rank1`, `pass`, `cleared`, `fail` or `unplayed`; OCR idol-name variants fold into canonical names, and tries deduplicate across traces and deals |
| `GET /api/lab/summary` | Lab view | read-only diagnostics summary (`server/gk/gateway/labweb.py`), cached by file mtimes so warm calls stay under ~60 ms: `{master: {pin, loaded, extract_commit, stale, counts: {total, ok, known, diff}, constants: [{name, code, master, field, ok, known, note, status}]}, rules: {cards: {available, total, ok, partial, override, overrides, partials}, items: {available, total, ok, partial, partials}}, gbench: {has_results, sets}, traces: {total, complete, with_final, passed, resumes, misplays, missed_taps, fidelity: {compared, exact, within_1pct, within_5pct, median_abs_err, median_rel_err}, recent}}`. Combines `master_pin.json` + `master_values.check(road)` (35 constants), compiled rule DB coverage, `gbench.sets()` conversion counts and solver vs `hiro` ratios, and lightweight HUD-vs-mirror trace stats |
| `GET /api/host/status` | Host view | strictly read-only host and service diagnostics (`server/gk/gateway/hostweb.py`, all subprocess/FS calls run in `asyncio.to_thread` with `<= 2 s` timeouts and graceful fallbacks): `{ts, hostname, restart_note, systemd: {available, error, units: [{unit, active_state, sub_state, pid, memory_bytes, active_since, uptime_s, restart_safety}]}, adb, disks: [{name, label, path, ok, total_bytes, used_bytes, free_bytes, used_pct, warn_pct, warn, error}], ram: {ok, total_bytes, available_bytes, used_bytes, used_pct, error}, runtime: {python, git: {commit, branch, error}, rust: {loaded, version, so_path, so_mtime, workers, error}, queue_len, layers}, logs}`. Queries `systemctl --user show` for the 8 `gk-*` units (`gk-display`, `gk-compositor`, `gk-gamehost`, `gk-gamehost-adb`, `gk-perception`, `gk-actions`, `gk-gateway`, `gk-game`), `shutil.disk_usage` (`statvfs` only, never `du`) for `/` (warns >= 90%), `/tmp` (warns >= 70%) and `$GK_DATA` (warns >= 90%), `/proc/meminfo`, loaded `gk_py` version/path/mtime, short git SHA/branch, Python version and `hub.last_queue` length. When `hub.last_status` reports `display.backend == "adb"` (or `capture.adb` is present), `adb` contains `{serial, model, android_version, alive, battery_level, temperature_c, charging, screen_on, physical_size, override_size, cutout_top, viewport_rect, video_size, video_packets, decoded_frames, audio_source, frame_socket}` (otherwise `null`). Optional `?unit=<unit>&lines=<1..500>` (default 80, strictly allowlisted to the 8 `gk-*` units; 400 otherwise) appends `logs: {unit, requested_lines, lines, error}` from `journalctl --user -u <unit> -n <lines> --no-pager -o short-iso` |
| `GET /api/produce/runs` | Produce view | lists persisted M4 produce runs from `$GK_DATA/produce/runs/*.json` newest first, skipping dotfiles and malformed JSON (`server/gk/gateway/produceweb.py`): `[{run_id, started, updated, status, scenario, difficulty, idol, plan, dry_run, week, max_weeks, stats: {vo, da, vi}, stamina, max_stamina, p_points, deck_size, drinks, guard_blocks, steps_count, final_rank, final_score}]` |
| `GET /api/produce/runs/{run_id}` | Produce view | returns `{run_id, summary, snapshot, events}` for one run: the full `.json` snapshot plus parsed `.jsonl` event stream (malformed lines skipped; rejects invalid/traversal `run_id` with 400 and missing runs with 404) |
| `GET /api/road/traces`, `GET /api/road/traces/<name>`, `POST /api/road/traces/<name>/replay`, `POST /api/road/traces/<name>/session` | Replays view | the road agent's battle traces and their replay in the engine (see Road trace replays) |
| `GET /road/memories/<path>` | Memories view | memory thumbs and preview panels a catalogue names (`thumb`, `preview` are paths under `/road/`); PNG only, resolved inside `road/memories` (anything else 404). Keys hold `#` and `?`, so clients escape each path segment |

"Local only" means a loopback peer with no `X-Forwarded-For` or `Tailscale-User-Login` header. `tailscale serve` also connects from loopback, so the address alone is not enough.

Input payloads use coordinates normalised to the captured game region (0..1):

- `{"kind": "tap"|"down"|"move"|"up", "x", "y"}`
- `{"kind": "wheel", "dy"}`
- `{"kind": "key", "key": "Escape"}` (X keysym names)

Control actions are:

- `start`, `stop`, `restart`
- `autorestart` with `value`

## Perception and actions

### Scenes

Perception grabs the game every 0.25 s. It reads a frame once the picture has settled and differs from the last frame read. Settled means a mean grey-level change under 1.5 on a 54×96 thumbnail. The home screen's idle animation stays under 1. Screens with a moving 3D idol or effects never get that low (the gacha and contest tabs sit around 2.5), so a change under 5 held for 1.5 s also counts as settled; and a screen that never calms (the contest battle screen, a 3D stage and crowd behind its buttons) is read anyway after 3 s if it differs from the last read. A read that throws is logged (frame in `data/logs/perception-failed.png`) and skipped; an uncaught one used to end the read loop until a restart. It also rereads a still screen every 15 s, because timers and badges change without much movement. A `perceive` message on the bus makes it read the next settled frame regardless. Actions send one after every tap.

OCR is almost all of a read. Text detection runs on every read, at the frame's own size (about 0.3 s). Recognition only runs on crops not seen before, cached by the crop's exact pixels (5000 entries). A read takes its hits out of the cache before adding new lines and trimming it, because the trim could otherwise evict the frame's own hits (a `KeyError`, seen as HTTP 500s from `gk-ocr` once its caches filled). `server/tests/agent/test_ocr_cache.py` covers this without the models: `cd server && uv run --no-project --with pytest -- python -m pytest tests/agent/test_ocr_cache.py -q`. The game redraws labels pixel for pixel, so a known screen reads in about 0.5 s. A new screen takes 1.5–4 s, depending on how busy the CPU is. The game and other apps on the box leave it little.

The Iris Xe was tried for OCR through OpenVINO and was slower (5 s or more). The recognition model takes variable input widths, and the GPU recompiles for each new shape. Each read becomes one `scene` message on the bus: `{"ts", "size", "ms", "by", "elements": [...]}`. `by` is `local` or `remote`. A remote scene also has `ocr_ms` (time on the Mac) and `misses` (crops not in its text cache), and `ms` is the whole round trip.

### Tile names

`gk-perception` names every `tile` element from the P図鑑 catalogue (`gk/agent/catalogue.py`, reloaded when `data/zukan/zukan.json` changes): `text` becomes the entry's name, `ref` is `{kind, id}` and `score` the match. This runs locally after the (possibly remote) read, about 13 ms a tile. Two stages: a 16×16 blurred, per-channel normalised descriptor ranks all ~1,460 icons in one matrix product, then the best 8 are compared at 48×48 by normalised correlation over ±3 px shifts. A dimmed tile (`tile_dimmed`: locked or 強化なし) leaves its middle out of both stages, since the lock or label covers it. A base card and its + version share art, so the orange + badge at the top right picks between them; a locked tile hides it, so a locked + card names as its base card. Below a fine score of 0.6 a tile stays unnamed (2 of 7 locked tiles in one test frame).

Checked on P図鑑 grids, where ids must run consecutively in reading order: `tools/agent/tiles.py [shot]` prints each tile's state, kind, id, score and name. Plain tiles match at 0.99–1.00.

**Icon detector** (`gk/agent/detector.py`). For icons outside a grid, perception also runs a small YOLO model (Ultralytics YOLO11s, exported to OpenVINO, run on the CPU here) that finds skill cards, P items and P drinks anywhere. Detections that no grid tile already covers are added as `tile` elements with `detected` (confidence) and `class`, and named by the catalogue with a lower bar (0.4), since the detector has already said it is an icon. A box shorter than it is wide is an icon whose foot is covered (memory cards cut theirs off), so the matcher compares only the rows in view (`Catalogue.match(tile, visible)`). Without a model file it does nothing. Memory-card icons are drawn on a plain backdrop without their frame, so true matches there score 0.45–0.6, against 0.99 on grids. The name bar is 0.45 for cards and 0.55 for items and drinks, because the small memory-ability icons (not in the catalogue) get detected as items and named wrongly at about 0.48.

Models are compared with `tools/detector/eval.py` and a count of dimmed (locked, 強化なし) tiles found across the real P図鑑 frames, as those are the hard case. A 20-epoch Colab run (same data) tied the 13-epoch Mac model on dimmed tiles (95 of 99 each) and scored a little lower overall (recall 0.92 against 0.99, from missing tiles half under the pills), so the Mac model is in use; both are kept (`data/models/icons-mac13/`, `icons-colab20/`). The first dataset labelled only real tiles the catalogue could name, so locked tiles went in as background; `synth.py` now labels every grid tile (the part in view), and skips frames where the grid finder missed columns.

First model (2026-12-08): YOLO11s, 13 epochs on the Mac (about 11.5 min an epoch at 960 px); synthetic val mAP50-95 0.99. On frames it never saw: all 10 memory-list icons found at 0.97–0.98 confidence, and every labelled P図鑑 tile found. It also boxes tiles half under the P図鑑 panel or pills, which the auto-labels leave out, and one memory-ability icon (confidence threshold 0.5). It runs from a portrait export (768×448 input; letterboxing 540×960 into a square wasted half the work). On this box, with the game busy on the CPU and GPU, that takes about 380 ms on the CPU (960×960 took 1 s; the Iris Xe GPU was no faster), and perception runs it alongside the remote OCR read. Naming is extra: an exception in it is logged and the scene goes out without names. (A cut-off detection once crashed `tile_locked` and stopped all reads until perception was restarted; the lock test now sizes itself to any crop.)

The model is trained on generated frames, so no hand labelling is needed (`tools/detector/synth.py`, see setup.md §9): catalogue icons pasted onto shots that show no catalogue icons, laid out as grids, memory-style cards and scattered icons, and varied the ways the game shows them (locked, 強化なし, pale, cut off, outlined, bracketed), with non-catalogue icons as distractors; plus the real P図鑑 shots, labelled by the grid finder and the matcher. `tools/detector/eval.py` scores a model on hand-labelled frames it never saw (`tools/detector/eval-labels.json`: the memory list) and on the real val frames.

Before the detector, other screens (the memory list shows ~60 px skill-card icons, cut off at the bottom, over photo backgrounds) are not found by `find_tiles`. Tried and failed: edge contours (miss icons that merge with the card's border), the A/M letter bubble as an anchor (too small at that scale, thousands of false peaks), and taking any window that matches the catalogue (arbitrary windows still score 0.6–0.8). The enclosed-by-dark-outline test finds the memory ability icons, which are not in the catalogue, but not the card icons.

### Remote reads

With `GK_OCR_URL` set (from `~/.config/gk/gk.env`), perception still grabs and settles frames itself, but sends each frame to read to `gk-ocr` on the Mac helper. Reads go through `reader.py` (`Reader`), which perception and actions share: remote when set, else (or on failure) a local recogniser behind a lock.

| Endpoint | Does |
|---|---|
| `POST /recognise` | Body: one frame as PNG. Returns `{"ms", "size", "misses", "elements"}`, elements as in a scene. A pool of `GK_OCR_WORKERS` recognisers (2 on the Mac) reads in parallel, each with its own text cache on the Mac |
| `GET /health` | `{"ok": true, "engine", "workers"}` |

A failed or slower-than-8 s remote read is redone locally, and perception stays local for 60 s. The local recogniser only loads on the first local read, so with a working Mac this box never loads the OCR models.

Every element has a `kind`, a `box` normalised to the frame (x, y, w, h) and usually `text`. The kinds come from generic cues, never per-screen templates:

| Kind | Found by |
|---|---|
| `text` | OCR. PP-OCRv5 mobile through RapidOCR on OpenVINO (CPU), Chinese model, which reads the game's Japanese well |
| `timer` | text that looks like `3:11:26` |
| `button` | the flat-filled shape around a text line, or a closed outline around it (white pills on white cards). `state` is `primary` (bright saturated face), `dim` (a used-up primary, or grey) or `secondary` |
| `icon` | a round shape (Hough circle) right above a short label, or a match against `refs/` (home, back) |
| `badge` | a small saturated red disc. The nearest button, icon or text within 30 px gets `badge: true` |
| `dialog` | a wide flat white panel right under a saturated header band. `text` is the header title |
| `tile` | square tiles in a grid (P図鑑 cards and items, any inventory). See below |

Labels close together on one button merge, e.g. "× 閉じる". Labels far apart side by side (gap over 0.9 × text height) split the button into one per label: a segmented control such as スキルカード ✦ Pアイテム ✦ Pドリンク becomes three buttons, and separator glyphs (+ ✦ ・ |) are dropped. OCR confuses a few kanji and returns Chinese forms (费 値 增 强 for 費 値 増 強 …) and 夕 for タ; `scene.fix_ocr` undoes those, `scene.norm` also folds width for matching. `View.find` prefers an exact reading over an OCR-tolerant one, so 強化 does not match 強化なし.

**Tiles** (`vision.find_tiles`): squares set off from the light background by their frame (a "not background" mask, outer contours, aspect 0.85–1.18, 12–30% of the frame width). One square is not a grid. Columns are clusters of squares, a row needs two squares (or one in a known column one pitch from an accepted row), and the grid is completed: gaps between evenly spaced columns and rows get cells. `state` is `selected` when the game's orange selection bracket (hue 11–17; gold card frames are 19–24) rings it, and `inferred` for a completed cell that was not seen as a square (selected, mid-bounce, shimmering, or under an overlay). `find_tiles(f, cols)` takes columns already known from an earlier frame. Helpers: `selection_score`/`find_selected` (find the bracket in a column without needing the grid), `tile_locked` (the white lock glyph, matched as a white-pixel mask against `refs/tile/lock.png`, scaled to the tile: item tiles are 96 px, cards 108), `tile_dimmed` (locked, or the art darkened by an overlay such as 強化なし: centre brightness under 155, where plain tiles are 170 and up), `scroll_shift` (did the content move by 0 or by an expected amount, by strips matched in voting slices).

`tools/agent/recognise.py [shots…|live]` prints the elements and writes boxed copies to `data/shots/boxed/`. `tools/agent/gk.py` grabs shots, taps by pixel and cuts new `refs/` icons. Shots live in `data/shots/`.

### Actions

There is no autonomous agent yet. `gk-actions` runs named procedures when the console asks:

| Id | Does |
|---|---|
| `daily` | the four below in turn |
| `fee` | collects 活動費 unless it reads 0% (the game ignores the tap then), and reports the amount |
| `presents`, `missions` | opens the screen from home, claims everything, goes home |
| `work` | collects finished お仕事 and sends every free slot out again (see お仕事 below), goes home |
| `home` | closes dialogs and taps home or back until the home screen shows |
| `contest` | fights コンテスト battles with every stage skipped (see Contest below). Parameters: `opponent` 1–3 (rank by 総合力合計, 1 strongest; default 3, the weakest), `fights` 1–5 or `all` (default `all`) |
| `zukan-card`, `zukan-item`, `zukan-drink` | scrape one P図鑑 tab into `data/zukan-raw/` (see P図鑑 below) |
| `zukan-read-card`, `zukan-read-item`, `zukan-read-drink` | OCR that kind's latest scrape and publish it into the catalogue the gateway serves |
| `produce-scout` | read-only inspection of the current produce screen (`classify_produce_screen`, `ProduceGuard`, HUD/offer parsers, `produce_pick` recommendation); zero taps. Parameters: `deals` (8/16/32, default 16), `plan` (センス/ロジック/アノマリー) |
| `produce-play` | guarded state-machine loop driving **定期公演『初』 レジェンド** (`scenario=初`, `difficulty=legend`, skipping Regular/Pro/Master), delegating battles to `road.play_battle`, gating every tap through `ProduceGuard` (hard-aborting on `GuardBlocked`) and persisting structured `.json` + `.jsonl` run logs to `$GK_DATA/produce/runs/`. Parameters: `dry_run` (`1` default = zero clicks, logs planned taps; `0` = guarded live taps), `scenario` (`初`), `difficulty` (`legend`), `idol`, `plan` (blank = auto from idol or センス; `センス`/`ロジック`/`アノマリー`), `max_steps` (default `200`), `deals` (default `16`), `think` (default `1`), `target_preset` (default `20`, the only formation it edits), `loadout` (`auto` = `$GK_DATA/produce/loadout.json`, the loadout search's report; a path; or `keep` to keep preset 20 as it is; see Slot 20 writer) |
| `inventory-supports`, `inventory-memories`, `inventory` | read-only scrape of every owned support card / memory (or both) into `$GK_DATA/inventory/supports.json` / `memories.json` (see Inventory scrape below). Parameters: `limit` (0 = all; a limited run writes `*.partial.json`), `start` (memories: resume at this list position, keeping the earlier entries of `memories.json`) |

A procedure acts only on recognised elements. After each tap it asks perception for a read and waits for a scene taken at least 0.6 s after the tap. A step that does not see what it expects within 12 s fails the run with what it saw.

- **Claiming** taps primary buttons whose text is a claim word (`一括受取` first, then `受取`, `受け取る`), each at most once per tab. Then it taps tabs with a badge. It closes result dialogs in between.
- **Dialogs** close with `閉じる`, or `OK` when there is no `キャンセル`. Any other dialog fails the run.
- **Going home** taps the `home` icon, else the ホーム tab of the bottom bar (the tab screens have no home icon), else `back`, else `close`. Two fallbacks by position: an overlay with a round white × at the bottom centre (the event list; found by its white disc with dark strokes) gets that ×, and a sub-screen whose nav pill is restyled (event pages, white on colour, so the icon goes unmatched) gets the pill's home spot at bottom left, if the ≡ menu icon is seen. A scene with nothing readable is a transition or the home screen with its UI hidden. After one wait, it taps empty space near the top to bring the UI back.
- A run needs the game running. It refuses to start otherwise. It fails at once if the game stops or restarts (new pid) mid-run. The gateway forwards the game host's `status` to both `gk-actions` and `gk-perception`, and sends the last one when either connects, so both track game state and live `capture.region` updates immediately.
- Claim words act as the allowlist. Buttons like 中止 or 短縮 on the お仕事 screen are never tapped. Automated produce taps are gated through `gk/agent/produce_guard.py` (`classify_danger` / `check_tap` raising `GuardBlocked` with matched text, category, reason and audit record on jewel/石 spend, AP回復/APドリンク, non-相談 shop/real-money purchases, ガシャ, メモリー削除/変換, or blind confirms on unexpected/caution popups; only verified in-produce 相談 spending with Pポイント is allowed). `Actions._execute` catches `GuardBlocked` alongside `Failed` so a vetoed tap fails the run cleanly with the error logged.
- **Produce (`gk/agent/produce.py`).** Thin desktop tap-planning & state-machine loop targeting **定期公演『初』 レジェンド (LEGEND)** exclusively (18 weeks, midterm week 10, Vo/Da/Vi cap 3000, レジェンドレッスン / 特別指導; Regular / Pro / Master are never selected). Pure screen classification (`inspect_produce_screen`, 18 canonical states) and OCR-box parsing (`parse_week_status`, `parse_card_offers`, `parse_drink_offers`, `parse_deck_picker`, `parse_consult_shop`, `parse_event_choices`, `parse_result_screen`, `extract_bottom_bar_drinks`, `parse_battle_hud`) all run in portable Rust (`crates/gk-produce/src/screen.rs`, exposed via `gk_py`) with `ScreenCatalog` fuzzy-matching against compiled master `cards.json` / `drinks.json` / `items.json`. Active battles hand off via `_run_battle_handoff` to `road.play_battle(..., drinks, is_lesson, clear_score, perfect_score, objective, guard, drink_coords)`: when the Rust search selects a P-drink (`a <= sim.DRINK_BASE`, formatted as `drink:<name>` in logs, traces, and `LiveFeed`), `play_battle` taps the drink slot (`PRODUCE_DRINK_SLOTS` / `drink_coords`), confirms `使う` through `ProduceGuard`, and applies `m.play_drink(slot)` without advancing the turn; `battle_spec["battle_utility"]` carries the week's `BattleUtility` dict (`produce._battle_utility_for` → `produce_pick.battle_utility_for_week`, with `fail_score` = the Midterm's `pass_target_score` and `rests_left` from `ProduceState.rest_weeks`, the weeks a 休む tile was confirmed, persisted in the run JSON, against masterdata `scenario.max_refresh_count`, 4 in Legend), and `play_battle` attaches it to the mirror state with `sim.set_battle_utility` after any resume (logged as `battle utility <kind>: hp …/HP, drink …, clear +…`), so every search of that battle uses it; lesson mode uses `objective="lesson"`, detects early-exit completion screens (`PERFECT`, `CLEAR`, `合格`, `レッスン終了`, `試験終了`, `獲得パラメータ`) via `lesson_over` / `battle_over`, and syncs remaining `drinks`, `stamina`, `deck`, and `items` back into `ProduceState`. `produce-scout` is read-only; `produce-play` defaults to `dry_run=1` (zero clicks, stops cleanly if the scene does not change) and writes structured run snapshots (`.json`) and step streams (`.jsonl`) to `$GK_DATA/produce/runs/`.

**お仕事** (seen by hand on 2026-12-07, shots `data/shots/work*.png`). Opening it from home with jobs finished shows, per finished job, a 「お仕事完了」 dialog (job and level, hours, idol, fans gained, 獲得報酬) whose only button is a primary **完了**. 完了 plays a short idol scene (a few seconds; the header reads お仕事, nothing else is readable), then the next dialog or the slot screen. The screen has two slots, ミニライブ and ライブ配信, each Lv-tagged. A free slot reads お仕事を選択 above a big + (the + is about 0.05 of the height below the words). A running one shows the idol, お仕事中, a timer (`03:59:56`), **中止** (secondary) and **短縮** (primary; never tap). Filling a slot: + → idol picker (preselects the idol used last, and shows 好調：大成功確定 when that idol's mood is good; busy idols carry an お仕事中 tag) → **選択する** → duration picker (4/8/12 時間, 4 preselected) → **決定する** → 「お仕事開始確認」 sheet (not read as a dialog) with キャンセル and **開始する** → a short idol scene → the slot screen. The `work` procedure follows this with the preselections. It matches 完了, お仕事を選択 and お仕事中 exactly, since the お仕事 header alone passes for お仕事中 under OCR tolerance. Perception reads the light-blue 報酬 labels as primary buttons; nothing taps them.

**Parameters.** A procedure may declare `params` (`Param(name, label, default, choices, options, many)`). The run message carries them as `{"run": id, "args": {name: value}}`. A missing value, or one outside `choices` when it has any, falls back to the default. `options` is a function of the data dir that suggests values, and the server does not enforce them. `many` marks a comma separated list. The `actions` catalogue lists each procedure's `params` as `{name, label, default, choices, options, many}`, with `options` read from the data dir at each publish. `action-run` echoes the `args` used. `gk-actions` republishes the catalogue after every run, so options a run scraped (the idol list) reach the console. `tools/agent/run.py <id> name=value …` passes them.

- **Idol options.** The `idol` params (`road-clear`, `road-memories`, `road-memories-check`) and `road-scout`'s `idols` (`many`) take their `options` from `road.known_idols`. It lists the unlocked idols on `road/scout/list.json` first, in the game's order. That file is written by `road-scout`. Then it adds other names from the file names in `road/stages`, `road/memories` and `road/traces`, without the `-<stage>` or `-<stage>-<time>` suffix. Names are NFKC-normalised (`scene.norm`). A name within OCR distance (ratio ≥ 0.75) of a listed name, such as 永渡香名江, counts as that idol. With no data there are no options, and the console shows a text box.
- **Stage choices.** Stage params have the fixed `choices` 1–27 (`road.STAGES`, the stages per idol in master `road.json`). They are `road-clear`'s `upto`, and `stage` on `road-clear` and `road-scout`. `stage` also has a blank choice for "the current one".

**Contest** (`gk/agent/contest.py`, mapped by hand on 2026-12-08, shots under `data/shots/screens/`). Home → the コンテスト tab (bottom bar) → its コンテスト button → the contest screen: grade, rank and rate Pt, attempts as N/5 top right (OCR often reads the slash as 1: `.315`), and three opponent cards, each with its 総合力合計 and the rate Pt a win gives. With no attempts left it offers no opponents. Opponents are ranked by 総合力合計 (OCR sometimes runs the name into the number, so it is searched for, not matched). Tapping one opens the match screen (both units per stage, 挑戦開始 "1消費"), then the battle screen: コンテスト準備中… for a few seconds, then 全対戦スキップ (a checkbox, kept from the last contest), スキップ and 対戦開始. The procedure checks the box is ticked by its orange (over 30% ticked, under 5% not; ticks it only when clearly not) and taps **スキップ**, which with the box ticked resolves every stage. **対戦開始 is never tapped**: it plays the stage live (a long animated lesson-style battle). Then WIN/LOSE bars per stage (TAP), the stage summary with 次へ, the rewards (rank, rate Pt, medals, fans) with 終了, sometimes a レート報酬 dialog, and the contest screen with three new opponents. OCR misses 次へ over the animated idol, so the loop also finds the wide orange button at the bottom by colour (never while 対戦開始 is on screen). Tapping speeds the animations up; the loop taps the top edge for that. A battle cut off by a cancelled run or the daily reset resumes when the contest is opened again (and returns to home after 終了); the procedure finishes it first and counts it. One battle takes about 50 s. The overall result is the big WIN/LOSE banner at the top centre; the small ones at the edges are per stage. First full run (2026-12-08): 5 attempts, 4 WIN, rank 1,848 → 859.

**Daily reset.** At 05:00 a 「日付変更 / 日付が変わりました。」 popup with only タイトルへ interrupts whatever is on screen (it is not read as a dialog element). The 「通信エラー / 別の端末でログインされたか…」 popup (the user played the same account elsewhere) also has only タイトルへ and is handled the same way. `close_dialog` taps タイトルへ (otherwise 閉じる, OK when nothing can be cancelled, else キャンセル / いいえ, which backs out of a confirm left open such as リセット確認); `home()` then taps through the title screen (タップで表示), the login bonus (ログインボーナス, several taps) and campaign bonuses (a 開催期間 banner such as 学マス水曜日's ジュエル) to home. Those two are matched as exact substrings: OCR-tolerant matching took イベントボーナス on the produce confirm screen for ログインボーナス.

Bus messages from `gk-actions`, all forwarded to browsers and cached by the gateway for new consoles:

- `actions` is `{procedures: [{id, label, hint, params}]}`. `hint` is a status read off the last home screen, such as `12%` for the fee or the お仕事 timer.
- `action-run` is `{id, proc, label, state, started, steps: [{ts, text, kind}], point?, args}` on every step. `state` is `running`, `done`, `failed` or `cancelled`. Step `kind` is `info`, `tap`, `done`, `warn` or `error`; the console reads any other kind as `info`. `point` is the next tap, while running.
- `action-queue` is `{items: [{id, proc, label, args, queued_at}]}`: `gk-actions`' in-memory FIFO queue of pending runs (cleared on restart; reset to `[]` if `gk-actions` disconnects). `queue_add` starts immediately when idle or enqueues when a run is active; finishing a run auto-advances to the next queued item while the game is running. `cancel` defaults to `clear_queue: false` (keeps pending items and advances to the next queued job); pass `clear_queue: true` to clear the queue and stop. Game stops/restarts (`r.abort`) abort the active run without draining the queue.
- Every envelope is strict JSON: NaN and ±inf go out as null (`proto.envelope`), since a browser drops a message with bare NaN.
- `exam-live` is a real battle's assist feed, sent at its start, as soon as each screen read synced the mirror (new hand; `recommend` null while the search runs), after each decision, right after each play that landed (the mirror's state after it), and at its end (see Exam live feed). So the console's view moves with the agent's own actions instead of trailing them by a search.
- Its taps are `input` with `source: "action"`.

`tools/agent/run.py <id>` runs a procedure through the gateway and prints its steps (it ignores the run the gateway replays on connect, which may be a stale one left "running" by a restart). `tools/agent/screens.py tap X Y NAME` maps screens by hand: it taps, waits for the screen to settle (and for any NOW LOADING to pass), and keeps the frame and perception's scene as `data/shots/screens/NAME.png` and `.json`, printing the buttons and texts; `screens.py sheet` builds a contact sheet.

**Grabbing.** `Grabber` serialises its X requests with a lock: python-xlib's connection is not thread-safe, and overlapping grabs from executor threads once deadlocked the actions service mid-battle (every later grab blocked forever). `Run.frame` also gives up after 5 s and fails the run. Window-region tracking: `gk-gamehost` sends `status` (with `capture.region`) immediately on every window move/resize and every 2 s heartbeat, and the gateway forwards it to both `gk-actions` and `gk-perception`; both apply `capture.region` straight to their `Grabber` (`apply_status`), and `Grabber.grab` also falls back to `/api/status` after `REGION_TTL` (5 s) if no bus push arrived. Previously `gk-actions` only cleared `Grabber.region` when a new `Run` started and ignored `capture.region` on `status` messages, so a transient resize right after a run started (e.g. `542×962` → `540×960`) left `Run.frame()` and `Run.poke()` pinned to the stale crop for the entire run while `/api/frame.jpg` had already switched.

**Fast path.** Bulk procedures don't wait on perception for every tap. `Run.frame(part)` grabs the game (or a part of it) straight from X: about 9 ms whole, 1.5 ms for a 512×220 panel. `Run.poke(x, y, kind, **extra)` sends one input at once (no step, no ring delay); taps can carry `hold` (seconds, 0.02–0.5; the game host's default is 60 ms). `Run.wheel` scrolls by notches. `Run.still(region, hold, moved_from)` waits until a region stops changing, optionally after it first differs from an earlier grab. `Run.scene` waits until 0.6 s after the last tap before asking perception for a read, so the first scene it gets is already usable.

**`Run.sweep_grid(visit)`** calls `visit(tile)` once for every tile of a scrolling grid, top to bottom. It finds tiles with `find_tiles` on raw frames, scrolls to the top (wheel), visits what is new, then scrolls the last visited tile (the selected one) up to the top row that is wholly in view. The selection bracket is unique on screen, so where it went is the exact scroll distance; look-alike locked tiles cannot fool it the way image matching can. A reading is snapped to whole wheel notches (40 px each; the game drops some notches sent too fast), except at the list's end where the scroll stops short. Without a bracket to follow it falls back to `scroll_shift`, and if that fails it re-anchors (forgets positions and revisits what is on screen: a repeat is cheaper than a gap). It never taps a `selected` tile (tapping the selected P図鑑 tile opens its art); it passes it to `on_selected(tile)` in its place in the order instead, so the tile selected on arrival is not lost or put out of order. Nor does it tap any tile in the bottom visible row until the list's end (the filter and sort pills and toggles cover parts of it, and taps there landed on the previous card: it lost about one tile in fifty, always in the right-hand columns). That row comes up with the next scroll; once a scroll no longer moves, the sweep visits what is left on screen, bottom row included, and then stops. A sweep writes `data/logs/sweep-trace.json` (every visit at its position down the list) and the last scroll's frames (`sweep-end-*.png`) for checking.

### P図鑑

P図鑑 is opened from home through the ≡ menu (`refs/menu.png`) and its P図鑑 icon. Its tabs are スキルカード, Pアイテム and Pドリンク; a tab switch is confirmed by the 所持数 `owned/total` total changing. The skill card grid holds 464 tiles (116 rows of 4; 所持数 says 477), items about 530, drinks 28.

A scrape (`zukan.scrape_tab`) sweeps the grid and confirms every tap by identity, not timing: after a tap it waits until the panel's text area (right of x 125 in the panel) differs from the last kept panel's in more than 40 strongly changed grey pixels, then until it has held for 50 ms while still differing, and keeps it at once. Only unsaturated pixels count: the inline effect icons in the text shimmer (a few hundred pixels change between two grabs of one panel), and the icon on the left changes as its art fades in. With those counted, the old panel passed for the new one whenever the redraw was slow (mostly the first tile after a scroll), and about 36 cards a pass were lost. A tap with no new text within 0.35 s is sent again (0.6 s), then counted as a miss and the whole frame saved to `data/logs/zukan-miss-<pass>-<n>.png`. The pass's step line reports how many tiles needed the second tap; on 2026-12-08 none did. Misses at the list's end are the empty cells after the last entry (6 on items) and are expected. An earlier design pipelined on timing (tap the next tile as soon as the panel started redrawing or the bracket moved, keep the last grab before the next panel). It ran at about 0.15 s per tile, but kept a stale panel (the previous card's) for about one tile in ten, and so lost those cards. Taps hold 30 ms. A panel with a もっとみる link (`refs/more.png`) is cut short; the scrape taps it, grabs the full-text sheet between its "…詳細" title and its 閉じる button, and closes it.

Images: a panel's art texture loads after its text, so most panel icons are still a pale placeholder when the text is kept. Plain tiles keep the grid tile's own image (`<n>-tile.png`, ~108 px, always loaded). Dimmed tiles (`tile_dimmed`: locked, or 強化なし in the card2 pass) have no usable grid image, so for those the scrape waits for the panel art to load and keeps the panel icon: the texture fades in from a washed-out placeholder, so it waits for the art to change and then hold still for 0.12 s; art already cached never changes and is let go at 0.6 s (1.5 s cap). Each pass logs those waits to `data/logs/zukan-art-<pass>.json` (`[s to first change or null, s kept at, change]`). Panels are numbered in grid order; the tile selected on arrival comes through `on_selected`.

`tools/agent/zukan_check.py [pass …]` checks a scrape: it compares each kept grid tile with its panel's icon (shift-tolerant, blurred colour). A panel kept against the wrong tile scores under ~0.3; art that had not loaded scores low-ish too. It also flags two panels in a row with the same text (by `zukan.other`, the scrape's own test), and writes the 24 lowest pairs to `data/logs/zukan-check.png`.

Layout. Scrapes write `data/zukan-raw/<pass>/` (passes `card` with 強化 unticked and `card2` with it ticked, set by `Run.set_toggle`, which reads the orange checkbox, and checked again before the pass starts: a wrong state fails the scrape; then `item`, `drink`): `<n>.png` panels, `<n>-tile.png`, `<n>-more.png`. A pass is built in `.<pass>.next` and swapped in when complete. A read (`zukan-read-<kind>`) OCRs that kind's panels four at a time (the Mac's `gk-ocr` pool) and parses each into `{name, effects[], tags[], type, unlock, truncated}`: name is the top line right of the icon, effect lines start after a ✦ bullet and wrapped lines (starting at the column edge) are joined, purple tag lines (重複不可, レッスン中N回, 試験中N回) go to `tags`, the plan type is snapped to フリー/センス/ロジック/アノマリー, and a full-text sheet replaces cut-short effects. Repeats are dropped (`zukan.repeat`): a skill card repeats by name, since the 強化 pass shows cards that have no upgrade again under 強化なし; items and drinks can share a name (ポーチ(赤) has several), so those repeat only with near-identical effect text (90% similar, ignoring symbols). Inline effect icons that OCR reads as a lone glyph between spaces (■ □ 口 ? ` emoji …) are removed from the text. It builds that kind's `icons/<kind>/` and `panels/<kind>/` beside `data/zukan/` (which the gateway serves), swaps each in with two renames, then replaces the kind's entries in `zukan.json` through a temp file. Scrape and read are separate so a parser change only needs a read, and one kind can be redone alone.

**Card fields** (`cards.py`, under each card entry's `card` key; items and drinks get `rarity` only). They come from the icon in the panel and the parsed text, never per-card data:

| Field | From |
|---|---|
| `rarity` | the frame colour on the icon's right edge below the 元気 shield (no badge or "+" sits there): beige `N`, light blue `R`, gold `SR`, bright rainbow `SSR`, a purple tier on the top cards (トップクオリティ, スーパーノヴァ…) called `legend` here, dark stripes `trouble` |
| `card_type` | the letter at the bottom centre, matched as grey strokes against `refs/card/{A,M,T}.png`: `active`, `mental`, `trouble` |
| `plan` | the panel's plan line (フリー/センス/ロジック/アノマリー) |
| `upgraded` | the name ends in `+` |
| `cost` | `{kind, value, resource?}`. `kind` is the badge colour with most pixels: green heart `stamina`, red heart `stamina_direct`, blue diamond `resource`. `value` is read digit by digit against `refs/card/digit-N.png`. A resource cost also names it from the first effect (`やる気消費2` → `resource: "やる気", value: 2`); the badge value wins when it was read, and a number running into the next line (`集中消費23ターン目以降`) loses its last digit |
| `parameter`, `times` | the first `パラメータ+N` effect, `(N回)` repeats |
| `genki` | the first `元気+N` effect |
| `once_per_lesson`, `unique` | the tags レッスン中1回 and 重複不可 |
| `customizable` | the panel has a カスタマイズ確認 button |
| `unlock_plv` | the 解放PLv number |

`tools/agent/digits.py` builds the digit templates: it OCRs every heart badge as white-on-black, keeps clean `-N` readings and averages each digit's glyphs. Rerun it if a game update changes the font. No card costs 9, so there is no `digit-9.png`.

### Inventory scrape

`gk/agent/inventory.py` (procedures `inventory-supports`, `inventory-memories`, `inventory`; `tools/agent/run.py inventory-supports` etc.) reads the player's whole support-card and memory inventory off the アイドル tab, read-only. Mapped by hand on the Android host (540×960) on 2026-12-12. It refuses to start while a `produce*` run is queued.

**Screens.** Home → the bottom bar's アイドル tab → サポートカード, or メモリー (a 「メモリー一覧」 menu: メモリー / 選抜試験メモリー; the left card at (118, 478) is the regular list).
- *Support list*: a 3-column grid of tiles (152×86 px, row pitch 91) under a header that shows the **selected** card: name (top right), plan line (FREE プラン制限なし / センス限定 / ロジック限定 / アノマリー限定), rarity and `Lv n/cap`, the 4 limit-break marks. Tapping a tile only selects it. Its 詳細を見る page has Lv強化 and 上限解放 and is never opened. Sorted by the player's sort (Lv when mapped). Overlays: サポートボーナス (y ≈ 690–715), サポート変換 and the filter/sort pills (y ≈ 740–770); clear band y 342–738.
- *Memory list*: same grid (clear band y 360–644, under it the プロデュース/ステージ pills and the idol filter row ALL + faces at y ≈ 733), 所持数 `n/1,000` above it, 選抜試験 / 詳細を見る / メモリー変換 below. Each tile shows the rank badge (SSS, SS+, S+ …; some carry a 開 mark) at its top left. 詳細を見る opens the selected memory's page; its back button returns to the list at the same scroll position and selection.
- *Memory page*: a fixed header (art with the rank and the padlock at top right (465–507, 118–162), メモリー合成 / プロデュース振り返り / メモリー変換 pills, the idol card title above the idol's name, プロデュース履歴) over a scrolling body (y ≈ 515–880) with two tabs. プロデュース (opens first): 獲得可能スキルカード (the memory's produce card, its 「〜のみ」 plan line) and アビリティ (one row per ability, one or two lines). ステージ: stage power (big number), Vo / Da / Vi / 体力 under their labels (each with a grade badge B+ … SS to its left that OCR sometimes runs into the number: 「CC+2510」), the P アイテム icons (no names), and the スキルカード grid (icons 103 px, 4 a row, the name printed under each, a blue customisation-count badge at the top right of customised cards). Some memories' pages carry a badge under プロデュース履歴 (「あさり先生のプロデュースゼミ」): the tabs then sit ~18 px lower and the ステージ tab is greyed out and does not open; those records get `stage_available: false` and null `stats`, `cards`, `items` (memory #19 of the 2026-12-12 run).

**Flow.** Supports: tap every tile once, read the header (up to 4 reads while a phone notification covers the top or Lv is unread; then an enlarged crop of the Lv line is OCR'd alone). Memories: switch the idol filter to ALL if a face was ringed (put back at the end), then per tile: select, 詳細を見る, read the プロデュース tab and keep the page frame (rank badge, padlock), scroll it to the end (10 wheel notches) and read again, tap the ステージ tab (found by OCR in the tab row, not an ability line that scrolled behind it), read (6 s; no stage heading means the tab is disabled), scroll to the end and read again, keep the stage frame (card badges), back. A read that times out leaves the scene and frame in `inventory/raw/failed-read.{json,png}`. About 1.5 s a support card and 15–17 s a memory.

**Sweeping a list** (`Scraper.sweep`). Tiles are found on raw frames (`full_tiles`): in each of the three fixed columns (x 37–189, 194–346, 351–503 on both lists; `ListGeom.cols`), a run of rows whose middle is not the white list background, 70–100 px tall, with white just above and below inside the clear band, so only whole tiles count; two short runs that together make one tile's height are joined (a near-white row across a tile's art). The first version found the columns from white gutters, which failed on frames where a column's tiles had white art: it lost 4 of 99 support cards and 5 of 177 memories (2026-12-12). Each tile is keyed by its content position (column, screen y + offset). The list scrolls by a slow 180 px drag held 0.4 s before release (no fling): it moves 172–173 px (touch slop), two rows, less than the band, so every row is seen whole. The ADB wheel is not usable on these lists: 5 notches (200 px) moved the support list ~430 px. The shift is measured by matching horizontal strips of the frame before in the frame after (`measure_shift`, TM_CCOEFF_NORMED > 0.9, the median of the agreeing strips), then the offset is re-snapped to tiles already visited (median residual) so it cannot drift. Two scrolls in a row that do not move end the sweep; a shift that cannot be measured fails it (`lost track of the list`).

**Safety.** Every tap goes through `ProduceGuard.check_tap` on the scene it was planned from (`GuardBlocked` fails the run) and a local never-tap list (`FORBIDDEN_TAPS`: 強化, 上限解放, 限界突破, 変換, 合成, 売却, 削除, ロック, 解除, 一括, 購入, 交換, 決定, はい, OK, 開始, 編成, 保存, 使用, 受取 …). Every scene read is classified too: a dangerous screen or an unexpected dialog seen three reads in a row (1 s apart; a fade can read as a dialog once) fails the run without tapping. These screens permanently show entry buttons the guard rightly reads as destructive and the bottom bar's ガシャ label on the アイドル tab with its menu open; `mask_chrome` drops exactly those elements from the guard's view (an element carrying 変換 / 合成 / ガシャ whose centre lies in its rectangle, px: メモリー変換 on the memory list x 380–530 y 795–850, サポート変換 on the support list x 15–165 y 730–785, the memory page's pill row y 325–395 (the pills shift left when a memory has no メモリー合成, and the icon finder sometimes boxes the 変換 pill as an icon ~26 px higher), ガシャ x 410–510 y 815–885), and only when no dialog is open. The same words anywhere else still trip the guard. Going home uses the bottom bar's ホーム tab or, on this scrape's sub-screens only (back icon, 詳細を見る or 履歴 visible), the nav pill's home button at (60, 912): on home that spot is the お知らせ button. An お知らせ dialog met on the way home is closed with 閉じる.

**Resolution** (`resolve_support`, `resolve_memory`; every name a query, `gk.exam.resolve`, OCR-names section above):
- Support: the header name → `support` (no rarity constraint: OCR drops an S of SSR, so the read rarity is only a cross-check, `ocr.rarity_matches`). `limit_break` = the index of the read cap in the card's master `level_caps` (`ocr.cap_matches` false when the cap is not one of them). `Lv` OCR: the slash comes back as / V I l | 7, the 「Lv」 may split off or drop (`parse_level`, `parse_level_bare`). `type`, `plan`, `rarity` come from the master entry. The list is read in its sort order; when that is Lv descending (≥ 90% of neighbour pairs agree), `check_levels_by_sort` checks each level against the median of the 3 known levels on either side: a level the neighbours pin (equal on both sides) takes it (`ocr.level_from: "sort"`, `ocr.level_read` keeps the OCR), any other contradiction becomes null. On 2026-12-12 it fixed 4 of 99 (「Lv40/40」 read 10/40, 1/30 read 13, 1 read 11, one unread).
- Memory: the idol as `<name>【<card title>】` → `idol` (the master `full_name`; the name alone snaps to the wrong card); `plan` from that idol card (else the produce card's 「〜のみ」 line). Abilities: lines starting at x 110–152 px (the produce card's name and lines start further right) below アビリティ are grouped (none from a read where 獲得可能 shows but アビリティ does not) (a line within 40 px under the previous continues it); a group touching the visible top or the nav bar is `cut` and taken from the other read instead; each snaps to `memory_ability` and repeats are dropped by id. `level` is the strength tier (1–3, the `-0N-` of the ability id, i.e. R / SR / SSR of the value shown). Cards: per grid slot (row, column counted from the スキルカード heading, so the two reads merge), the printed label (a line OCR ran over several cards is split after each `+`; the icon finder sometimes reports a label as an icon caption) and perception's catalogue name of the icon are both resolved as `card` under the memory's plan and the better one kept; `upgraded` from the label's `+` (else the red + on the icon); `custom` = the number on the blue badge (OCR of the enlarged badge; `true` when present but unread, 0 when absent). Which options were applied is **not read yet**: it needs the card's customised text (a tap on the card) matched with `customs.detect` against `customs.json`; the loadout search treats a number or `true` as not customised. The memory's produce card (獲得可能スキルカード, read off the プロデュース tab) leads `cards` with `produce: true` (`upgraded` from its name's `+`, `custom` null); the memory's `phase` is `EndAuditionMid` when the tab says 「中間試験/1次オーディション後に獲得」, `ProduceStart` for 「開始時に獲得」. `upgraded` of the other cards comes from the red + on the icon first (0.07–0.09 of the box when there, 0 when not), the label's `+` only when no stage frame; a label that is a badge number (「9」) is ignored. Abilities: the button finder sometimes boxes a whole one-line ability (x < 80, wider than 300 px) and returns its text, and two-line texts can come back second line first (re-ordered at the 【…】); pieces of one visual line split by an inline status icon (「…の確率」「で」「元気+4」) are joined in x order; a row ending mid-sentence or shorter than 8 characters (a lone second line) is treated as cut; the end read is the list's tail and the top read adds only the rows above the tail's first row (`merge_ability_reads`). Items: the catalogue names of the P アイテム icons → `item`, confidence capped by the icon match score. `rank` and `locked` match the page's rank badge crop (x 20–115, y 62–140, the big badge at the top left of the art; the list tile's 40×22 badge was too small to tell SS+ from SSS) and padlock crop (`crop_similarity`: rank by the mean of blurred-edge and colour correlation, padlock by its white strokes) against `server/gk/agent/refs/inventory/{rank,lock}-<label>_n.png` (`tools/agent/inventory_refs.py` builds them, below); without a matching ref they are null.

**Output** (`$GK_DATA/inventory/`, never committed):
- `supports.json` `{scraped_at, supports: [{id, name, rarity, type, plan, level, limit_break, confidence, ocr {name, plan_text, plan, rarity, level, cap, rarity_matches, cap_matches, plan_matches, runner_up, list_pos, level_from?}}], repeats?}`; one entry per card id (the game stacks copies as limit breaks), list order.
- `memories.json` `{scraped_at, total_shown (所持数), complete, sort, memories: [{idx (position in the list under its sort), idol_card_id, idol_name, plan, rank, stats {vo, da, vi}, abilities [{id, text, level, confidence}], cards [{id, name, upgraded, custom, confidence}], items [{id, name, confidence}], locked, confidence (the lowest of its parts), ocr {header, produce, stage, rank_score, lock_score, rank_source?, lock_source?}, stamina, power, phase, stage_available}]}`, `cards[]` also `produce: true` on the first. `power` is the OCR'd ステージ総合力 and is not checked (two reads in the 2026-12-12 run are 10× off, 111865 and 51817). Fields after `ocr` are extras beyond the loadout contract.
- `raw/supports/<n>.json`, `raw/memories/<n>.json` (the scenes each record was parsed from) and `<n>-page.jpg` / `<n>-stage.jpg`, `crops/memory-<n>-{rank,lock}.png`: for re-parsing and for building refs.

**Rank and lock refs.** `tools/agent/inventory_refs.py sheet rank|lock` clusters the crops and writes `crops/<kind>-sheet.png`; `label rank 0=SSS 1=SSp …` saves up to 3 crops per cluster as refs (`p` stands for `+`); `apply` relabels `memories.json` from the crops; `set rank|lock FILE` takes a hand-checked list (one label per list position, kept as `$GK_DATA/inventory/labels-{rank,lock}.txt`; `ocr.<kind>_source: "labelled"`); `recrop` rewrites the rank crops from the kept page frames; `reparse` rebuilds every record from the kept reads after a parser change (no game needed; rerun `set` after it). The 2026-12-12 run's ranks and padlocks are hand-checked from the crops (contact sheets): matching is only approximate. Ranks seen: SSS, SS+, SS, S+, S, A+, A, B+, B, C+, C, D, F (F and the padlocked ones are the 17 pre-made memories at the end of the list). With the 40 shipped refs (`refs/inventory/rank-*.png`, up to 5 per rank, chosen greedily) the matcher agrees with the hand labels on 154 of 177; its mistakes are mostly X vs X+ (the + is small). The padlock matcher cannot tell the open lock from the closed one reliably (the keyhole is a horizontal dash when open, a vertical slot when closed; a keyhole-orientation test still missed 9 of 177), so `locked` is null unless set by hand.

**Fill pass.** `inventory-memories fill=1` reads only what `memories.json` lacks: it sweeps the list, selects every tile and compares the list header's art (`ART_BOX`, a 34×19 normalised thumbnail) with the kept page frame of the records in order (within ±5 positions of where it expects the next one; ≥ 0.85); a tile no unmatched record matches is read in full, and every record takes its tile's true list position (`renumber` renames the kept reads and crops). On 2026-12-12 it found the 2 memories the first sweep had missed after the column fix and matched all 175 others (`complete: true`).

**Tests.** `cd server && uv run --no-project --with pytest -- python -m pytest tests/agent/test_inventory.py -q` (real `/api/scene` reads in `tests/agent/fixtures/inventory/`: support headers, both memory tabs, the chrome mask).

### Console

The console has no header bar. A narrow sidebar switches between top-level views. It collapses to icons, and below 768 px it becomes a strip across the top. Each view has a nav item with an optional status dot: Live's dot is green while the game runs, red when it exited or failed or the game host is offline, and grey otherwise. The sidebar's foot has the connection dot and gateway host. If the `/ws/rpc` socket stays down for more than 1.5 s, a "Reconnecting" pill also shows over the content.

The current view is in the URL hash (`#/live`). Views are listed in `web/src/views/index.ts`: Live (`#/live`), Road (`#/road`, green dot while a `road-*` procedure runs), Produce (`#/produce`, green dot while a `produce-*` procedure runs), P図鑑 (`#/zukan`), Memories (`#/memories`), Emulator (`#/emulator`), Replays (`#/replays`), Lab (`#/lab`) and Host (`#/host`). A view may add its own path after its id (`#/replays/<trace>/<step>`); only the first segment picks the view. Switching views unmounts the old one, so leaving Live closes its stream.

The Live view is three resizable panels: the game, the bottom panel under it, and the Inspector on the right. Dragging a handle resizes. Dragging a panel below its minimum collapses it, and double-clicking its handle toggles it. The bottom panel collapses to its tab strip, and clicking a tab opens it again. The Inspector collapses to nothing, and the strip's panel button toggles it. Sizes, the open tab and the Overlay toggle are kept per browser in localStorage (`gk.layout.*`, `gk.live.*`, `gk.nav.collapsed`). Below 1024 px the Inspector moves into a sheet opened from that same button.

**Battle assist** (`web/src/components/LiveBattle.tsx`): once the agent has played an exam battle, the Live view shows it read-only from the `exam-live` feed (Exam live feed below; the push on `/ws/rpc`, kept in `useGateway().examLive`, with one `GET /api/exam/live` when the page opens without it). At 1024 px and wider it is a panel between the game and the Inspector (440 px, 340–760, collapsible; its handle and a Battle toggle in the bottom strip, with a blue dot while a battle runs, fold it); below that it is a Battle tab in the bottom panel. It opens when a battle starts (on phones the Battle tab is selected and the bottom panel grows to half the height) and folds when none is running, on load and on each change, so a manual toggle holds in between. Header: Battle, idol and stage, the source (Road / Produce), and Live while active or the result (合格 / 不合格 / failed / cancelled, with the rank). Body: the Emulator's board without its controls: the turn track (tiles are plain, event hover cards still open), the 予測スコア chart from `view.timeline`, the status strip, on Road the hand ranked by `recommend` with the top play crowned and the selected play tagged 実行 (selected until another row is clicked, which shows that card's rule; any row can be selected, playable or not), then Pアイテム, イベント and ログ sections. The ranking applies only while it ranks the hand on screen: the payload carries no message kind, so the panel reads it from the history (a `pending` last row means `decide`). After `played` (ranking kept, no pending row) the hand shows bare with a 読み取り中 footer, after `start`/`synced` (`recommend: null`) with 探索中, and with `view.turn_over` (the play ended the turn) the leftover hand is dimmed, without 不可, and the footer says ターン終了; no crown, 期待 or 実行 tag then, and the footer keeps the hand's height. 予測 in the status strip then holds the last landed decision's forecast (`history` `predicted`/`p10`/`p90`), and the chart's y axis never drops below the highest `history` p90, so it does not rescale while the projection is gone. A clicked row stays selected until the next decision or until its card leaves the hand. Scores of 10 digits or more (a misread mirror) show compact (978億) so they fit their columns, non-finite numbers show —, and the chart's y labels widen their margin. Statuses the catalogue lacks show their key and value with no unit.

**Shared battle components** (`web/src/components/BattleBoard.tsx`, with `ExamBoard.tsx` and `ExamTimeline.tsx`): plain props in the exam view / recommend shapes, no session inside. `TurnTrack` (`onStage` makes it editable: type picker and Vo/Da/Vi fields), `BattleBoard` (turn track, chart, status strip and tags, 未対応, hand and card preview; `onPlay` adds play buttons and double-click, `played` the 実行 tag, `timeline` shows the chart before any prediction), `BattleSide` (`sections`: items, events, log, piles; `scroll` false to sit in a parent's scroll area), and from `ExamBoard.tsx` `StatusStrip`, `StatusTags`, `HandList`, `CardPreview`, `ItemList`; `ScoreTimeline` from `ExamTimeline.tsx`. The Emulator is its toolbar, keyboard and autoplay around `BattleBoard`, and `BattleSide` in its right panel. `ExamLive` in `web/src/lib/exam.ts` parses the feed (a live view has `id: null`, read as "").

The bottom panel has tabs. **Audit log** lists game state changes, every human input, bursts of action input, and every action tap, result and failure. **Actions** lists the procedures, one row each with its hint and a Run button, and the current or last run's steps. The procedure list and the steps scroll separately and the run header stays put (below 768 px they stack and scroll as one, the header sticky). A step shows one clipped line; clicking it shows the whole text. A procedure without params starts at once on Run. A procedure with params shows **Run…**, which opens a dialog (`RunForm` in `components/Actions.tsx`). The dialog shows every param with its help text (the param's `label`) under it. Its footer has Defaults, Cancel and Run, and Run has focus, so Enter runs. The dialog opens with the values the procedure last ran with in this browser. Run saves them under `gk.actions.args.<id>`. A saved value is used only while the param still offers it. Otherwise the default is used, else the first option. Each param's control follows its shape:

- a switch for `1`/`0` choices
- segmented buttons for up to 6 choices
- a select for more choices, or for `options` (the idol dropdown)
- toggle chips for `many` with options (none picked sends blank)
- a text box when nothing is listed

A blank choice shows as —. While a run is going, its row turns blue with a spinner and a Stop button. The other Run buttons are disabled. The run header shows a spinner, the state, the `args` it used, the elapsed time, the step count and Cancel. A second line shows the latest step.

The **Scene** tab lists the latest scene's elements. Hovering or focusing a row picks out its box on the game and dims the others. The **Overlay** toggle draws every element over the live picture. With the overlay on, a mouse over a box shows a label with the element's text, kind and state. The overlay never takes the pointer, so taps still reach the game. Instead, LiveView reports the pointer position and the page hit-tests it against the boxes, picking the smallest box that contains it. Hovering sends nothing to the game. Only a press does.

Input with `"source":"action"` is shown differently:

- **Action cursor.** A blue pointer follows action input over the game, whatever the Overlay toggle says, and like the overlay it never takes the pointer. Each `move`/`down`/`up`/`tap` position, and a wheel's `x, y` when the input has them, starts a glide along a quadratic bezier that bows up by 18% of the distance (at most 36 px), timed by an underdamped spring: it first reaches the target after 90 ms, then overshoots by at most 6 px (at most 12% of the distance) and settles. The arrow leans up to 14° into horizontal speed, pivoting on its tip. Position, lean and scale are transforms only (`translate3d`, driven by one `requestAnimationFrame` loop that runs only while something moves; the box size comes from a `ResizeObserver`). It pops in (scale 0.3 → 1.14 → 1 with a fade, 300 ms) when input starts and shrinks out (scale 0.55, fade, 260 ms) after 1.5 s without action input; appearing from hidden lands straight on the spot rather than gliding in, with any leftover glide, lean and velocity dropped, so it only glides while visible. Press feedback waits for the glide to arrive: on `tap` the arrow squeezes to 0.7 for 110 ms plus the tap's `hold`, then springs back with a wobble (1.14, 0.96, 1), and a filled disc and a ring burst at the tapped spot; the burst stays where the tap landed even if the cursor moves on, and at most 4 are kept. `down` holds it small until `up`. `wheel` nudges it 4 px the scroll way and shows a small blue badge beside the arrow with a white chevron streaming the way the view scrolls (`dy > 0`, toward later items, streams down; `dy < 0` up); the badge pops out 300 ms after the last wheel. This replaced the old flowing SVG gradient fill. With reduced motion the cursor jumps, shows and hides without scaling, skips press and ripple, and the badge is a still chevron. The last position lives at module level, so the cursor keeps it across remounts (stream reconnects, view switches, a new run) instead of starting from the middle; it stays hidden until a real position is known, and a wheel without `x, y` reuses the last one. While a run is going, it also glides to the run's `point` (the next planned tap) ahead of the tap. This replaced the old ring at `point`, so there is one marker. Each event retargets the glide from where the cursor is now and cancels the last press animation, so a scrape at 8 taps/s never queues. The code is `web/src/components/ActionCursor.tsx`, fed by `Gateway.onActionInput`.
- **One Audit log row per burst.** Consecutive action input folds into one `input` row that moves to the top and counts by kind, with the last position, e.g. `tap ×124 · wheel ×31 · 0.500, 0.558`. Action `move`s are not counted. A human input, a gap over 5 s or the end of the run starts a new row.

The **P図鑑** view browses the last scrape from `GET /api/zukan`. Tabs pick the kind (スキルカード, Pアイテム, Pドリンク) and show counts; the card count is base cards only. The toolbar has a search over name and effects (NFKC and case folded), then compact segmented filters, each with an All option: plan (フリー/センス/ロジック/アノマリー), rarity (N, R, SR, SSR, L for `legend`; each option has a thin rarity-coloured underline), and for cards only card type (A/M/T) and cost kind (体力 = `stamina`, 直接 = `stamina_direct`, 他 = any `resource`). A sort menu orders the grid by 図鑑順 (id), rarity (highest first), cost (lowest first, unread last) or name (Japanese collation). For cards a **強化** toggle shows the upgraded versions instead of the base ones. The plan filter uses `card.plan` when present, else a known plan type inside the OCR'd string, so `」フリー` counts as フリー and `アノマリ` as アノマリー. The grid is Finder-style icons with names and a thin rarity-coloured edge under each icon (rarity colours are the `--rarity-*` tokens in `web/src/index.css`; SSR is a two-stop gradient); arrow keys move the selection. A status bar under it shows the item count, the scrape time and a Reload button. The detail panel on the right shows the game's own panel image, the name, then the compiled rule for cards and items (`RuleCard` / `RuleBody` from `GET /api/exam/rules`, fetched once per page; see Rule rendering below), or the scraped effects as a list when the rule DB has no entry (drinks, or the exam routes missing), then a key/value list: rarity, and for cards card type (アクティブ/メンタル/トラブル), plan, cost (`体力 4`, `体力(直接) 3`, `やる気 2`; OCR junk before the resource word is dropped), parameter (`12 ×2` when it repeats), 元気, tags, 強化, カスタマイズ, unlock PLv (`card.unlock_plv`, else `unlock`) and ID. Items and drinks show rarity, type, unlock and ID. Rows whose field is missing are left out, so an older catalogue without `card`/`rarity` still loads and shows what it has (the zod schema in `web/src/lib/proto.ts` makes every new field optional and maps unknown enum values to null). Cards also get a link to their base or 強化 twin (same name with or without the trailing `+`). The detail panel is resizable and collapsible like Live's panels (`gk.layout.zukan.main`). Below 1024 px it stacks under the grid (`gk.layout.zukan.main.narrow`). The kind, 強化, filters and sort are kept in `gk.zukan.*` (`kind`, `upgraded`, `type`, `rarity`, `cardType`, `cost`, `sort`). Before the first scrape the view shows an empty "No scrape yet" state. Image URLs carry `?v=<updated>` so a rescrape is not served from cache.

The **Memories** view (`web/src/views/Memories.tsx`, client `web/src/lib/memories.ts`) browses the アイドルへの道 memory catalogues and the set ranker's cached results through the `/api/memories*` routes, read-only. Toolbar: the idol (idols with a catalogue, with their memory count; `gk.mem.idol`), a search over memory keys, card and item names (NFKC, case folded; spaces and the 強化 + ignored), a plan filter with each plan's status icon (`gk.mem.plan`), a P idol filter, a card filter pill (set by clicking a card icon, cleared by its ×) and a sort: 総合力 (default), key index, Main stats (Vo+Da+Vi as Main) or Sub gain (`gk.mem.sort`). The list is grouped by P idol in the catalogue's group order; each group's sticky header shows the P idol (click to filter), its plan as a status chip, the P idol's own card and item, and the count. A memory row: the thumb (hovering shows the scraped preview panel when there is one), key, ステージ総合力, the 6 cards and the items as P図鑑 icons (by the catalogue's P図鑑 `id`; cards without one by name), each card marked + when upgraded, greyed with a 制限 band when restricted (the tile's flag or `as_sub.restricted`), an amber dot for a weak read (score < 0.5) and a blue dot when it carries `custom` lines; hovering a card shows its name, tags (強化, 制限, 重複 from `as_sub.duplicate`, カスタム, weak read), the custom lines, the match score, the runner-up and the P図鑑 id. Under them the as-Main stats (Vo/Da/Vi with %, 体力) and the as-Sub deltas (negative in red; the tooltip names `ref_main` and the set's %). The status bar shows the count, the catalogue's stage, its scrape time and Reload. The Rankings panel on the right (460 px, 320–820, collapsible; below 1024 px under the list) picks a stage (`gk.mem.stage`) and shows its header (Max score or the target in 万, sets enumerated and the share played, Top unresolved when the top is not resolved, Older catalogue when the ranking predates the current catalogue, warnings), then **Measured**: the re-ranked sets in the order live runs try them, and **Ranked**: the top sets, with the ステージ総合力 set first when it is not among them. Each set row has its rank, tags (Chosen, the first set live runs form; 総合力, the baseline; a flag for finalists; `%?` when its % is unresolved, with the % sources and how far past the samples in the tooltip; `@N` when a % was read on stage N), 体力, its memories as chips (Main outlined), greedy (G) and race (R) bars: p10–p90 band and mean tick on one scale for the whole panel, with the baseline's mean as a dashed rule, the mean in 万 and P(target), and the preview read (%, 体力) for measured sets. Clicking a row selects it: its memories are tinted in the list (tagged Main / Sub) and the row opens the deck diff against the ステージ総合力 set (cards gained in green, lost in red, as icons), stats, multipliers with non-measured % sources, the deck as icons and the ranker's notes. Clicking a memory chip scrolls the list to that memory and rings it, clearing filters that hide it.

The **Emulator** view plays stage battles against the Exam emulator routes (see below), no game needed. Three panels: Setup on the left (a saved stage from `/api/exam/stages`, or a hand-built one: turn count, the three type multipliers Vo/Da/Vi, each turn's type Vo/Da/Vi/?, 体力, pass rank, events as `turn: text` lines, P items one per line, and a deck built from a search over `/api/exam/cards` with a warning on cards whose `parsed` is false; a seed, then Start), the battle in the middle, and an inspector on the right. The saved-stage picker groups stages by idol, each idol's in stage-number order (unnumbered last), with turns, deck size and the save date (`saved`, Unix time). The Battle header shows the idol and stage (or Custom) and the session's `seed`. Start folds Setup away (one frame after the inspector mounts, which resets the group's layout); the panel button at the left of the Battle header toggles it. The battle is laid out like a Finder window:

- **Toolbar** (sticky, 36 px): スキップ (S), 戻す (Z, off when `can_undo` is false), 手札指定… (pick the real game's draw), then the search budget 0.5/1/2/4 s, the 毎手おすすめ toggle (wand; `gk.exam.auto`: run `recommend` again after every move), おすすめ (B) and 自動. 自動 runs from the browser one step at a time (`recommend` with the chosen budget, then `play` of the top action), so the board updates after every play; while it runs, a bar under the toolbar shows the turn, the turns done since it started and the plays made, the button becomes 停止, which ends it after the current play, and every other control is off. Closing the battle stops it and drops the in-flight result. The console does not use the server's `autoplay` route. Below 640 px the buttons drop their labels and the budget.
- **Turn track**: one tile per turn with its number and multiplier, tinted by type (Vo pink, Da blue, Vi orange, `?` grey: the `--vo`/`--da`/`--vi` tokens); the current turn is solid in its type colour with a ring, past turns dimmed, event turns flagged. The track scrolls itself (never the page) to keep the current turn centred, smoothly unless reduced motion is set. Hovering an event turn shows a hover card with each event's text and its compiled rule (`RuleBody`); it hides while that turn's type picker is open. Clicking a cell sets that turn's type, and the Vo/Da/Vi fields under the track change the running session through the `stage` route (sent on Enter or blur); the Setup draft follows when its turn count matches.
- **予測スコア chart** (`web/src/components/ExamTimeline.tsx`), a fan chart shown while 毎手おすすめ is on or once the view has a `projection` or a prediction: a fixed turn axis (each turn one unit wide, its moves spread evenly in it; the finished battle's last point at the right edge). Left of now, the score so far (2 px `--muted-foreground`, a dot at now). Right of now, the view's `projection` for the recommended play: the median at each turn end (2 px `--primary`) inside p25–p75 (20%) and p10–p90 (12%) bands, starting at the current score with no spread and widening to the final-score distribution at the last turn. A thin dashed `--chart-5` line is 予測最終スコアの推移, each searched move's predicted final mean, inside a light band of that prediction's p10–p90 (7% fill with a dotted outline, so it reads apart from the fan; a lone searched move gets a whisker): a calibration check, flat for an unbiased predictor; it rises over a battle because the rollouts play weaker than the search. Its legend entry is a toggle for line and band (struck through when off; `gk.exam.chart.calib`, per browser), and the y axis only makes room for the band while it shows. Dashed rules separate turns and a 3 px bar under each turn shows its type colour (the current turn solid); the y axis is in 万 with round steps. The header gives the projected final median and p10–p90, and a three-entry legend. Hover or tap snaps to the nearest past move (turn, type, moves since the start, score, that move's predicted final, p10–p90, the recommended play) or future turn end (T n 終了時: median, p25–p75, p10–p90, and the play it projects). A おすすめ result is written into the view at once (`projection` and the current point's prediction; the server stored the same), so the chart does not wait for the next view; plain inline SVG, no chart library.
- **Status strip**: key/values スコア, 予測 (the best ranked mean, then its p10–p90 in grey), ターン n/N with the type and multiplier, 体力 with a thin bar, 元気, 残り (plays left), 合格; then the nonzero statuses as tags (a coloured dot, the word, the value; 好調/絶好調 and turn buffs say ターン, % buffs %), and 未対応 n with the `unparsed` lines in a hover card.
- **Hand** as a list view, 48 px rows: #, a 40 px icon (36 px on phones) and name with the type and flags under it (アクティブ · レッスン中1回 · 重複不可), コスト (rule cost; the current stamina cost with the base struck through when it differs), スコア (the preview's score gain, 不可 when unplayable; when the preview's `turn_end_gain` differs, it shows under the gain in brackets in small muted type, `+0` over `(+212)`, with a ターン終了時まで tooltip; a negative gain shows as −N, not +−N), 変化 (the preview's other changes as tags), 期待 (the ranking's mean final score, with the gap to the best in red, and under it a range bar: a track from the play's p10 to p90 with its mean as a tick, on one scale shared by all rows, so plays with the same mean but different risk look different; its tooltip gives the numbers and ± se) and a play button; スキップ is the last row, and the solver's top action is crowned. Rows are zebra-striped; only playable rows (and スキップ) can be selected: unplayable ones are dimmed and ignore clicks and the arrow keys. Until a row is clicked the selection is the solver's best play when 毎手おすすめ is on (once ranked), else the first playable card, else スキップ; a new hand resets it. Double-click or the play button plays. Keys: 1–9 play the nth card, ↑/↓ move the selection over the playable rows, Enter plays it. A footer gives the rollouts and search time, and 事前計算 (a bolt, in the accent colour) when the ranking was served from speculation; its tooltip gives how long it searched and how long ago, and the bolt pulses while the server is still refining it, in which case the view fetches `recommend` once more after the budget (plus 0.25 s) and shows the refined ranking, unless the battle moved on. The list narrows by its own width (a container query at 41 rem, not the viewport): below it コスト and 変化 are hidden, so 期待 stays in view when side panels squeeze the battle.
- **Preview pane** under the list: the selected card's icon, name and its rule (`RuleCard`).

The inspector on the right has Pアイテム (each stage item's icon, name, 残り n/limit and rule; an item whose limited uses are all spent is dimmed), イベント ahead (turn with a type dot, then the event's rule), ログ (turn starts with a type dot, events in blue, plays with the card's 16 px icon), and the 山札/捨札/除外/保留 piles (hovering a name shows its rule from `/api/exam/rules`). The session id, stage draft, seed, budget and the auto toggle are kept in `gk.exam.*`, so a reload resumes the session, showing Loading until it answers. It is forgotten only when the gateway answers that it no longer has it (an `ExamError`), not on a network error, which shows in the error pill instead. If `/api/exam/*` is missing (404 or the SPA's HTML), `web/src/lib/exam.ts` falls back to a toy in-browser sim with the same shapes and the header shows a Mock badge.

**gakumas-bench browser** (`web/src/components/BenchBrowser.tsx`, client `web/src/lib/gbench.ts`; routes under gakumas-bench below). A trophy button in the Battle header (and under No battle) opens a dialog. Header: the four sets as a segmented control with their problem counts (`GET /api/exam/gbench`; picking one loads `GET /api/exam/gbench/{set}`, which fetches an uncached set once), then the set's ok/approx/no counts and, for the chosen solver, `ratio_shared` vs `hiro_shared` (tooltip: the shared game count and the ratio over all games). Toolbar: a search (NFKC, case folded) over id, name, stage, idol, plan, mechanic, note, miss tags, reasons, deck and items; a status filter (All/ok/approx/no); a miss filter by tag kind (the prefix before the colon: conversion, engine, solver, or none for problems without tags); the solver whose results fill the Ours column (the set's `solvers` keys); and the shown count. The list has 28 px zebra rows: Stage, Idol (the idol card id without `i_card-` when the server gives no name, as for `no` problems), Plan, Status (a dot and the word; hovering lists the reasons), Ours and hiro (score ÷ best-known as %, Ours in red when below hiro's), Miss (an icon per tag kind with a count, tooltip with the tags) and a note icon. Clicking a column header sorts by it (again to reverse); ratio, gap and miss sort high first, ties fall back to stage order. Phones drop Plan, Miss and Note. The detail panel on the right (below on narrow screens; `gk.layout.gbench.main` / `.narrow`) shows the problem's facts and best-known mean and slot-0 score, the reasons as Left out (approx) or Not convertible (no), a results table per solver (ratio, mean, slots played) with hiro's slot-0 row, the miss tags, the note, the deck and P items. Its foot has a slot picker (0 to `best_known.slots` − 1, each slot we have played showing our score) and Open: it fetches the slot's config and starts a session with it (seed = the slot, as bench runs do), makes it the Setup draft and closes the dialog. A 409 shows its reasons inline above the picker; Open stays enabled on `no` problems so the server's reasons can be seen. While the draft carries `gbench`, the Battle header shows the problem id, slot and that slot's best-known score, and approx in amber with the left-out reasons on hover; clicking it reopens the browser. P items in a converted config come as lists of lines; the client joins each into one string (the parser gives the same rules either way). Set, filters, solver, sort and the selected problem are kept in `gk.gbench.*`.

The **Replays** view (`web/src/views/Replays.tsx`, client `web/src/lib/replays.ts`, chart `web/src/components/ReplayChart.tsx`) steps through a recorded road battle next to the engine's replay of it (`/api/road/traces*`, Road trace replays below). It is its own view rather than an Emulator mode: a replay is read-only and keyed by a trace, the Emulator by a session it plays. Three panels like the Emulator's (`gk.layout.replays.main`, below 1024 px `replays.main.narrow` stacked with the side sections under the board). **List** on the left: an idol select, a stage select (Unknown for `-x-` traces) and Complete only (`gk.replays.idol` / `.stage` / `.complete`), then one 32 px row per trace, newest first: the stage number (? for `-x-`), the start time, the idol (or, with one idol picked, the turns covered when partial), the misses (red crosshair and count: plays whose tap did not land) and partial hand reads (amber scan icon and count) when there are any, a snapshot icon when the trace has its `.config.json`, the result when the trace has a final mark (a green dot and the rank for 合格, red 不合格), and the score: the result screen's when read, else the last HUD score (misreads dropped; muted when partial and without a result). Hovering a row shows a card with the result, score, rivals' scores, mirror, turns covered, misses, misplays, partial hand reads and resumes. **Player** in the middle: a header with the idol, stage and date, Partial when the trace does not run from turn 1 to the last turn, the result (合格 / 不合格 with rank, the final score) and the miss and partial-hand counts (hover for the same card as the list's), a config badge (Snapshot in green; Stage file, Guessed in amber: the config may differ from the battle's; Chosen in blue) whose hover card shows the note, the hand cards its deck lacks and a select over the idol's stage files (Auto, or one; a file whose turns do not fit is marked) that replays with it, and an Emulator button that opens the current step as an emulator session (`POST …/session`; it stores the session id and the config as the Emulator's draft and switches to `#/emulator`, which resumes it, so the search can be asked from that exact state). Under it the transport: first, back, play/pause (one step per 0.9 s), forward, last, a step slider with ticks under it (amber: a resume mark before that step; red: a tap that did not land) and `step/total · Tn`. Then the chart (実際 (HUD) solid with a dot per read, エンジン dashed, ending on the engine's final score at the last turn's end, the HUD line ending on the result screen's score (a hollow dot) when the trace has a final mark; resume marks as amber dashed rules with a flag; taps that did not land as red ticks on the axis; turn types along the bottom; the current step as a blue rule; hover for T, the card, both scores and the difference; click to jump), the comparison (スコア before the play, プレイ後 (the next row's HUD against the engine after the play), 体力, 元気: 実際, エンジン and the difference, engine values in red where they differ; 最終 on the last step (the result screen's score against the engine's final, with the difference); the card that really left the hand (なし with the card meant for a missed tap) and its score gain, a red ミス chip when the next read did not confirm the tap (`landed` false), `hand read n/m` in amber when the hand read missed cards (`hand_partial`: cards read / `hand_count`), the agent's mirror before → after; at a turn start with a status read, each status read with the engine's value after a slash where they differ, else ステータス未読; on the last step the game's result: 合格 / 不合格, rank, score, the rivals' scores and the mirror's), the notes (resumed, misplay, popup choices, a tap the next read did not confirm (red), a partial hand read, missed tap, a card not in the engine's hand, the engine or the game ending the turn when the other did not, a HUD score dropped as a misread), and the board (`BattleBoard`: the engine's view before the play with the agent's ranking from the trace's `ranked`, the top crowned and the card played tagged 実行 and selected; rows hold the agent's mean, and the p10–p90 spread bar when the row's `ranked` has it (since 2026-12-10; older rows have the mean only)). **Side** on the right: `BattleSide` with the log up to this step. Keys: ←/→ step, Space plays/pauses, Home/End jump (not while a field, slider, list or dialog has focus). The trace and step are in the hash (`#/replays/<name>/<step>`, rewritten in place as you step), so a link opens the same step.

The **Road** view (`web/src/views/Road.tsx`, client `web/src/lib/road.ts`) shows アイドルへの道 progress from `GET /api/road/overview` as a resizable all-idol × stages 1–27 matrix on the left and a stage inspector on the right (`gk.layout.road.main`, below 1024 px vertical `road.main.narrow`). Toolbar: idol filter (`All`/`Unlocked`/`Active`; `gk.road.filter`), unlocked/star/trace totals, `Scout all`, reload and inspector toggle. Cells colour by `pass_status` (`1` rank 1, `2`/`3` pass, `✓` scout-cleared, `×` fail, `·` unplayed with a dot when a ranking or stage config exists), highlight stage 24 as the max-score column, and open a hover card with best score, rival 1st/3rd targets, tries and deal counts. Clicking an idol or cell selects it (`gk.road.idol` / `.stage`) in the right inspector: one-click `Clear S<N>` / `Climb → 27` (`road-clear`), `Scout S<N>` (`road-scout`) and `Memories` (`road-memories`) triggers over `useGateway().runAction` (plus Cancel while a run is active, and auto-refresh when a `road-*` run finishes), a Memories link, stage target-vs-best progress and multipliers, deal records with known draw-order counts, recent traces linking straight to `#/replays/<name>/0`, and an idol summary section.

The **Produce** view (`#/produce`, `web/src/views/Produce.tsx`, client `web/src/lib/produce.ts`) browses persisted M4 定期公演『初』 レジェンド runs from `GET /api/produce/runs` and `GET /api/produce/runs/{run_id}` in a resizable two-pane Finder layout (`gk.layout.produce.main`, below 1024 px vertical `produce.main.narrow`). The left pane has a quick-launch bar for `Scout Screen` (`produce-scout`) and `Dry-Run 初 Legend` (`produce-play` with `scenario=初`, `difficulty=legend`, `dry_run=1`), a live active-run strip with Cancel while a procedure runs (auto-refreshing while `produce-*` runs and on completion), and the newest-first run list with status pills (`done`, `running`, `dry_run`, `guard_blocked`, `failed`) and guard-block counters. The right pane shows the selected run's weekly Vo/Da/Vi/Stamina/P-points header (against the 3000 stat cap and W10 midterm), current deck and P-drinks badges, a **Guard Audit** panel highlighting any `guard_blocked` events alongside allowed tap checks, and a chronological step/pick timeline showing screen type, `produce_pick` recommendation and delta, and planned actions; when no runs exist yet it shows an empty state prompting the user to launch `Scout Screen` or `Dry-Run 初 Legend`.

**Decisions** (`web/src/components/ProduceDecisions.tsx`, `web/src/lib/produceDecision.ts`) appears above the deck in both Produce and Live → Produce. It reads full run events (snapshot history fallback), plus the current full recommendation on Live. Compact `recent_steps` omit rankings, so Live refreshes the run detail on a new scored step. Same-run refreshes keep the selected comparison mounted. The menu and arrows pin a scored step until Latest. The initial list shows the first four options plus the selection if it falls outside those four. **All … options** expands the list. **Score details** reveals the recorded average score and standard error where available. The panel preserves the recorded selection, including skip, drink replacement slot and customization step. A reroll has no selected offer. Weekly and event scores use **Priority**. Picks and shop actions use **Avg. gain** against no change. **Win rate** uses the same baseline, with half credit for ties. The gap beside the recommendation compares it with the highest-rated available alternative. During the current run’s battle, active `exam-live` rankings with `source=produce` supply the ordered move list and selected action. No extra simulation runs for the UI.

Live → Battle shares the Produce comparison above the hand so `drink:<slot>` actions remain visible alongside cards and Skip. On `decide` the wire field `played` already identifies the intended action. The UI says **Pending** until the matching last history row has `pending=false`. A fallback can change the selected action. The comparison uses the decision turn from history and clears on `synced`. For `recommend.objective=lesson`, **Lesson value** uses each row’s `value` in server order, preserving up to six decimal places for close decisions. Older feeds with a valid drink forecast and complete values also qualify. **Score details** shows `mean` and its standard error separately when the score estimates differ from utility beyond one-decimal rounding. The optional beam solver can report the same estimate in both fields. Other Produce rankings use **Avg. move value** from `mean`. The battle timeline, score projection and range use the original prediction fields.

**Drink forecast** (`web/src/components/DrinkForecast.tsx`) appears in Live → Battle and the selected Produce decision. For active `source=produce` battles it reads top-level `exam-live.drink_reserve`, even while the hand is being evaluated. Saved lessons read only their own `lesson_or_exam` event’s `drink_reserve`. The console validates the four parallel arrays together, preserving `drinks` in their order at lesson start or resume, including duplicates. A compact recent step with a forecast triggers a run-detail refresh. It shows `drink_values` as adjusted keep values in lesson stat points. **Details** gives `exam_values` in the same units, `replacement_chance` as percentages, `deals`, `capacity` and `offer_weeks`. Absent, empty or malformed forecasts leave the other comparisons intact.

When a repeating action sequence or supply-gift limit stops a run, the host records the reason on the last event before saving. Both panels display the final event’s `reason` above Decisions for `status=stopped` using the run history or live `recent_steps`. Without a recorded reason, three or more consecutive terminal events with identical `screen` and `planned_tap.label` show the observed plan count only. A planned action can be recorded before the guard stops execution.

The **Lab** view (`web/src/views/Lab.tsx`, client `web/src/lib/lab.ts`) renders read-only engine and data diagnostics from `GET /api/lab/summary` in a resizable section rail (`Overview`, `Master`, `Rule DB`, `Bench`, `Traces`; `gk.lab.section`) and content pane (`gk.layout.lab.main`, below 1024 px `lab.main.narrow`). **Master** shows `master_pin.json`, extract sync/stale status, and a searchable/filterable table of all 35 `master_values` constants with green (`ok`), amber (`known`) and red (`diff`) pills. **Rule DB** shows skill card (`ok`/`override`/`partial`) and P item (`ok`/`partial`) coverage bars plus searchable partial lists. **Bench** renders cards for `idolroad`, `hif`, `nia` and `hajime` with `ok`/`approx`/`no` conversion bars, solver vs `hiro` ratio tables when `results.json` exists, and a link to `#/emulator`. **Traces** shows trace counts, HUD-vs-mirror fidelity stats (exact, within 5%, median error) and recent traces linking into `#/replays/<name>/0`.

The **Host** view (`#/host`, `web/src/views/Host.tsx`, client `web/src/lib/host.ts`) renders read-only service and host diagnostics from `GET /api/host/status` in a resizable two-pane Finder layout (`gk.layout.host.main`, below 1024 px vertical `host.main.narrow`). The left rail lists the 7 `gk-*` systemd user units with live status pills (`active`/`failed`/`inactive`), PID, RSS memory, uptime and a restart-safety note (matching `AGENTS.md`: `gk-gamehost` is safe to restart while `gk-display`/`gk-compositor` kill the game), followed by `/` / `/tmp` / `data` disk (`statvfs`) and RAM progress bars and a runtime info card (Rust `gk_py` version, `.so` path and build time, git branch/commit, Python version, action queue length). The right pane shows a live-refreshable monospace journal viewer for the selected unit (`gk.host.unit`, `gk.host.lines`, `gk.host.autoPoll`) with `ERROR`/`WARNING` highlighting, level and text filters, manual refresh and a 5 s auto-poll toggle.

**Rule rendering** (`web/src/components/RuleView.tsx`, vocabulary in `web/src/lib/rules.ts`): cards, P items and events are drawn from their compiled JSON rules, never from the text, in the game's Japanese. A status is a Finder-style tag: the game's own status icon (from `GET /api/statuses`, sized 1.15em to the text) and the word (集中, 好調, 好印象, やる気, 元気, 全力値, 熱意, 体力, 指針…); numbers are semibold. A status the catalogue has no icon for (体力, スコア, or every status before `status_icons.py` has run) keeps a coloured dot (`--st-*` tokens in `index.css`, light and dark). Every status chip (`StatusChip` in `RuleView.tsx`, with `StatusHover`/`StatusIcon` in `components/StatusInfo.tsx` and the catalogue in `lib/statuses.ts`) explains itself: hovering (desktop, 250 ms) or tapping (touch; a tap outside closes it) opens a card with the icon, the name, the chip's current value (status strip: 8ターン, 20%, 2回), the game's explanation (statuses it names get their icon inline; `{turn}`/`{value}`/`{count}` are filled from the value) with a link to the wiki page it came from, and under a rule how gk.exam models it (`ENGINE` in `lib/statuses.ts`, e.g. 絶好調: 好調の倍率に 好調ターン×10% を加算). The name a chip stands for comes from its label (minus →, ≠, 2段階目, 状態, に変更) or its key, so stance, condition and buff chips resolve too (全力値 → 全力's entry); statuses missing from the catalogue (体力, スコア, 指針, 発動予約, 応援, メタモルフォーゼ) use short hand-written texts (`FALLBACK`). The same chip is used in rules (cards, P items, events, the turn track's event hover cards), the status strip, the hand's 変化 column, P図鑑 and the Live battle panel. Costs read as deductions: `RuleCard`'s cost and the hand's コスト column show 体力 −4 (struck-through base −6 when it changed), red 体力(直接) −3, and resource costs with their icon as 集中 −2 / 好調 −2; a `res_cost` effect reads 好印象 −3; P図鑑's Cost row reads 体力 −4. Gains stay +N. A trigger is a grey badge with its event (ターン開始時, アクティブスキルカード使用後, 集中効果のスキルカードを3回使用するごと, ターン内にスキルカードを2回使用するごと, 集中が増加した時, 保留に移動した時, Nターンごと…; `cardsLabel` turns a filter or card-mod scope into the cards it picks, and no raw filter, op or buff name should reach the page), followed by its condition tags and limit (2回まで, or 残り 1/2 in the emulator), and its effects indented under a thin rule; `if` reads もし + condition, `delayed` 次のターン / Nターン後 / 最終ターン, `stage_start` 試験・ステージ開始時, growth 成長 and replay 再演. Zone ops read as the game words them (除外にあるスキルカードを山札の一番下に移動 for `unremove`, ランダムな山札か捨札のスキルカード(アクティブ)…). Buffs use their game names (消費体力減少, パラメータ上昇量増加 +50% 5ターン, 好印象強化, 集中増加量増加…), debuffs a red dot. `unknown` rules show as dashed ？text in the warning colour. `RuleCard` adds a card's cost (体力 n, red 体力(直接), or the resource it uses), type and flags (アクティブ · レッスン中1回 · 重複不可) and 使用条件. Every rule view has 効果 / 原文 (the game's lines) / rule (the readable `rule_text`) switches.

## Exam engine

`server/gk/exam/` turns the P図鑑 skill cards into data a program can play, and simulates the turn-based exam / stage battle (produce exams, アイドルへの道 stages) so a policy can search over card plays. It is plain Python (stdlib only) and never touches the game. Card and stage text is parsed once, by a compiler, into typed rules (Exam rules below); the engine runs from those rules only and never parses text at runtime.

| File | Holds |
|---|---|
| `effects.py` | OCR clean-up, the effect model (frozen dataclasses), the line parser (used only by the compiler), `Card`, `load_cards()` → `{name: Card}` from the rule DB |
| `rulelang.py` | the rule language: `to_rule` / `from_rule` (dataclasses ⇄ JSON), `render` / `render_card` (readable text), the card DB (`card_db`, `load_cards`, overrides), `stage_rules(config)` |
| `compiler.py` | text → rules: `compile_card`, `compile_item`, `compile_catalogue`, `compile_text`, `compile_custom`, `compile_stage`, `ensure_compiled`, `parse_catalogue` (straight parse, for coverage) |
| `customs.py` | card customisations (カスタマイズ) as a card plus a list of effects: `diff`, `apply`, `lines_of`, `detect` (battle text → record, against master picks), `master_customs`, `record_in_catalogue`, `as_lines` (Card customisations below) |
| `tools/exam/customs_from_reads.py` | every recorded battle read → `{idol: {card: record}}` matched against master picks; `--write-catalogue` (Card customisations) |
| `tools/exam/customs_check.py` | the master customisation extract against gakumas-tools' `customizations.csv` |
| `rules/` | the compiled DB, checked into git: `cards.json`, `items.json`, hand-written `overrides.json` |
| `tools/exam/compile_rules.py` | zukan.json → `rules/cards.json` + `items.json` (overrides applied), prints ok / partial / override counts; `--stages DIR` recompiles saved stage configs |
| `sim.py` | thin Python facade over Rust `gk_py.PyExam` (`crates/gk-exam`): `State`, `new_state`, `begin`, `add_stage`, `legal_actions`, `apply`, `end_turn`, `close_turn`, `step`, `playable`, `stamina_cost`, `run`, `trace_fired`/`take_fired` |
| `_rust.py` | dynamic loader for `target/release/libgk_py.so` (`GK_PY_SO`, `GK_RUST_WORKERS`; raises `RuntimeError` if not built), cached `PyLibrary` / `PyDistillModel`, and direct `PyExam` cloning (`state_to_exam` via `State.to_exam()`) |
| `tools/exam/build_rust.py` | builds `cargo build --release -p gk-py` and verifies loading `gk_py` in Python |
| `search.py` | thin Python wrapper over Rust `gk_py`: `evaluate`, `evaluate_spread`, `evaluate_choices`, `choose`, `best`, `projection`, `spread`, `pool`, `calibrated`, `value`, `greedy`, `playout`, `variants`, `parse_solver`; solvers `race` (default) and `beam` (see Search) |
| `master.py` | the game's master data against what the road agent reads: `pin`, `stale`, `load_road`, `schedule`, `match_stage`, `reference`, `apply_stage_events`, `with_reference`, `rivals`, `idol_binding` (Master data below) |
| `master_pin.json` | the one gakumasu-diff pin: `repo`, `commit`, `date`, `note` (Master data, Pin and updates) |
| `master_values.py` | the registry of values copied from master data into code, `check(road)` / `problems(road)` against an extract (Master data, Pin and updates) |
| `research.py` | search trials, not the default (Search research): `mcts` (open-loop MCTS, progressive widening) and `sh` (successive halving), registered into `SOLVERS` on first use |
| `learned.py` | learned exam models (numpy, Search research): `Model` (MLP over state features + a per-zone card set encoder; `qmode` for a distilled advantage model), `playout` (greedy on a model), `leaf_playout`; trained by `tools/exam/learn_value.py` and `tools/exam/distill.py`; `tools/exam/deckeval.py` scores deck evaluators |
| `memsets.py` | the memory-set ranker, offline: catalogue → memories (`memories`, `resolve_card`), `enumerate_sets`, `sub_pool`, `build_deck`, `StatModel` (stat → stage %), `set_stats`, `set_config`, `dominated`, `implausible_power`, `rollout_decks`, `rank`, `rerank`; runs directly on Rust `gk_py.rollout_deck` (coupled deals) and `PyExam.play_game` over a `ThreadPoolExecutor` (see Memory sets below) |
| `tools/exam/memsets.py` | ranks an idol's memory sets for one stage from the catalogue and master data, prints the top sets and writes JSON (see Memory sets) |
| `stagepct.py` | a road set's stage % from its stats and the stage's exam config, as the game computes it: `ExamConfig.pct`, `configs`, `captures`, `identify`, `derive`, `resolve` → `StageTable` (Memory sets, The stage %) |
| `tools/exam/stagepct_check.py` | checks `stagepct` against every saved read (catalogue previews, set reads, saved stages' setup `mults`) and prints the residuals per source |
| `gbench.py` | gakumas-bench problems: `fetch`, `load`, `convert` (a problem → a stage config by name through the rule DB), `summary` / `sets` / `problem` for the console (see gakumas-bench) |
| `tools/exam/gbench.py` | fetch / convert / run / report on gakumas-bench (see gakumas-bench) |
| `stage.py` | the exam emulator: stage config → `Session` (play, undo, hand override, recommend, autoplay, `view()`); see Exam emulator |
| `deals.py` | アイドルへの道 fixed deals: `pile_draws` (a trace's draw order), `merge`, the per-stage deal file (`record`, `load`, `find`), `Known` (the known order kept on top of the mirror's pile), `reshuffles` / `predict_reshuffle` (the reshuffle study), `equivalent` / `explore` (equivalent untried plays on a retry); see Fixed deals |
| `traces.py` | the road agent's battle traces: `read_file` (play rows and marks), `listing`, `find`, `config_for` (snapshot, stage file or a guess), `run` (a whole battle free-running in the engine; replay.py and the console use it), `replay` (the console's steps), `resume_state` (the mirror rebuilt from a trace, for a resumed battle), `session_at`, and the trace helpers fidelity.py uses (`Mirror`, `played`, `answers`, `clean`, `STATUS`); see Road trace replays |
| `tools/exam/coverage.py` | % of lines and cards the parser fully reads (before overrides) (overall and per plan), top unparsed fragments (`--plan`, `--cards`) |
| `tools/exam/fidelity.py` | replays the road agent's play traces against the engine and prints how often it matches the game (see Fidelity against real battles) |
| `tools/exam/blind.py` | paired games on saved stages with the solver seeing the whole hand vs at most N cards of it: what a short hand read costs |
| `tools/exam/replay.py` | replays one trace's whole battle free-running from turn 1 (only the hands and plays from the trace; `gk.exam.traces.run`; `--config STAGE` picks the stage file) and prints engine vs HUD per turn; `--think S` adds the search's ranking at each decision (see Fidelity against real battles) |
| `tools/exam/bench.py` | plays whole stages from `data/road/stages` with each solver over many seeds and prints mean / median / p10 final score, the paired difference to the first solver and think time; `--trace` prints one game's decisions (see Search) |
| `tools/exam/tune.py` | fits a plan's `search.WEIGHTS` by self-play of the greedy policy on the saved stages (see Search) |
| `tools/exam/play.py` | plays simulated exams with random / greedy / mc policies and prints mean scores (`--verbose` prints each mc decision) |
| `server/tests/exam/` | pytest: parser cases, one test per rule below, the whole catalogue parses and simulates; `test_rules.py`: every DB card round-trips, the DB matches the parser, overrides apply, rules play identically to the old parse on seeded battles, a compiled stage plays with every parser entry point broken |

### Card text → effects

`normalise` fixes OCR noise before parsing: full-width brackets and ％, spaces removed, すベ→すべ, 削减→削減, 变更→変更, 絕→絶, 全カ/体カ→全力/体力, パラメー夕/パラメタ/パータ…→パラメータ, 夕-ン/夕一/digit+ター/ター(?=目/後/開/終/追/))→ターン (leaving card names like 私がスター untouched), スルカード/スキカード/スカド…→スキルカード, ァクティブ/Aアクティブ→アクティブ, Mメンタル→メンタル, 引<→引く, 熟意→熱意, dropped decimal points before 倍 (e.g. 元気15倍→元気1.5倍; no game multiplier is ≥10×), lost commas after の場合/以降, stray letters in 使用C時, trailing ×閉じる/X閉じる, and drops stray icon glyphs (国, 回, 口, 日, 心, 鸿, ®, @, emoji) that OCR reads off the inline icons. A line with no Japanese is noise (`-`, `C`).

`_join_fragments` re-joins one sentence that OCR split across lines: a line ending in が/、/の/に/時 is joined to the next, or to a later line starting with "N枚以上の場合" (OCR sometimes reorders the two halves).

Each line is read left to right as a sequence of items, so merged lines (`体力消費6レッスン開始時手札に入る`) split themselves. Prefixes take the rest of the line as their body: `<cond>の場合、` (then `使用可` makes it a usage condition), `次のターン、`, `Nターン後(のターン終了時)、`, `最終ターンのターン終了時、`, `以降(N回まで|のNターンの間)、[<cond>の場合、]<event>、[<cond>の場合、]`, `成長：<event>、自身の<mods>`, `再演：…自身を再使用(N回まで・ターン内N回まで)`, `移動時効果：…`. Anything no rule reads stays `Unknown(text)`.

Effect types: `Score` (value, times, 集中/好調/熱意 multipliers, % of 累積全力値, per cards used), `ScorePct` (XのN%分パラメータ上昇; also 消費した元気 and 累積全力値), `Gain` (元気 with やる気 multiplier or 固定, 好印象, 集中, やる気, 好調/絶好調 turns, 全力値, 熱意, 体力), `Consume`, `SetRes` (元気を0/半分にする), `MulRes` (好印象N倍), `Convert` (好調のN%分集中増加, 消費した元気のN%分元気増加), `Heal`, `LoseStamina`, `Buff` (half_cost, double_cost, cost_cut, boost_X = X強化 %, gain_X = X増加量増加 %, add_X = 増加量追加 flat, score_boost, debuff_immune, no_genki, stance_lock, pride, …), `Draw`, `ExtraPlay`, `ExtraTurn`, `Stance` (strength/preserve/fullpower/leisure, level), `Zone` (upgrade_hand, replace_hand, hold_pick, hold_self, gen_sleepy, …), `CardMod` (scope × field × delta), `RepeatNext`, `NextCost`, `If`, `Delayed`, `Trigger`, `Growth`, `Replay`, `Unknown`. `Card` lifts the card-level lines out: `conds` (使用可), `res_costs` (XX消費N), `start_in_hand`, `once` (レッスン中1回 tag or line), `unique`. Its 体力 cost and red/direct flag come from the icon (`card.cost`), not the `体力消費N` line. `Card.tags` are the effect families it gains (genki, impression, strength, …) for "好印象効果のスキルカード" style filters. The exam-only wording 試験・ステージ開始時手札に入る / 試験・ステージ中1回 parses like the レッスン wording. The battle screen says スコア where P図鑑 says パラメータ (`好印象の30%分スコア上昇`, `スコア上昇量減少20%(4ターン)`, `スコア+N`); `normalise` maps those to the P図鑑 wording, while `スコアがN以上/未満` stays a condition on the score.

Conditions also read `スコアがN以上/以下/未満`, `直前にアクティブ/メンタルスキルカードを使用した状態` (`last_type`: the type of the card played before the one now being played; it carries over turns), `ボーカル/ダンス/ビジュアルターン(なら)` (`turn_type`), `Nターン目開始時` (`turn_eq`). Statuses added: `score_down` (パラメータ/スコア上昇量減少 N%), `bad` (不調 N ターン), `anxiety` (不安 N ターン), `slump` (スランプ), `whim` (気まぐれ), `metamorphosis` (メタモルフォーゼ(支度) value 1 / (披露) value 2); `<cond>状態でない場合、` reads as `非<cond>状態`; `固定体力消費N` is a `Consume` of 体力.

**Stage event text.** Events are read off the schedule popup by OCR, so they go through `normalise` like card text, at compile time (a stage saved with older noise compiles cleanly once `compile_rules.py --stages` or `ensure_compiled` runs it again). The noise it removes: the 集中 icon read as a backtick (`` `集中+10``), a turn-type word or letter glued in front of a resource (「ボーカルボーカル集中が…」, 「ビジアル集中が…」, `G消費体力減少`, `M集中`), a trailing 三/二/一 after ターン, simplified glyphs (减→減, 调→調, 状能→状態), `Nタン` / `(Nタ-)` for ターン, 「スキカー用数」 for スキルカード使用数. Event-only wording: 弱気N (`timid`), 手札減少N(Nターン) (`hand_down`), 気まぐれ/スランプ Nターン, 元気増加無効 Nターン, 消費体力削減N (`cost_cut`), 消費体力減少 Nターン (`half_cost`), `<status>状態の場合 / でない場合` (`buff` / `active` / `inactive`), 「直前に<メンタル|アクティブ>スキルカードを使用していた場合」 (`last_type`), 「体力がN%以上の場合」 (`stamina_pct`), 「集中2倍」 (`MulRes`), 「スキルカード使用数追加+1」 (`ExtraPlay`), 「除外にあるスキルカードを山札の一番下に移動」 (`Zone unremove`), 「スコア+N(M回)」 (= パラメータ+N(M回)), 消費体力追加N (`cost_add`), 「<family>効果のスキルカード使用不可（Nターン）」 (`no_tag:<tag>`), and 「ターン開始後」 as its own event (`turn_drawn`, after the draw; 「ターン開始時」 stays `turn_start`). Parser fixes from master data (docs/research/master-vs-ocr.md): a line ending in ・ joins the next, a lost 、 after 「…以上の場合」 comes back, and a 0 count in 「眠気を…に 0 生成」 is an icon. On the 氷渡香名江 stages 4–12 (49 events) this took the unknown events from 28 to 5; the 5 left are cut off or garbled on screen and stay `Unknown` (listed in each stage's `rules.partial`): 「…除外にあるスキル」 (stage 10 T12, cut), 「…消費体力減少三」 (7 T12, no turns), 「…スコア」 (8 T12, cut), 「好调状能了合スランプ」 (12 T17), 「以咚勺级了二」 (7 T14). `tests/exam/test_stage.py::test_kanae_stage_events_compile` holds them all. Stage 18 added: 「、タン開始」 for ターン開始 after a comma, the ■/□/◆ icons, and two schedule lines that came out swapped (「集中2倍集中が27以上の場合、」 → 「集中が27以上の場合、集中2倍」; only when the part before the condition is a whole effect ending in N倍 / +N / Nターン / N回 with no comma, since P item lines legitimately end in 「…の場合、」). 「ターン内にスキルカードをN回使用するごとに」 is `every_use` with filter `turn`: it fires on this turn's Nth, 2Nth… use (`State.turn_uses`), while the plain 「スキルカードをN回使用するごとに」 counts the whole battle. Stage 20 added: a P item's 「…の場合、」 that OCR put at the end of the item above (「固定元気+2場合、」 is dropped there, and 「使用した状態の<effect>」 gets its 「の場合、」 back), and the next row's type word after 「Nターン」 (「不調19ターンボーカル」). Arrows and emoji (U+2190–21FF, 2B00–2BFF, 2600–27BF but not ♪, 1F000–1FAFF) are icons OCR read as glyphs (「🙌低下状態無効」, 「スコア上昇↑量増加」); they go first, before the other rewrites. Also: a leading 「日」 before a resource or スコア/パラメータ (an icon, 「日パラメータ上昇量増加200%」); 「パラメータ1.5(集中効果を34倍適用)」 with its numbers swapped (the factor is the decimal one); a type word after a number (「集中+2ダンス」). At battle start the road agent logs every part the engine can't run as a 「未対応 …」 warning step, so a battle planned without an event or item shows in the run log; the schedule also drops a cut-off copy of the next row's event (「…4ターン後、次に」 under the row above). Stage 21 added: `∞ターン` reads as 99 turns (the rest of the stage); 「(レッスン|試験・ステージ)中に消費した体力のN%分パラメータ上昇」 is `score_pct` of `consumed_stamina`, the 体力 cards actually took off (cost not covered by 元気; an ASSUMPTION); 「除外にある消費体力がN以上のスキルカードを山札のランダムな位置に移動」 is `Zone unremove` with `src=cost`, `n=N`, `where=random`; a turn-type word glued to the end of any line is dropped. The P item tab is read over up to 5 screens (stops when a scroll no longer changes the text), so a 5th item is no longer cut off. Also 「日M集中」 / 「スコア上昇量M増加」 (icons read as 日 or a letter) and the condition read into the middle (「スコア上昇量集中が25以上の場合、増加300%」 → the condition first). When the item tab still cuts an item's text (the last item's lower lines sit below the read area), `complete_items` takes the text from `data/master/items.json` for the same item name, but only if that text starts with what was read and every master entry of that name agrees; the run logs 「P item …: cut off on screen, completed from master data」 as a warning (approved 2026-12-09: official data may fill gaps the screen cannot show). Stage 22 added: 「眠気を捨札に生成」 (`gen_sleepy` to `discard`), 「山札か捨札にあるトラブルカードがN枚以上」 (`pile_trouble_ge`), 「トラブルカードを除外に移動」 (`Zone remove_trouble`: every trouble card in deck and discard), 「除外にあるスキルカード(SR,SSR)を山札の一番下に移動」 (`unremove` with `src=rarity`), 「集中がない場合」 (`inactive`), and 「アイドル固有Pアイテムの発動回数+1」 parsed as a no-op (ASSUMPTION: the idol's own item only fires at stage start). OCR: 「(3タ)」 for (3ターン), a ` inside a word (使`用数), a trailing ×国. On the item tab an effect line such as 「眠気を捨札に生成」 is no longer taken for an item name (`loose_name` rejects lines ending in a verb like 生成/移動/上昇). Stage 24 added: 「手札をN枚まで選択し、山札の一番下に複製」 (`Zone copy_hand_bottom`, a choice point: Exam engine, Choice points). In the battle it opens a 選択 popup (「スキルカードが選択されていません」, キャンセル / 決定; 決定 does nothing until a card is picked): `wait_ready` (and `open_idol` on a resume) calls `pick_choice`, which taps one of the small card tiles in a row under the popup's message (x 105 + 110·k, y ~342; the big dimmed cards below are the battle's hand and ignore taps), then 決定. Which card is decided before the mirror plays (アイドルへの道 battles, step 5: `decide_choice`), and `choice_tile` finds its tile (the tiles are the hand left after the play, in the mirror's hand order); the game and the mirror then hold the same copy. Without a pending choice (a resume before the battle is set up) it takes the first tile. OCR: a trailing 三/二/一 after +N, and Latin letters with marks (ş, č) dropped as icon noise. A next row's turn header glued on as 「…+105タ-目…」 is cut at the 「Nタ-目」 (the digit before it belongs to the header). A condition read into the middle of a word (「スキルカー好印象が24以上の場合、ド使用数追加+1」) moves to the front and the word joins back up; a trailing 「三X」 or one icon glyph after +N or N% (「+1国」, 「80%国」) or a 三/二/一 after a closing verb (上昇三) is dropped, a lost 、 after ターン開始時/終了時 comes back,, and so are 「(A)」 before アクティブ, 「(M)」 before メンタル and 「@」 (a rarity such as 「(R)」 stays).

`parse_stage_text(text or lines)` reads a P item's whole description or a stage event. `試験・ステージ開始時、…` (also `試験開始時`, and P図鑑's `レッスン開始時`) becomes `StageStart`, each `Nターン後、…` part inside it counted from turn 1 (not nested); an event-led text (`[<cond>なら、]<event>、[<cond>の場合、]…`, no 以降 needed) becomes a permanent `Trigger`; anything else parses as card text. `(試験・ステージ内N回)` / `(レッスン内N回)` / `(プロデュース中N回)` set the trigger's limit and `(開始Nターンの間有効)` its `until` (last active turn from the stage start). `【ダンスレッスン・ダンスターンのみ】` reads as `ダンスターンなら、`, and `<card name>使用時/後、` is an event on that card. The P図鑑 OCR glues `+1` to `6ターン後`; the parser splits them. On the 2026-12-08 catalogue 305 of 522 P items parse fully; most of the rest are produce-only (獲得時, おでかけ) or OCR damage.

Coverage on the 2026-12-08 catalogue (912 cards, 2,585 lines): 98.4% of lines, 97.6% of cards fully parsed; センス 99.3%, ロジック 97.7%, アノマリー 95.3%, フリー 100%. What is left is mostly text the scrape cut or scrambled (`アクティブスキルカードのパラ`, `成長：直接効果で強気になった`), not grammar.

### Exam rules: the compiled rule language

The user-facing rule: cards and stage text are not kept as Japanese that is regex-parsed at runtime. The parser above runs once, in the compiler; its dataclasses are written down as JSON rules, and the engine loads those.

**Schema.** An effect is an object with `do` (the dataclass name in snake_case) and its non-default fields; a condition is an object with `test` (`Cond.kind`) and its fields. Nested effects (`then`, a growth's `event` and `mods`) are the same shapes, lists for tuples. The mapping is generic over the dataclasses in `effects.py`, so a new field or effect class needs no change in `rulelang.py` (a field may not be called `do`). `from_rule(to_rule(x)) == x` for every rule.

| `do` | fields (defaults omitted) | readable |
|---|---|---|
| `score` | value, times, focus_mult, good_mult, enth_mult, fp_pct (% of 累積全力値), per_used [n, inc] | `score 5x2 (focus x1.5)` |
| `score_pct` | res (or consumed_genki / consumed_stamina / fullpower_total), pct | `score 120% of impression` |
| `gain` / `consume` / `set_res` / `mul_res` / `convert` | res, amount, mot_mult, fixed, per_used, turns / res, amount / res, value, half / res, factor / src, pct, dst | `gain genki +5 (fixed)`, `consume focus 2`, `halve genki`, `multiply impression x2`, `gain focus +50% of good` |
| `heal` / `lose_stamina` | amount, pct_max / pct_max | `heal 4`, `lose 10% of max stamina` |
| `buff` | kind (half_cost, cost_cut, boost_X, gain_X, add_X, score_boost, score_down, bad, anxiety, …), value, turns | `buff boost_impression 100 for 3 turns` |
| `draw` / `extra_play` / `extra_turn` / `stance` | n / n / n / kind, level | `draw 2`, `plays +1`, `turns +1`, `stance strength2` |
| `zone` / `card_mod` / `repeat_next` / `next_cost` | op, n, src, where, name / scope, field, delta, limit / n, active_only, uses, turns / value, uses | `zone hold_self`, `mod active param +4 (max 3)` |
| `if` | cond, then | `if focus>=3: [score 2x3; gain focus +4]` |
| `delayed` | turns (1 = next, −1 = last turn), then, at_end | `in 2 turns at turn end: score 2x3` |
| `trigger` | event (turn_start, turn_drawn, turn_end, use, used, every_use, gain, stance_enter, move, …), then, filter, n, limit, turns, cond, until | `whenever turn start, if good>0 (max 1): score 6` |
| `stage_start` / `growth` / `replay` | then / event (a trigger), mods / event, limit, per_turn | `at stage start: …`, `growth, whenever …: mod self param +5` |
| `unknown` | text: what the parser could not read | `?「…」` |

Conditions (`test`): `res` (res, op, value; also `score`), `active` / `inactive` (res), `stamina_pct`, `stance` (name, value = level or 0, negate), `turn_type`, `last_type`, `turn_ge`, `turn_eq`, `turns_left_le`, `last_turn`, `trouble_ge`, `removed_ge`, `pile_ge`, `stance_count`, `stance_changes`, `fullpower_total_ge`, `hand_named_ge`, `clear_pct_le`, `never`. Readable: `focus>=3`, `good>0`, `not stance=fullpower`, `vi turn`.

**Card DB** `server/gk/exam/rules/cards.json`, one entry per P図鑑 name (a rule per line, for readable diffs):

```json
"リアクションの基本": {
 "plan": "センス", "type": "active", "rarity": "N", "upgraded": false,
 "cost": {"stamina": 2},                      // also "direct": true (red cost), "resources": {"focus": 1}
 "flags": ["once"],                            // once, unique, start_in_hand
 "use_if": [{"test": "res", "res": "focus", "value": 3}],
 "rules": [{"do": "score", "value": 5, "times": 2}],
 "rule_text": "cost 2\nuse if focus>=3\nonce\non use: score 5x2",
 "source_text": ["集中が3以上の場合、使用可", "パラメータ+5(2回)"],
 "status": "ok", "icon": "icons/card/0005.png"}
```

`status`: `ok` (the parser read every line), `partial` (some text stays as `unknown` rules; the engine skips them), `override` (hand-written). `rules/items.json` holds the P items the same way (`plan`, `rarity`, `upgraded`, `rules`, `rule_text`, `source_text`, `status`, `icon`). On the 2026-12-08 catalogue: cards 912 = ok 889, override 21, partial 2 (グーチョキパーデポン(+): the scrape cut the 成長 line); items 517 = ok 306, partial 211 (mostly produce-only text).

**Overrides** `rules/overrides.json`: name → a rule list (replaces `rules`) or an object of fields to replace (`rules`, `use_if`, `cost`, `flags`, …); keys starting with `_` are notes (`_why`). They are applied by the compiler (the entry gets `status: "override"` and a fresh `rule_text`) and again by `load_cards()`, so an edit takes effect without a recompile. Today's overrides fix OCR damage (lines reordered, merged or cut), usually by mirroring the `+` card.

**Compile step.** `tools/exam/compile_rules.py` (docs/setup.md, Exam rule DB) runs the parser over zukan.json and writes the DB. `test_db_matches_the_parser` fails while `cards.json` is stale, so a parser change ships with its recompiled DB.

**Stage configs** are compiled when saved or loaded: `compile_stage(config)` adds a `rules` section (below, Exam emulator); the road agent calls it before `save_stage`, the gateway calls `ensure_compiled` on a posted config whose `rules` are missing or stale (`rules.source` is a hash of `events`, `items` and `custom`), and `compile_rules.py --stages` recompiles saved ones. `rulelang.stage_rules(config)` reads the section back as (turn → effects, [item effects], name → customised `Card`); it refuses a config whose text no longer matches its rules.

**Runtime never parses text**: `sim`, `search`, `stage` (the emulator), the road mirror and `tools/exam/fidelity.py` load cards with `load_cards()` (rule DB) and stages with `stage_rules`; `sim.add_stage` takes effects (or JSON rules) and raises `TypeError` on text. `test_compile_stage_and_play` breaks every parser entry point and plays a compiled stage to the end.

### Simulator

`crates/gk-exam` (`gk_py.PyExam`) is the single battle simulator; `server/gk/exam/sim.py` is a thin Python facade over it (no duplicate pure-Python rule interpreter). `State` owns a live `PyExam` handle with direct pass-through scalar properties and dirty-tracked container proxies (`deck`, `hand`, `tbuff`, `pct`, `triggers`, `delayed`, `cards`, `drinks`, etc.) flushed automatically before any Rust execution call or `State.copy()` / `State.to_exam()`.

`new_state(deck, turns, stamina, rng, lib=)`: `turns` is each turn's parameter multiplier (a stage turn showing 1899% → 18.99), so `len(turns)` turns. Card instances are ids into `state.cards`; per-instance changes live in `state.mods` (param, times, cost, genki) and 強化 swaps the instance to the `+` card from `lib`. Actions are a hand card's instance id, a P-drink slot (`DRINK_BASE - slot`), or `REST` (−1). `apply` plays, drinks, or rests and sets `turn_over` once no plays are left; `end_turn` runs the turn end and the next turn's start; `close_turn` is the turn end alone (`end_turn` = `close_turn`, then the next turn's start unless the battle is over; it returns whether a next turn starts); `step` does both. `trace_fired(s, True)` / `take_fired(s)` expose optional zero-overhead Rust attribution of fired triggers, delayed effects, and 好印象 turn-end hits for offline `fidelity.py` / `divergence.py` runs. `State.copy()` and `_rust.state_to_exam(s)` clone the underlying `PyExam` directly without JSON serialization.

Rules modelled. The score, cost and status rules follow the replay-calibrated open-source engine [gakumas-tools](https://github.com/surisuririsu/gakumas-tools) (`packages/gakumas-engine/engine/Executor/resolvers.js`, `TurnManager.js`, `BuffManager.js`, `constants.js`, read 2026-12-08) and the wikis ([wikiwiki 強化/低下状態一覧](https://wikiwiki.jp/gakumas/強化/低下状態一覧), [gamerch トラブル](https://gamerch.com/gakumasu/856785)). What the road traces confirm is marked in the assumptions list.

- Turn start (the "turn-start phase"): a running 全力 ends and 全力値 ≥ 10 enters 全力 (−10); due `Delayed` effects, events and `turn_start` triggers (「ターン開始時」); draw 3 (+ `extra_draw`, − 手札減少) (turn 1 draws at least every レッスン/試験開始時手札に入る card, which sit on top of the deck). Entering 全力 then adds one play and moves the 保留 cards to hand. Under 気まぐれ (from turn 2, not on effect draws) each hand card then gets a 体力 cost for this turn drawn uniformly from master data's 18 candidates (1–15, with 7, 8 and 9 twice; `WHIM_COSTS`, `State.whim`). Last, `turn_drawn` triggers (「ターン開始後」, so their draw can overflow the hand). Statuses gained anywhere in this phase tick at the turn's end. Hand max 5; a draw over that goes to the discard. An empty deck reshuffles the discard.
- One card per turn; `スキルカード使用数追加` adds plays. REST heals 2 and ends the turn.
- A card is playable when its 使用可 conditions hold, its resource costs are there, and its 体力 cost ≤ 体力 + 元気 (direct/red cost: ≤ 体力). Cost = max(0, ceil((base + mods, or 気まぐれ's cost, or `NextCost`) × 指針 (強気 ×2, 温存 ×0.5 / ×0.25, のんびり ×0) × ½ under 消費体力減少 × 2 under 消費体力増加) − 消費体力削減 + 消費体力追加). Normal cost takes 元気 first, then 体力; direct cost only 体力. 強気2 also takes 1 体力 for every card used.
- Played cards go to the discard, or to the removed pile when once (レッスン中1回).
- Hit (nothing when the base ≤ 0, or under スランプ), rounded up: `v = ceil(base + ceil(集中×(1+集中強化))×mult + 熱意×mult)`; `v = ceil(v × (1 + (0.5 + 0.1×好調turns if 絶好調) × 好調mult) × 指針 × (1 + Σ増加%) × max(0, 1 − Σ減少%) [× 0.75 in メタモルフォーゼ(支度) / × 1.25 in (披露)] [× 0.667 under 不調])`; points = `ceil(v × turn multiplier)`.
- 元気 gain = (amount + やる気×mult [× 0.67 under 不安], unless 固定) × (1+元気増加量増加) + 追加, rounded up; 元気増加無効 blocks it, but not 固定元気. Other gains use their own 増加量 buffs the same way. メタモルフォーゼ: 集中/好調/絶好調 gains (> 0) get +1 in (支度) and −1 in (披露), before the buffs.
- Turn end: due end-of-turn `Delayed`, `turn_end` triggers, then 好印象 scores as a hit of 好印象 × (1+好印象強化) (so 集中, 好調, 指針 and the rounding apply), once more per 好印象追加発動 stack; the hand is discarded; turn statuses tick down: 好調, 絶好調, 好印象, the turn buffs and each % buff with turns go down 1, except one newly applied (from 0) during the turn outside the turn-start phase. Turns added to a running status tick the same turn. 熱意 resets. メタモルフォーゼ(支度) becomes (披露) once ⌊turns/2⌋ turns have ended. The exam ends after the last turn, whose end does not tick (master flow, per hiro-gakumas-hero).
- Triggers (`以降…`) fire on turn_start, turn_end, use/used (any, active, mental, effect family, self), every N uses, direct gains of a resource (≥N), stance entered/changed, 全力 ended, card removed, REST, 体力 paid for a cost, card moved to hand/保留. `N回まで` and `のNターンの間` limit them. 成長 is a trigger registered at exam start that changes its own card.
- 指針 (アノマリー): 強気 / 温存 at levels 1-2 (the same 指針 again steps up), 全力, のんびり. Leaving 温存 gives 熱意 +5 and a play (level 2: 熱意 +8, 固定元気 +5, a play); leaving のんびり gives 固定元気 +5, a play and 熱意 +10 (not when going to 全力). 全力 holds until the next turn start; のんびり cannot go to 温存.
- 低下状態無効 blocks a status add by its type, whatever the source (a card's own 元気増加無効 spends a stack too): 不調, 不安, スランプ, 気まぐれ, 弱気, 手札減少, パラメータ上昇量減少, 消費体力増加, 消費体力追加, 元気増加無効 and the card-use bans (アクティブ / メンタル / all / 「<family>効果のスキルカード使用不可」 = `no_tag:<tag>`) (`DEBUFFS`, the list from hiro-gakumas-hero; the reductions of 好調/集中/好印象/やる気/全力値 in it are not effects here), plus each 眠気 generated.
- 「除外にあるスキルカードを山札の一番下に移動」 moves every removed card (the master effect's pick range is All), the first removed lowest; a 眠気 among them counts as a trouble card again.
- 「集中2倍」 is a direct multiply (`MulRes`): no 集中増加量 buff, no メタモルフォーゼ ±1 and no gain trigger (hiro adds ceil(‰ × 集中) as a fixed add from the gimmick).

- P drinks (`State.drinks`, compiled in `server/gk/exam/rules/drinks.json` from `ProduceDrink.yaml`; 28/29 master drinks ok, 32/33 entries incl. zukan OCR aliases): each unconsumed drink slot `k` is a legal action encoded as `DRINK_BASE - k` (`-2, -3, …`; never colliding with `REST = -1` or card instances `≥ 0`), deduplicated by name in `legal_actions`. Using a drink consumes its slot, runs its compiled `rules` with `direct=False` (does not trigger `直接効果で`), and does **not** spend `plays_left` or count as a card use.
- **Live lesson targets.** A confirmed lesson pick survives an empty SELECT row. The handoff matches a prebattle turn counter's standalone numbers (event `lesson_clear_hints`) against the normal and SP CLEAR values for that week. A matching `PERFECT上限UP` transition supplies the exact new cap. When that display is missing, the master PERFECT includes the observed Challenge item bonus from `setup_challenge_equipped` or the P-item list. The handoff records `lesson_limit_up`, `perfect_from_master`, `stamina` and `max_stamina` in `last_battle_spec`. The pile reader can raise a master-derived cap for freshly seen Challenge items. Each produce battle gets a separate trace unless a matching in-progress battle is resumed. SKIP taps require one enabled SKIP label outside a dialog, and the regular turn-end dialog handler confirms the action.
- **Week recovery.** A new live run starting at a lesson after transitions or event choices can recover the week, HP, selected stat and SP status from the immediately preceding stopped live run within ten minutes. This requires matching idol, plan, scenario and difficulty, a known lesson week and a lesson pick followed by SELECT and a stopped transition. Within a run, advance a stale week by one only when the calendar agrees with the previous confirmed action, a reward followed it, and the next confirmed action is a lesson in a scheduled lesson week.
- A Produce lesson sets `State.is_lesson`, `clear_score` and `perfect_score`. A card, drink or end-of-turn 好印象 effect reaching PERFECT ends the battle immediately. The engine preserves current stamina and checks `clear_pct_le` against CLEAR. Race and beam search consider legal P-drinks alongside cards and SKIP. Interior heuristic and distilled rollouts suppress voluntary drinks so a simulated continuation cannot silently consume the inventory the root action chose to keep.
- **Lesson drink forecast.** `gk_py.produce_drink_reserve(lib, spec_json, deals=8, seed0=5000, workers=1, model=None, master=None)` takes the same upcoming-exam JSON as `produce_rank_drinks`. It returns `exam_kind`, `offer_weeks`, `capacity`, `deals` and parallel arrays `drinks`, `exam_values`, `drink_values`, `replacement_chance`. Rust `gk_produce::pick::drink_reserve` compares the full inventory to each inventory with one slot removed, using the same draws for each upcoming exam simulation. It applies the Legend midterm or final score curve to each score before averaging differences. Negative marginal values become zero, since a drink can be left unused. Divide by 2.1 評価値 per raw stat point to get `exam_values`. This estimates score value with the current deck and upcoming stage. It omits future deck changes, rank bonuses and the risk of missing the pass line.
- **Future rewards.** Count this lesson's reward plus scheduled `legend_lesson` rewards before the next exam. Exclude optional outings, shop purchases and support triggers. If overflow is possible, draw 64 deterministic sets of future offers from the simulator's plan and free drink pools with standard rarity weights. Each week contributes one best-of-three drink, priced individually against an empty inventory on the same exam deals. For each held drink worth V, take the capacity-th strongest value T among all other drinks and future picks (zero with spare room). The mean of max(0, V − T) gives `drink_values`, and the fraction with T > V gives `replacement_chance`. This approximation fixes the other slots' values at lesson entry. It does not model interactions among future drinks.
- **Lesson objective.** `BattleUtility.drink_values` is an optional list of nonnegative finite numbers, indexed by the original slots. Consumed slots become empty without reindexing. Live handoff and the simulator recalculate for each lesson. With a forecast, the search adds the remaining slots' values to the lesson score capped at PERFECT, or at CLEAR if only CLEAR is known. Below CLEAR the projected raw stat gain is max(10, floor(score / 2)), as in the emulator. With neither target known it uses raw score. It gives no extra tier bonus, and a one-millionth point per held drink breaks ties. Without a forecast the legacy tier objective still uses `drink_weight`. Midterm, final and Road objectives are unchanged.
- **Produce lesson SKIP.** The weekly planner overrides the lesson HP weight to zero. In this mode, only a simulated PERFECT gets a finish bonus below 0.1 point. `gk-exam::search::lesson_outcome` compares effective HP after the capped +2 per unused turn, then an earlier finish, then fewer card plays, in that order. This applies to race and beam search with either heuristic or distilled rollouts. SKIP (`Action::Rest`) uses the engine’s normal +2 HP capped at max, Skip triggers, end-of-turn effects and loss of remaining plays. It gets no unconditional bonus. With hidden draws, a leading SKIP in CRN racing keeps competitors within 0.1 point for up to 32 paired rounds subject to the existing budget, reducing premature elimination after a few lucky draws.

Not modelled yet (counted in `state.skipped`): 再演 (`Replay`), `Unknown` lines (including 初星スペシャル青汁X), Zone ops gen_named / play_held / play_random_hand, triggers on "Nターンごとに". 気まぐれ's real costs are not read off the hand, so the road mirror (and fidelity.py) drop the engine's drawn costs at each new turn and use the normal ones.

### Stages: events, P items, 応援

```python
s = new_state(cards, mults, stamina, rng, lib=lib, start=False)
events, items, custom = rulelang.stage_rules(compiled_config)     # or compiler.compile_text(text) per text
add_stage(s, events={3: (If(...),), 5: (Trigger(...),)}, items=[item_effects, …],
          turn_types=["vo", "da", "vi", …], extra_draw=1, now=0)
begin(s, rng)            # turn 1's start; skip when now ≥ 1 (a mirror of a battle already running)
```

- `events`: absolute turn → that event's compiled effects (never text), run at that turn's start (after the last turn end's ticks, 好印象 included) and before `turn_start` triggers and the draw; conditions are checked then. `以降、…` events install a permanent trigger.
- `items`: each P item's compiled effects (`compile_text` → `parse_stage_text` at compile time). Event-led items are triggers from the stage start; `試験・ステージ開始時` runs at turn 1's start and each `Nターン後` part at turn 1+N.
- `turn_types` feeds `ダンスターンなら` (`sim.turn_type(s)`); ターン追加 extends it with the last type.
- `extra_draw`: a permanent 応援 drawing that many more cards every turn start.
- `now`: the last turn whose start already happened. Scheduled parts at or before it are dropped as already applied (the mirror syncs those statuses from the screen); triggers are installed as of their turn. Item trigger limits already used up cannot be told from the text, so a caller that knows should leave that item out.

Everything lands in `state.delayed` / `state.triggers`, so `search.evaluate` rollouts play the events out and value resources near an event threshold without special cases (`tests/exam/test_stage.py::test_search_sees_event_thresholds`).

Statuses for a mirror: put パラメータ上昇量減少 in `pct["score_down"]` as `((20, turns),)`. Reductions sum and multiply as (1 − Σ%), separate from パラメータ上昇量増加's (1 + Σ%); the live check (Vi 1905%, 減少20%, 好印象 33: 好印象の260%分 previewed 1315 ≈ 33×2.6×19.05×0.8) fits.

### Master data

`tools/exam/masterdata.py` fetches the game's master data ([gakumasu-diff](https://github.com/vertesan/gakumasu-diff), pinned commit, below) and extracts `<data dir>/master/road.json` (the アイドルへの道 schedules, stage P items, rivals, ExamSetting constants and the road's exam configs), `cards.json`, `items.json`, `drinks.json` (each card / P item / P drink with its text rendered from the typed descriptions), `customs.json`, and `produce_hajime_legend.json` (static 定期公演『初』 レジェンド produce masterdata). Nothing in git holds the data. Facts about it: `tools/exam/mastercache.py` checks that the pin is what the client runs: the client keeps each master table as `<MD5(table)>_<hash>` in its LocalLow save directory, rewrites only the tables that changed, and the newest gakumasu-diff commit whose changed tables were all rewritten after the commit before it is the client's version. The rows stay unreadable (keys come from the MasterGet API only; docs/display.md).

- Road schedules are keyed by plan family and variant, not idol: `exam_lesson_buff` (集中), `exam_parameter_buff` (好調), `exam_review` (好印象), `exam_card_play_aggressive` (やる気), `exam_concentration` (強気) and `exam_full_power` (全力), variants `0001` / `0002` (10 of the 12 exist on 1d29cc81). Rows are `p_exam_gimmick-tower_001-<family>-<variant>-stage_<N>` in ProduceExamGimmickEffectGroup: start turn, priority (at most one event a turn, the lowest priority), field condition and the text. 氷渡香名江 (センス/集中) is `exam_lesson_buff-0002` on every stage we saved.
- The dump does not say which schedule an idol's stage uses (TowerLayer / TowerLayerExam are empty), so `match_stage` compares the events read with every schedule of that stage number: each read event against the master event on its turn or a neighbour (difflib ratio after `normalise`, to the 4th power, since the families differ by one word: 集中 / 好印象 / やる気), and each master event after `from_turn` by whether a read matched it. The best needs ≥ 0.6 and a lead of 0.1; on the 15 saved stages it scores 0.77–1.0 with a lead of 0.15 or more. With no events read, the idol's binding (the schedule most of its other saved stages matched) is taken. A config without a stage number (a replay picked on the map, saved as `<idol>-x.json`) is compared with every stage of every schedule.
- Rivals are per idol and family (`p_npc_group-tower_001-<idol>-<family>-stage_<N>`): place, scoreMin, scoreMax. 3★ needs 1st place, so the target is 1st's scoreMax + 1.
- Stage P items are `pitem_tower_001-<family>-<slot>-stage_<N>`, the slot being the variant.
- Exam configs (`exam_configs`, 165 on 1d29cc81). Each ProduceExamBattleConfig row `p_exam_battle_config-tower_001-<Vo>_<Da>_<Vi>-<VoEx>_<DaEx>_<ViEx>-turn_<T>` gives the 審査基準 criteria (vocal, dance, visual). It also names a ProduceExamBattleScoreConfig curve of 16 points, each a parameter with its vocal, dance and visual ‰. The turn variants share both, so the key drops `-turn_<T>`. The dump does not say which config a stage uses. `gk.exam.stagepct` finds it (Memory sets, The stage %). The offline memory-set ranker computes every set's % from these configs. The user approved this use on 2026-12-09.
- 定期公演『初』 レジェンド produce masterdata (`produce_hajime_legend.json`, loaded by `gk.exam.produce_master`): extracted from `Produce` (`produce-006`), `ProduceGroup` (`produce_group-001`), `ProduceSetting` (`p_setting-6`), `ProduceGrade`, `ProduceLegendProduceCard`, `ProduceStepLesson`, `ProduceStepLessonLevel`, `ProduceStepAuditionDifficulty`, `ProduceExamBattleConfig`, `ProduceExamBattleScoreConfig`, `ProduceExamBattleNpcGroup`, `ProduceExamGimmickEffectGroup`, `ProduceStepEventDetail`, `ProduceStepEventSuggestion`, `ProduceEffect`, `IdolCard`, and `Character`. Holds scenario metadata (18 weeks, midterm week 10, final week 18, stat cap 3000, AP cost 20, F–SSSS rank thresholds, legend card pools), the 18-week schedule, 5 レジェンドレッスン tiers (8 turns, normal/SP clear & perfect thresholds and per-family turn-4 gimmicks), all 18 midterm/final exam battle configs + score curves + 28 rival groups + 149 audition difficulty links + turn gimmicks, 相談/特別指導 costs, all 132 `produce_006` event choice outcomes (お出かけ early/final, 授業 early/middle/final), and all 167 idol cards (plan, specialty, Vo/Da/Vi bias, signature card & P-item, audition difficulty link). `gk.exam.produce_master` exposes `load_hajime_legend()`, `week_schedule()`, `lesson_spec()`, `exam_spec()` (with `target_score()` and exact curve `score_mults()`), `consult_cost()`, `event_choice_effects()`, `idol_plan()`, and `rank_for_score()`.

**Master data check and clean event substitution.** (P-item names and texts are an exception to "the agent plays from what it reads": they come from master data once resolved, OCR names resolve to masterdata above.) Without `<data dir>/master` (or with action param `master_check` = 0), the live agent plays purely from what it reads on screen (hardened by `effects.normalise()` against stray leading OCR icon glyphs, inline `(A`/`(M` badges, trailing `三`/`E`/`X`/`=` noise, and mid-effect interleaved conditions). At battle start `master_check` matches the read schedule against `$GK_DATA/master/road.json`, logs the fit and each disagreement as `master check:` steps (turns the screen did not show, such as turn 1, as warnings), and saves what master data says under `reference`. When the extract matches the pinned commit (`master.stale(road) is None`), the stage number agrees (`config["stage"] == reference["stage"]`), and the match confidence is high (`reference["score"] >= 0.85`), `master.apply_stage_events` substitutes the clean `reference["events"]` into `config["events"]` before `compile_stage`, preserving the original OCR read in `config["events_ocr"]` (which `match_stage` and `reference` still compare against) and logging every replaced, filled, or dropped turn. When `master.stale(road)` is non-None (e.g. after a game patch before the pin is bumped), or when fit is below 0.85 or the stage number is unknown/mismatched, `master_check` warns and keeps the OCR events untouched. Its `rivals` also validate the battle `target` (アイドルへの道 battles, step 3). Offline studies may also use `with_reference(config)` regardless of fit (`tools/exam/replay.py --reference`, `tools/exam/fidelity.py --reference`).

`reference(config, match, road)` builds the block: `source` (gakumasu-diff commit), `schedule`, `stage`, `score` (the fit), `notes` (each disagreement), `missing` (master events on turns the read cannot hold: turn 1 and the current turn), `events` (master text, absolute turns), `items` (the stage's P item lines), `rivals` ([{place, min, max}], 1st first) and `target` (1st's max + 1). One field of it feeds the live run: the rival ranges check the battle `target` read off earlier results, and replace it when it falls outside them (アイドルへの道 battles, step 3); the target is a goal for the search and the memory-set ranker, not a rule the mirror plays. `with_reference(config)` gives a saved config its reference events, for offline studies only: `tools/exam/replay.py --reference` and `tools/exam/fidelity.py --reference`. The stage 19 study below ran on the back-filled events, so to repeat it use `--reference` (its turn-1 手札減少 trigger is not on screen yet). On 2026-12-08 after this change both ways end on 497,027, not the study's 388,462: something since the study moved it, the events did not.

The schedule popup never shows turn 1's event or the current turn's (the screen has 「現在Nターン目」 and then only 「Nターン後」 rows; the battle's left column shows only the next event), so none of the 16 saved stages has a turn-1 event in `events`. Master data has one for stages 4, 5, 6, 7, 9, 10, 16, 17, 18 and 19 (stage 16 気まぐれ, 17 眠気, 18 スランプ after each active card, 19 手札減少 on each removal, 10 固定体力消費3 under 好調), and a turn 2 for stage 6; the read also had stage 18's 「ターン開始後、スキルカードを引く」 at T2 for T3, and stage 10's T11 / T12 and stage 11's T11 as copies of the next row. A turn-1 event shows on a battle screen only through its effect in the status list (stage 16's 気まぐれ at T1, stage 18's スランプ from T2), which the mirror syncs anyway. The screen path for it is the stage setup's 応援/トラブル icons (アイドルへの道 battles, Setup events).

History: a first version (2026-12-08, `apply_master`) put master events, `rivals` and `target` into the live config. That broke the rule above; `tools/exam/master_stages.py --write` moves such files back (the read from `events_ocr` into `events`, the rest under `reference`).

#### OCR names resolve to masterdata

Every name the live agent OCRs is a *query*, never a value: it snaps to the closest masterdata entry and the agent carries the canonical name (and id) forward. The raw string is never kept as a card / P-item / P-drink name (user decision, 2026-12-12; docs/handoff.md, OCR / accuracy decision). The core is `crates/gk-produce/src/resolve.rs`; `server/gk/exam/resolve.py` is its Python facade.

- **One spelling.** A card, P-item or P-drink has one canonical spelling everywhere in produce state (deck, items, drinks, picker candidates, battle specs, rule-DB lookups): its **master name**, with the master's full-width characters (`POW！`, `お姉ちゃんだもの！`, `コール＆レスポンス`, `ハッピー♪+`). Every master name is a key of the rule DB the engine loads (`server/gk/exam/rules/*.json`). The rule DB also keeps the zukan OCR spellings as extra keys (105 cards, 63 items, 4 drinks: `POW!`, `ハッピー♪ +`, `步`, `気分転换`, `全カサポート`, `アイスコーヒ一`); each carries `alias_of: <master name>` (written by `compile_master` / `compile_master_drinks`: a zukan name paired with a master name, or a zukan leftover whose compiled rules equal exactly one master entry's, the closest name among several; `パラメータ+13` and four tower ポーチ items stay unlinked). `gk_rules::RuleAliases::load(rules_dir)` reads them. Three things map an alias to its master name: the resolver (`add_rule_aliases`, below), `gk.exam.resolve.rules_canonical` (a read that already is a rule-DB key, exactly or up to NFKC width / spaces, is its canonical name without resolving), and `ScreenCatalog::with_aliases` (the pickers' and offers' fuzzy matcher still matches the alias spelling on screen but returns the master name; `PyLibrary.from_dir` builds the catalogue that way). Before 2026-12-12 the resolver returned `POW！` while the pickers returned `POW!`, so `upgrade_card` / `delete_card` never found the card and a partial picker grid counted it twice.

- **Catalogs.** `MasterResolver::from_dir($GK_DATA/master)` indexes `cards.json` (`card`), `items.json` (`item`), `drinks.json` (`drink`) and the idol cards of `produce_hajime_legend.json` (`idol`: `full_name`, with the card title as an alias). `supports.json` (`support`: every support card) and `memories.json` (`memory`: the pre-made memory gifts; `memory_ability`: every rollable memory ability, keyed by its effect text; see Support card and memory catalogs below) load the same way when present. The `event` catalog has no extract yet; a caller registers it (and may replace any other) with `set_catalog(kind, [{id, name, plan, rarity, desc, aliases}])`, and until then resolving it returns `None`. Each entry's name and description are folded once at load (about 50 ms for all four).
- **Fold.** Full-width ASCII → ASCII, `（）` → `()`, whitespace and `/・「」【】『』、。` dropped, every dash and the kanji 一 after kana → ー, katakana → hiragana, voiced / semi-voiced kana → plain (ぼ → ほ), small kana → large (ゃ → や), and look-alikes merged (力 → か, 工 → え, 口 → ろ, 二 → に, 夕 → た, 卜 → と, 八 → は, 三 → み). A trailing `+` / `＋` is split off as the upgrade flag.
- **Score.** Name similarity = 0.85 × max(Ratcliff–Obershelp on the folds, fuzzy-substring score for a truncated read) + 0.15 × Ratcliff–Obershelp on the unfolded text (breaks ties the fold merges). With a description read too: 0.7 × name + 0.3 × description. A query of 6+ folded chars is also tried as a description fragment (0.92 × fuzzy-substring score against the entry's description, 「試験・ステージ」 read as 「レッスン」); it wins when it beats the name score (`matched_by: description`). The fuzzy-substring score is 1 − (edit cost of the query against the best substring) / query length, a skipped description char costing 0.5 (OCR drops chars) and a wrong or extra char 1. Upgrade-state mismatch −0.03; a `prefer_ids` entry +0.03.
- **Aliases.** `MasterResolver::add_aliases(kind, [(alias, canonical name)])` adds spellings to the entries with that name (folded and raw, so an alias read verbatim scores 1.0, `matched_by: exact`); `add_rule_aliases(&RuleAliases)` registers every rule-DB `alias_of` for cards, items and drinks. Without it `步` (zukan OCR of `一歩`) snapped to the trouble card `眠気` at confidence 0.
- **Constraints** (`Constraints`): `plans` (フリー and plan-less entries always pass), `rarities`, `upgraded` (hard; otherwise the read's `+` is a soft hint), `ids` (plausible set), `prefer_ids`. A filter that leaves no candidate is dropped (`relaxed: true`). **A plan only breaks near-ties**: a query with `plans` is resolved without them too, and the unconstrained winner takes over (`relaxed: true`) when it scores more than `PLAN_TIE_MARGIN` (0.05) above the plan's pick, or when it is a verbatim exact match (`name_score` 1.0) and the plan's pick is not (`気分転换` with plan センス once gave `気合十分！` at 0.44; now `気分転換`). A cleanly read name also outranks the other guessed constraints: if the constrained winner is not a folded-exact match but an entry outside the filters is, that entry wins (`relaxed: true`).
- **Result** (`Resolution`): `kind`, `id`, canonical `name` (with `+`), `plan`, `rarity`, `desc` (master text), `upgraded`, `confidence` (0..1), `name_score`, `desc_score`, `matched_by` (`exact` = folded-equal, `name`, `description`), `low_confidence` (`confidence < 0.6`, `LOW_CONFIDENCE`), `relaxed`, `runner_up` (`[id, name, confidence]`). `None` only when the catalog is empty or the read folds to nothing; garbage still snaps (with `low_confidence`).
- **Lists** (`resolve_list(kind, rows, constraints, unique)`): each row is `{text, desc}`. A row that resolved as a description fragment, or a low-confidence row whose text occurs (score ≥ 0.85) in a confidently listed entry's description (a wrapped tail line such as 「外に移動」), becomes `role: description` with `of_index` = that entry (nearest preceding on ties). When the list cannot repeat (`unique`, default for P-items; cards and drinks may repeat), a second row of the same entry family (same folded base name, so the base and `+` copies count as one) becomes `role: duplicate`, and the kept row takes the `+` resolution.
- **Python** (`gk.exam.resolve`): `resolver()` (cached `gk_py.PyMasterResolver` over `master.master_dir()` with `add_rule_aliases(rulelang.rules_dir())`, reloaded when a master or rule-DB file's mtime changes; `None` without an extract or the Rust module, and then every helper only maps rule-DB aliases after one warning), `resolve(kind, text, desc, plan=…, …)`, `canonical(kind, text)` (a rule-DB key returns its canonical name directly), `canonical_list(kind, names, plan=…, unique=…)` (rows that are rule-DB keys keep their canonical name), `rules_canonical(kind, name)` (canonical name of a rule-DB key or alias, else None), `card_key(name)` (the spelling to compare card names by), `snap_items({name: text}, plan=…)` → `SnappedItems(items, resolutions, notes, low)`, `is_map_only(text)`, `use_resolver(obj | False | None)` and `build_resolver({kind: entries})` for tests. `gk_py.PyMasterResolver`: `from_dir(path)`, `set_catalog(kind, json)`, `add_aliases(kind, {alias: name})`, `add_rule_aliases(rules_dir)`, `count(kind)`, `entry(kind, id)`, `resolve(kind, text, desc=None, plans=None, rarities=None, upgraded=None, ids=None, prefer_ids=None)`, `resolve_list(kind, rows, …, unique=None)` (rows are strings or `(text, desc)` tuples; returns `[{index, role, of_index, resolution}]`).
- **Where it is wired.** `road.read_piles` snaps the P-item tab (`snap_items`): each kept item is keyed by its canonical name and carries the **master description** (「レッスン」 shown as 「試験・ステージ」), never the OCR text (which drops characters: 「スルド使用後…スア上昇」 compiled to nothing and the item silently did not fire); description lines, wrapped tails and second copies are dropped (logged `P item read: …`). If a row is still `low_confidence` it reads the tab once more and keeps the better read; a still-bad read is logged (「P items still low confidence, snapped anyway」) and kept snapped. The plan filter comes only from the produce `battle_spec["plan"]`, which `produce.py` sets only when the plan is known from the idol (アイドルへの道 battles pass none: an idol named by character only does not pin the plan). Then `split_map_items` moves items whose effect only fires on the produce map (`is_map_only`: the text names a map trigger — 強化時, 選択時, 獲得時, 活動支給, 差し入れ, 授業, 営業, 相談, おでかけ, 特別指導, プロデュース中N回, レッスン/試験・ステージ終了時 — names no battle trigger — 試験・ステージ/試験/ステージ/オーディション/レッスン開始時, ターン開始時/終了時, 使用時/使用後 — and none of its compiled rules is a battle rule; e.g. 王子様隠しかぼちゃ, 仲良しアルバム, とうちょーのきろく; but `N.I.Aパンフ（白）` 「オーディション開始時、…（プロデュース中3回）」, `強化グリッパー/バンド/ベスト/ヒール` 「…次の試験・ステージ開始時、やる気+2」 and `N.I.Aタオル/ボトル` 「次のオーディション開始時…」 are battle items and show as 未対応 while uncompiled) out of the battle's item list, so they are not simulated and not counted as 未対応; `battle_result["items"]` still lists them for the produce state. In `produce.py`: `ProduceState.add_item` (re-snaps the whole list, unique), `add_card`, the card-reveal popup, `sync_bottom_bar_drinks`, the battle result's `drinks` / `deck` / `items` (`_merge_battle_items` snaps the merged list), and 相談 drink buys and `resulting_drinks`; `battle_spec` carries the snapped `items` (and `plan` when known). All of these pass `ProduceState.resolve_plan()`: `known_plan`, the plan learned from the idol (`apply_idol`) or given explicitly, never the センス default an unknown idol gets nor a deck-majority guess (`infer_plan`); `known_plan` is saved in the run JSON (a run saved before it existed counts its plan as known only when it names an idol). Picker candidates (強化 / 削除 / チェンジ) come from `ScreenCatalog` already in the canonical spelling; `upgrade_card`, `delete_card` and `_picker_eval_state_cfg` still compare by `resolve.card_key`, so an old half-width read (`POW!`) finds `POW！` in the deck and a partial grid never adds a second copy.
- **The safety guard never sees resolved names**: `ProduceGuard` inspects the raw scene text, and nothing the resolver returns feeds it.
- **Tests.** `cargo test -p gk-produce resolve` (unit tests on a hand-typed fixture, including the failed run's list `王子様隠しかほちや` / `名前に「基本」を含むスドを除`, aliases, and the plan near-tie rule) and `crates/gk-produce/tests/resolve_tests.rs` (on the real extract when `$GK_DATA/master` or `data/master` exists, else skipped: every master card name resolves to itself, every rule-DB alias resolves to its master name under every plan, `気分転换` + センス without aliases gives `気分転換`, `ScreenCatalog` returns master spellings that are rule-DB keys, the failed list cleans up); `server/tests/exam/test_resolve.py` and `server/tests/agent/test_resolve_wiring.py` (fixture catalogs through `build_resolver`); `server/tests/agent/test_resolve_real.py` (real extract, skipped without it: `步` → `一歩` with an unknown idol, `気分転换` with plan センス, `POW!` upgrade / delete round trip on a resolved deck, a partial picker grid not double counting, the battle-start items above not map-only). The other agent tests also snap against the real extract when `GK_DATA` has one; the three whose fixtures use made-up names (`初星ブレス`, `ハプニング`) opt out with `@pytest.mark.usefixtures("no_masterdata_snapping")` (`server/tests/agent/conftest.py`).

#### Support card and memory catalogs

`tools/exam/masterdata.py` writes two more files next to `cards.json` (both begin `{commit, …}`; never committed, gakumasu-diff has no licence). They are the fixed masterdata half of the inventory scrape and of full-produce loadout choice; per-instance data (below) is never in them. Counts at the pin `1d29cc81`: 218 support cards (1308 skills, 555 events), 585 memory abilities (350 distinct effect texts), 21 memory gifts, 24 memory tags.

gakumasu-diff tables used: `SupportCard`, `SupportCardLevel`, `SupportCardLevelLimit`, `SupportCardBonus`, `SupportCardProduceSkillLevel{Vocal,Dance,Visual,Assist}` (per card: which skill at which skill level from which card level), `SupportCardProduceSkillFilter` (the in-game title of a skill kind), `ProduceSkill` (the `p_support_skill-*` / `p_memory_skill-*` rows: text, effect id, trigger, activation rate / count), `ProduceEffect` (effect type and value), `ProduceEventSupportCard` + `ProduceStepEventDetail` (a card's events and their effect ids), `MemoryAbility`, `MemoryGift`, `MemoryTag`, `ProduceGroup`, `IdolCard` (a gift's plan) and `ProduceCard` / `ProduceItem` / `ProduceDrink` (names for the card / item ids a reward or gift carries).

**`supports.json`** `{commit, supports, level_bonus_permyriad, level_exp, level_caps}`:
- `supports[]`: `id` (`s_card-<rarity 1 R,2 SR,3 SSR>-<n>`), `name`, `rarity` (`R`/`SR`/`SSR`), `type` (`vo`/`da`/`vi`/`assist`), `plan` (`センス`/`ロジック`/`アノマリー`/`フリー`), `character_ids`, `level_exp_id`, `level_caps` (max level at 0..4 limit breaks, e.g. SSR `[40, 45, 50, 55, 60]`; R 20..40, SR 30..50), `max_level`, `limited`, `free`, `order`, `upgrade_permil` (chance the card's support event upgrades a skill card), `lines` (the type and each skill's top-level text, what `resolve_support` uses as `desc`), `skills[]`, `events[]`.
- `skills[]`: `skill_id`, `order`, `kind` (the game's label, e.g. `初期パラメータ上昇`, `SPレッスン発生率+`, `パラメータボーナス+`, `Pポイント獲得量増加`, `スキルカード獲得時パラメータ上昇`; empty for the two always-on card modifiers 「イベントによるパラメータ上昇を N% 増加」 / 「スキルカードサポート発生率を N% 増加」), `trigger` (a `ProduceTrigger` id without `p_trigger-`), and `levels[]` = `{skill_level, card_level (the support card level it unlocks at), text (the game's text with the value), effect {type, min, max, rewards?, search?, pick?}, rate_permil, count}`. The per-level parameter / SP rate / bonus numbers are `effect.min` per `skill_level`. The skill level a given owned card has is the highest whose `card_level` is at most its level; its total effect is read off `levels`.
- `events[]`: `number` (1..3), `card_level` (needed to unlock), `detail_id`, `primary`, `text`, `effects[]` = `{type, min, max, rewards [{kind, id, name}], search, pick}`. Types seen: `VocalAddition`/`DanceAddition`/`VisualAddition` (stat gain), `ProduceReward` (a given skill card / P-item / drink: `rewards[]` names it), `ProduceCardUpgrade` / `ProduceCardChange` / `ProduceCardDelete` (`search` = the card-search pool, e.g. `p_card_search-deck_all`), `ProducePointAddition`, `StaminaRecoverFix`. Which of an event's branches fires is random in-game, not a catalog field.
- `level_bonus_permyriad` `{rarity: {level: permyriad}}` is `SupportCardBonus` as is (R 10/20/30/40 → 1/2/4/6 …; SSR 60 → 10): its meaning is not confirmed yet. `level_exp` `{level_exp_id: [[level, total exp]]}`, `level_caps` `{level_limit_id: [cap per limit break]}`.

**`memories.json`** `{commit, abilities, gifts, tags, groups}`:
- `abilities[]` (one per `MemoryAbility` row): `id` (`ability-001-<skill id>`), `name` (the ability text, e.g. 「ダンスレッスン終了時、30%の確率で体力回復4」, the OCR key), `level` (always 1 in the master), `plan` (the skill's plan type; the 「【センス専用】」 abilities), `rarity` (`R`/`SR`/`SSR`/`UR`), `evaluation` (rating points the ability adds), `skill_id`, `trigger`, `rate_permil`, `effect {type, min, max}`, `unique_activation` (重複発動不可), `produce_type` (`HatsuboshiIdolFestival` = H.I.F-only) and `produce_group_ids` (`produce_group-001` 定期公演『初』, `-002` NEXT IDOL AUDITION, `-003` H.I.F; see `groups`), `lines`. The 585 ids share 350 distinct texts across three strength tiers' parameters (`-01-`, `-02-`, `-03-` in the id) and produce groups, so a read ability text resolves to the first id with that text; the exact id needs plan / produce group / value.
- `gifts[]` (`MemoryGift`: tutorial, event and H.I.F pre-made memories, fully fixed): `id`, `name`, `grade` (result grade), `idol_card_id`, `plan`, `phase` (when the memory's card drops), `stats {vo, da, vi, stamina}`, `produce_card` and `exam_cards[]` (`{id, name, upgrade_count, customizes, free_customizes}`), `exam_items[]` (`{id, name}`), `abilities[]` (`{id, level}`), `lines`.
- `tags` (memory tag id → name), `groups` (produce group id → name).

**Fixed vs per instance.** Fixed (masterdata): the ability texts and their effects / evaluation, the gifts, the support cards' skills, events and level caps. Per instance (a produce generates a player's memory, a player owns and levels a support card; nothing of this is in the master, the inventory scrape fills it): a memory's idol card, produce / group, grade and stats (vo / da / vi / stamina), which abilities it rolled and each one's level, the skill cards and P-items it carries (any `cards.json` / `items.json` entry the produce had; `produce_card` is the one marked card) and their upgrades / customisations, its name and tags; a support card's owned level, limit-break count (`level_caps[n]`), and which events were seen. The in-game name of a produce-generated memory is not in the master, so `resolve_memory` only snaps the 21 gift names; abilities snap through `memory_ability`.

**Resolver.** `MasterResolver::from_dir` loads `supports.json` → `support` (`id`, `name`, `plan`, `rarity`, `lines` as desc), `memories.json` `gifts` → `memory` and `abilities` → `memory_ability`; `resolve_support(text, desc, Constraints{plans, rarities, ids, prefer_ids})`, `resolve_memory(…)`, and `resolve("memory_ability", …)` (Python `gk.exam.resolve.resolve("support" | "memory" | "memory_ability", text, plan=…, rarities=[…])`). A `フリー` support card passes every plan filter. Tests: `crates/gk-produce/tests/resolve_tests.rs::real_master_support_and_memory_catalogs` (skipped without the extract; 可愛いと可愛いで可愛い！ → `s_card-3-0010` SSR from a two-character misread), `server/tests/exam/test_resolve.py` (a fixture and a real-extract test).

#### Pin and updates

**The pin** is `server/gk/exam/master_pin.json` (`repo`, `commit`, `date`, `note`), and nothing else sets a gakumasu-diff SHA: `masterdata.py` (`COMMIT`, `REPO`) and `mastercache.py` read it, `gk.exam.master.pin()` reads it at runtime, and `gk.exam.master.stale(road)` tells when the extract on disk is another commit's (road.json keeps its `commit`). `server/tests/exam/test_master_pin.py` fails if the pinned SHA appears in any `.py` / `.ts` / `.sh` under `server/gk`, `server/tests`, `tools` or `web/src`. Docs and research notes name commits only as the record of what was observed on them.

**Consumers.** Everything reads the extract under `<data dir>/master/` at run time, so a new extract flows through by itself, except the rows marked manual.

| Consumer | Reads | On an update |
|---|---|---|
| `tools/exam/masterdata.py` | the pin → 28 tables at that commit → `road.json`, `cards.json`, `items.json`, `drinks.json`, `customs.json`, `produce_hajime_legend.json` | it is the update |
| `gk.exam.produce_master` (定期公演『初』 レジェンド static metadata, lesson/exam specs, event choices, idol plans) | `produce_hajime_legend.json`, cached by mtime | auto; restart gk-actions if live |
| `tools/exam/mastercache.py` | the pin, GitHub's commit list, the client's cache file times | auto |
| `gk.exam.master` (road agent `master_check`, rival range → battle `target`; gk-actions) | `road.json` (schedules, stage P items, rivals, towers), cached by mtime | auto; restart gk-actions |
| `gk.exam.customs` (road agent battle text → customisation; gk-actions, gateway card lines, `gk.agent.memories`) | `customs.json`, cached by mtime | auto; restart gk-actions and gk-gateway |
| `gk.exam.stagepct` + `gk.exam.memsets` (memory-set ranker's stage %) | `road.json` `exam_configs`, towers, plus `<data dir>/gbench/idolroad.json` captures | auto |
| `gk.exam.gbench` (gateway `/api/exam/gbench`, `tools/exam/gbench.py`) | `cards.json`, `items.json`, `drinks.json`, `customs.json`, `road.json` (schedules, items, rivals), cached by mtime | auto; saved runs and `results.json` predate it: rerun `convert`, `run`, `report` |
| saved stages' `reference` blocks (`<data dir>/road/stages/*.json`, `source` = commit) | a snapshot of `road.json` taken by `master_check` / `master_stages.py --write` | manual: `master_stages.py --write` |
| offline tools: `mastercheck.py`, `master_stages.py`, `stagepct_check.py`, `customs_check.py`, `customs_from_reads.py`, `road_estimate.py`, `set_vs_real.py`, `divergence.py`, `bench.py` targets, `replay.py` / `fidelity.py --reference` | the extract files | auto (read per run) |
| `gk.exam.sim` constants: HAND_MAX, DRAW_PER_TURN, REST_HEAL, GOOD_MULT, PERFECT_PER_TURN, STANCE_SCORE, STANCE_COST, PRESERVE_RELEASE, LEISURE_RELEASE, HALF_COST_MULT, DOUBLE_COST_MULT, BAD_MULT, ANXIETY_MULT, META_SCORE, META_GAIN, the メタモルフォーゼ half split, WHIM_COSTS | copies of ExamSetting fields | manual: registry `gk.exam.master_values`, checked by `master_values_check.py` |
| `gk.exam.memsets.PLAN_FAMILY` | copies of the schedule family ids | manual: same registry |
| `server/gk/exam/rules/overrides.json` entries whose `_why` cites master data | copies of card text order and 体力 cost | manual: `mastercheck.py --overrides` |
| id patterns: `masterdata.py` `GIMMICK` / `NPC` / `PITEM` / `BATTLE`, the `tower_001` prefixes in `stagepct.py`, `gbench.py`, `divergence.py` | the master id formats | manual: a format change shows in the update's diff as stages, rivals or exam configs removed |
| test fixtures (`server/tests/exam`) | made-up data with a made-up commit | never master data |

The engine keeps its own copies rather than loading ExamSetting: it must run without `<data dir>/master` (tests, a fresh box), and a change to one of these is a rule change that wants a trace check, not a silent switch. `master_values.check(road)` reads each value from the live module and compares it with its field(s) in the units the code uses (‰ ÷ 1000, 1 − ‰, tuples); an entry may carry a `known` difference that holds only at the master value it was `accepted` at. On 1d29cc81 the one known difference is `ANXIETY_MULT` 0.67 against examBlockAddDownPermil 667 (the engine keeps the wiki's value until a road trace separates them).

**Update** (`masterdata.py --update`, docs/setup.md, Exam master data):

1. It asks GitHub for gakumasu-diff's newest commit (or takes `--commit`, e.g. the client's version from `mastercache.py`). Pin, extract and target all equal: nothing to do.
2. It extracts that commit into `<data dir>/master/.next/`, so the live services keep reading the old extract.
3. It prints what changed against the current extract: towers, schedule stages, stage P items, rivals (idol/family/stage), exam configs, ExamSetting constants (old → new), cards (by id and upgrade), P items and card customisations, each as +added −removed ~changed with names.
4. It runs the checks on the new extract through a temporary data dir (`<data dir>/.master-check-*`: symlinks to everything, with `master` swapped for `.next`): `master_values_check.py`, `mastercheck.py --overrides`, `stagepct_check.py`, `master_stages.py` (fails only on a saved stage the current extract matched and the new one does not) and, with `--customs-csv`, `customs_check.py`.
5. All pass (or `--force`): it moves the four files into `<data dir>/master/` and writes the new commit and date into the pin. A failure, or `--dry-run`, installs nothing and keeps the pin.
6. It prints the next steps: commit `master_pin.json`, `systemctl --user restart gk-actions gk-gateway`, `master_stages.py --write`, the full `mastercheck.py`, the gakumas-bench rerun, and each registry value whose master field moved (edit the code, then check it against a road trace).

Another box that pulls the bumped pin runs plain `masterdata.py` to fetch it; `master_values_check.py` warns while the extract is not the pin's.

### Card customisations

A memory's skill card can carry カスタマイズ: the produce raised a number, cut a cost, added or changed a clause.
The battle shows the customised text; P図鑑 and the memory picker show the stock card. `customs.py` models a
customisation as the card plus a list of edits to its lines:

| Edit | Example |
|---|---|
| `{"kind": "value", "line", "to"}`: a number changed | ラブリーウインク+ 「好印象の80%分パラメータ上昇」 → 195%分; オトメゴコロ+ やる気消費3 → 2 |
| `{"kind": "change", "line", "to"}`: a clause changed or extended | 輝くキミへ+ 持続効果+: 「以降、スキルカード使用時、好印象の50%分パラメータ上昇」 → 「…上昇・好印象+1」 |
| `{"kind": "add", "to", "after"}` / `{"kind": "drop", "line"}` | 手拍子+ 好印象追加: + 「好印象+2」 |
| `{"kind": "cost", "stamina" \| "force_stamina"}` | コスト値- (the 体力 cost is an icon, not text) |
| `{"kind": "flag", "drop" \| "add"}` | レッスン中1回の制限削除: drop `once` |

A **record** is `{effects, source, picks?, unresolved?}`: `source` "master" when a master pick renders the battle text
exactly (the edits are then master text), "read" when they come from the battle text alone; `picks` names the
master option levels («好印象分パラメータ+ Lv2»); `unresolved` says what the text could not settle (two picks that
differ only in their 体力 cost: no cost is assumed, the card keeps its stock cost). Stage configs' `custom`, the
memory catalogue's `cards[].custom` and divergence.py's `--custom` hold records; an older plain list of lines still
works everywhere. `compile_custom` applies the edits to the rule DB entry's text (`apply`: a line is found by its
key, then for a value edit by its words alone, then by the closest line at ratio ≥ 0.75, so P図鑑's OCR wording
takes master wording) and compiles it like any card; an edit no line takes makes the card `partial` (listed in
`rules.partial`, logged 未対応 in battle).

**Master data.** `masterdata.py` extracts `customs.json` from ProduceCard (`produceCardCustomizeIds`,
`maxCustomizeCount`), ProduceCardCustomize (an option's levels, each a list of grow effects and a point cost),
ProduceCardGrowEffect, ProduceExamEffect, ProduceExamTrigger, ProduceCardStatusEnchant and
ProduceDescriptionProduceCardGrowEffect (an option's label when its row has none). A card's produceDescriptions are its
text in pieces; each number a customisation can change is a placeholder piece (`ExamDescriptionType_Customize…`) and
every piece names its exam effect or trigger. `render_custom` applies a pick:

- a number grow (ReviewAdd, LessonAdd, BlockAdd, …, ParameterBuffTurnAdd) adds to the placeholder after its label
  (the 好印象 / パラメータ / 元気 … piece of the same effect); a % grow (LessonDependExamReviewAdd …) adds ‰ to the
  「XのN%分」 of that effect type; LessonCountAdd fills 「(N回)」; a Cost…Reduce grow lowers the XX消費N number
  (CostReduce / CostPenetrateReduce the 体力 cost);
- EffectChange swaps the pieces of the target effect for the new effect's `customizeProduceDescriptions`, EffectAdd
  and CardStatusEnchantChange add a line at the CustomizeEffectAdd piece, PlayTriggerChange /
  PlayEffectTriggerChange swap a condition's pieces, InitialAdd adds 「レッスン開始時手札に入る」,
  PlayMovePositionTypeChange drops レッスン中1回.

The value at a level is what that level adds to the stock card, not to the level below (好印象分パラメータ+ 350 /
1150 ‰: 80% → 115% / 195%), and the levels of all options together are at most `maxCustomizeCount`. Every pick is
rendered; a pick with a grow the text has no place for is left out and listed in the entry's `gaps`. On 1d29cc81:
249 customisable cards, 1,464 picks, 4 left out (3 LessonCountAdd on a card with no パラメータ effect, 1
PlayEffectTriggerChange). A card master lists with `options: []` cannot be customised, so a battle text that
differs from it is an OCR slip. The renderer reproduces every customisation the road agent has read: ラブリーウインク+
195%, 手拍子+ 270%, オトメゴコロ+ やる気消費2, シュプレヒコール+ 集中消費1, 200％スマイル+ 330%, その本、おもしろい？+
230%, 幸せのおまじない+ 好印象+10 and 輝くキミへ+ 持続効果+.

Cross-check (`tools/exam/customs_check.py` with gakumas-tools' `customizations.csv`, 2026-12-10): 88 of 92 distinct
options agree on label, point cost per level and value per level. The 4 misses: 3 options with two grow effects
(盛装の華形+, 昼下がりのそよ風+, 絶対に負けない+), whose label we build by joining, and 届いて！+ 元気分パラメータ+,
+100% (1000 ‰) in master and +60% in gakumas-tools. Master data wins: no read settles it yet.

**Detection** (`customs.detect(name, P図鑑 lines, battle text, master entry, plain texts)`): `None` when the text is
the stock card, the other upgrade state's text (a misnamed card: 虹色ドリーマ一 read as 虹色ドリーマー+), or any text
of a card master lists without options. With a master entry, the picks whose rendered text has the battle text's
key (`customs.key`: normalised, レッスン for 試験・ステージ, パラメータ for スコア, no punctuation, no trailing
レッスン中1回 / 重複不可); failing that, the picks with the same numbers in the same order whose words are within 0.9
(`_by_numbers`: the older records copied P図鑑's OCR words, 「回スキルカード使用数追加」). Without a master match, the
battle text is cut along the P図鑑 lines (`split_read`: each line found in order with any numbers, a clause found
nowhere joins the line before it) and diffed; a number past max(3×, +20) of the stock one is OCR glue and dropped.

**Where records go.** The road agent detects them on every 所持スキルカード read (play_battle, scout_battle) and saves
them in the stage config. A read of a card that has a master entry counts only when a master pick renders it (a
`read` record there is an OCR slip: logged as 「no master pick renders …, not used」 and dropped), as in
customs_from_reads.py; without `customs.json` the battle uses the read's own edits. A battle whose set road-clear
formed writes each master record (never a `read` one) into the memory catalogue on the one member that holds the
card; a formation by ステージ総合力 (form_deck) clears `r.road_memset`, so nothing is written for it (`record_in_catalogue`; held by two members: not recorded, logged). road-memories-check
records on the memory it checked. The set ranker (`memsets.set_config`) and divergence.py's memset configs take a
set's records from the catalogue. The picker draws customised cards as stock cards, so the catalogue scrape cannot
fill them. `tools/exam/customs_from_reads.py` recovers records from every recorded read (scout texts, memory checks,
stage files, trace snapshots, the action log) and `--write-catalogue` writes those whose memory is certain. On the
2026-12-10 data it found 9 cards over 4 idols (each with the reads that agree) and attributed 7 to a memory:

| Idol | Card | Customisation (master pick) | Memory |
|---|---|---|---|
| 藤田ことね | ラブリーウインク+ | 好印象の195%分 (好印象分パラメータ+ Lv2) | 世界一可愛い私#1 |
| 藤田ことね | オトメゴコロ+ | やる気消費2 (やる気コスト値-) | 世界一可愛い私#4 |
| 藤田ことね | 輝くキミへ+ | 持続効果+ | one of #0, #3, #5, #8: not settled |
| 葛城リーリヤ | 輝くキミへ+ | 持続効果+ | 白線#1 |
| 葛城リーリヤ | 200％スマイル+ | 好印象の330%分 | 白線#3 |
| 葛城リーリヤ | その本、おもしろい？+ | 好印象の230%分 | 白線#7 |
| 葛城リーリヤ | 幸せのおまじない+ | 好印象+10 (体力 cost unresolved) | 白線#11 |
| 氷渡香名江 | シュプレヒコール+ | 集中消費1 | メタモルフォーゼ#1 |
| 花海咲季 | 手拍子+ | 好印象の270%分 (体力 cost unresolved) | no catalogue |

The web console still reads lines: `GET /api/exam/stages/{key}`, `POST /api/road/traces/{name}/session` and
`GET /api/memories/<idol>` send each record as its lines (`customs.as_lines` / `card_lines`) and the record under
`custom_effects`. A config sent back with both (the Emulator's draft) compiles from the record while the card's
lines still equal the record's (`compile_stage`), so 体力 cost and flag edits, which no line carries, survive.

### Memory sets

`memsets.py` ranks the sets an アイドルへの道 stage can be formed with (one Main + the stage's Subs) by simulation,
offline. Its input is an idol's memory catalogue (`<data dir>/road/memories/<idol>.json`, the contract in
docs/research/memory-catalogue.md) and one base stage config per plan among the Mains: the stage's events, its own
P items, turns, rivals and `target`. `tools/exam/memsets.py` builds those bases from master data the way
road_estimate.py does:

- the plan → family by `PLAN_FAMILY`;
- the variant: the one the idol's saved stages matched on stages ≤ 20, else the scouted one, else 0001, else 0002;
- the turn count from `TURNS_*`, and the turn-type counts from the scouted 審査基準;
- `target` = beat the rival at place `--rank`.

Background and effect sizes: docs/research/memory-sets.md.

**A set's battle config** (`set_config`):

- **Cards.** Catalogue cards resolve to rule DB names (`resolve_card`). The exact name comes first, then the P図鑑
  `id`'s name when the zukan is on the box, then the name with OCR variants folded (spaces, +, ♪/』, !; 一 → ー,
  三 → ミ, 八 → ハ, 二 → ニ). Each is taken at its `upgraded` state. A card is `restricted` when its tile says so
  or `as_sub.restricted` lists it.
- **Deck** (`build_deck`): the Main's cards, the Subs' cards, then the Main plan's 2 basic cards (`BASICS`, read
  from the 2026-12-09 scouts; the catalogue's `basics` overrides). `restricted` cards are left out.
  - A 重複不可 card (rule flag `unique`) is kept once, as its most upgraded copy.
  - That is what the game does in the real ことね catalogue. A Sub's copy is marked 重複 when the ref Main's copy is
    the same (21/21) or upgraded (4/4), and not when the Sub's copy is the upgraded one (0/4).
  - The stage 26 battle deck of 世界一可愛い私#0 + #1, #2, #4 holds one みんな大好き+: the base is in #1, the + in #2.
  - So the Sub slot order does not change the deck, and the result's Subs are sorted.
  - That battle deck is the model's 18 cards. The scout's pile read shows 16 in 山札 and leaves out the 2-card
    opening hand (a 手札減少1 item; 本番前夜 starts in hand): 本番前夜 and オトメゴコロ+.
  - The battle read's 虹色ドリーマー+ is the base card misnamed. The rule DB spells the base 虹色ドリーマ一
    (kanji 一), and the catalogue read it right.
- **Customised cards**: each member's catalogue `cards[].custom` record (Card customisations), the first member's
  when two disagree (noted).
- **Items**: the Main's items (item rule DB text) + the base config's stage items. The Main's plan picks the base,
  so a 好調 Main gets the 好調 family's events and 固定 items.
- **Stats** (`set_stats`): the Main's `as_main` + each Sub's `as_sub`, 体力 too. The sum is exact: the stage 26
  set reads 1419 / 3995 / 2138 and 体力 54, and the catalogue sums to the same.
  - A Main whose stats or 体力 are null cannot be Main. A memory without `as_sub` cannot be Sub. Both are listed in
    the result (`memories_not_main`, `memories_not_sub`).
- **The stage %**, by priority:
  1. `measured`, the agent's preview read, passed through `rerank`. When a stage table exists too, the stats
     keep the computed % as `computed`, and `rank` logs a warning if the two differ.
  2. `computed`, from the set's stats and the stage's exam config (`stage_table`, The stage % below). It is
     exact, so such a set is never `pct_unresolved`.
  3. Without a stage table only, a catalogue read. That is the Main alone (`as_main`), or the Main + one Sub
     whose `ref_main` is this Main (`as_sub`).
  4. Without a stage table only, `StatModel`. It fits each plan and stat over every (stat, %) sample. The samples
     are each `as_main`, and each `as_sub` at ref_main's stat + the Sub's. `rank` logs that the % is fitted.
- **The fit** (the fallback). It is the pool-adjacent-violators monotone fit of the per-stat medians, piecewise
  linear between the samples. Past the samples it is a power law from the end point, with the Theil–Sen slope of
  log % on log stat over all the samples.
  - The first version extended the end segment's slope. That sent 好印象 Vi 2527 to 7560% and picked the top set.
  - The % is not a function of the stat alone: Vi 1962 read 1082% and 929% with two different Subs on one Main.
    The fitted % is therefore an estimate.
  - On the stage 26 set the fit gives Vo 575 / Da 3076 / Vi 1178% against the read 588 / 3765 / 1318% (−2%, −18%,
    −11%). Those stats lie 42%, 45% and 6% past the samples.
  - Each set reports `pct_source` and `pct_beyond` (the fraction past the samples). A stat more than
    `beyond_limit` (0.1) past them makes the set `pct_unresolved`.
  - Full 3-Sub sets are nearly always past the samples. Without a stage table the agent must read the
    finalists' preview % and call `rerank` before it commits.
- **Turn types** (`seeded`): with `type_counts` (hi, mid, lo) the types are drawn per seed as road_estimate does,
  with the set's own stat order. Only the seed drives the draw, so sets stay paired.

**The stage %** (`stagepct.py`, found 2026-12-09). The game computes a set's Vo, Da and Vi % from its stats and
the stage's exam config (Master data, exam configs), in integers:

- The stats are the Main's + floor(each Sub's / 5). All 195 `as_sub` stats of the three catalogues agree.
- `base` = the curve's ‰ for that type at the stat, interpolated linearly and rounded up. Below the first point
  and above the last point the curve is flat.
- `short` = the sum, over each type whose stat is under its criterion, of floor(250 − 150 × stat / criterion).
  One stat under its 審査基準 criterion so lowers all three %.
- `factor` = 1000 − `short`.
- % = ceil((floor(`base` × `factor` / 1000) + 1000) / 10).

初 Legend midterm and final exams use the same formula, but their HUD shows ceil(1.5 × %) (Produce emulator results, Exam multiplier formula).

Every read the agent has fits exactly (`tools/exam/stagepct_check.py`, 0 misses):

| Reads | Stage | Samples | Exact |
|---|---|---|---|
| 藤田ことね catalogue (as_main, ref_main + Sub) | 26 | 54 | 54 |
| 葛城リーリヤ catalogue | 25 | 64 | 64 |
| 氷渡香名江 catalogue (its config is identified from these) | 25 | 12 | 12 |
| ことね whole-set previews (`memsets/*-reads.json`) | 24 | 4 | 4 |
| ことね stage 26 battle read (1419 / 3995 / 2138 → 588 / 3765 / 1318%) | 26 | 1 | 1 |
| saved stages' setup `mults`: some catalogue set gives each exactly (香名江 14, 16–24; リーリヤ 19, 21–24; ことね 24) | | 16 | 16 |

hiro's version of the formula (docs/research/hiro-gakumas-hero.md) has no rounding inside. It is 1–4% low on
115 of the 130 catalogue samples.

Which config a stage uses is not in the public master data. `resolve(road, idol, stage, samples)` finds it and
returns a `StageTable` (`config`, `how`, `basis`, `notes`). `how` is one of:

1. `identified`. Exactly one config fits the samples taken on that stage. `memsets.pct_samples` gives them. They are
   the catalogue's previews on its stage, and the `measured` reads on the ranked stage. Up to 10% may miss, as OCR
   slips. Each miss becomes a note.
2. `capture`. gakumas-bench's captured road problems (`<data dir>/gbench/idolroad.json`) name the config per
   `tower_001-<idol>` and layer. On 2026-12-09 they cover 13 idols, mostly stages 11–27. If reads on the stage
   contradict the capture, the identified config wins with a warning. If the reads fit no config at all, the
   capture is used, and every read on the stage that it does not reproduce becomes a note.
3. `derived`. The configs come in 4 ladders that several idols share, each idol with its own Vo/Da/Vi order. Each
   stage of a ladder holds one criteria set. No idol in the captures breaks this. An idol's known config on one
   stage names its ladder and its order. The ladder's config on the wanted stage comes from a captured idol of the
   same ladder, put in this idol's order. 香名江 is on 雨夜燕's ladder. Her stages 14–24 derived this way give the
   setup reads of her saved stages exactly. Her stages 26 and 27 come from one ladder mate (雨夜燕) and no
   read confirms them yet.

Without a config, `resolve` returns None and warnings. That happens before `masterdata.py` is rerun (no
`exam_configs`), or when no ladder mate was captured on the stage. The ranker then falls back to the fit.
`tools/exam/memsets.py` resolves the table for `--stage` and passes it to `rank` (`stage_table`). `--fit-pct`
forces the fit. The result carries `stage_table` (config, how, basis, notes). Each row's `pct_source` is `computed` per stat, and
its `pct_how` is the table's `how` (null when no stat is computed). `rank(fit_pct=True)` (the CLI's `--fit-pct`)
logs the fit as asked for, not as a missing config. The % does not depend on the plan, since ことね's 好印象 and 好調 Mains fit one config.

**Ranking** (`rank`). It uses simulation only. The utility of a game is its score on `MAX_SCORE_STAGES` ({24}),
else `BIG`·[score ≥ target] + score. The mean of the utility therefore ranks by P(rank wanted), then by mean
score. Every set plays the same seeds.

1. Enumerate every set. A Main takes `sub_slots` Subs: `--subs`, else the catalogue's `subs_by_stage`, else the Idol Road stage tier (`default_sub_slots`: 1 on stages 1–9, 2 on 10–18, 3 on 19+).
   The Subs come from the groups `answers.sub_groups` lists for the Main's plan, else the Main's plan, or from any
   group with `cross_plan`. An empty list (`[]`, written when the picker showed the main-only notice) means
   that plan's Mains take no Sub. Group names compare by `group_key`: `_key`, small kana as large (がむしゃら / OCR
   がむしやら) and no spaces (Yellow Big Bang! / YellowBigBang!). A name matching no catalogue group is logged
   and listed in `unknown_sub_groups`. With fewer allowed memories than slots, a slot stays empty. Sets with the same battle
   config merge.
2. Drop dominated sets. A set is dominated when another set has the same deck multiset, items, customised cards,
   stage, 体力 and stat order, and every multiplier ≥. This is exact for the engine: the same plays score at
   least as much. 体力 must be equal, because rules test it both ways (「体力が50%以下の場合」, 63 item rules).
   The pruning is skipped when a rule of the battle tests the score (`score_keyed`), as exam_review-0001's stage
   26 turn 6 event does.
3. Screen with greedy self-play (`search.playout`, about 5 ms a game) at `n0` seeds.
   - At most `exhaustive` (256) live configs are all played.
   - Above that, a beam local search runs (beam 8). A neighbour swaps one Sub, or replaces the Main (a Sub moves
     up, or another memory comes in). It starts from each Main with its ステージ総合力-top Subs and stops when the
     beam stops changing (`local_search_converged`), or at `max_sets`.
   - Then `probe` random unplayed sets are played. The result counts how many beat the top (`probe.beat_top`)
     and how many would have entered the pool.
4. Successive halving to `seeds` (200). Each round doubles the seeds and keeps the better half, plus any set within
   2 paired SE of the leader, up to ¾. The `finalists` (3) are then played again on `seeds` held-out greedy seeds
   (`HELD_OUT_OFFSET`). Their z and bootstrap are not biased by the selection.
5. Race the finalists, and the ステージ総合力 top set for reference, with `race` at `rollouts` a decision
   (`memsets.ROLLOUTS`, 128 since 2026-12-10; CLI `--rollouts`). Until then it was 32, which plays 集中 decks much
   weaker than the live agent's 2 s a play (氷渡香名江 stage 24: 211k at 32 rollouts, 325k at 128, real finals
   204–367k; Fidelity against real battles, Divergence report); 好印象 decks gain only about 5% from the depth.
   Only the race takes rollouts: the greedy screen, local search and halving play `search.playout`, so the depth
   costs only race time. Depth study below (Race depth).
   That is deterministic: `max_rollouts`, one worker, seeded. Its seeds are fresh (`RACE_SEED_OFFSET`), in blocks
   of 8, up to `race_seeds` (32).
   - Race reorders the finalists only once its top leads the runner-up by `race_z` (2) paired SE.
   - Otherwise greedy's order stands, and `stability.top_from` = greedy, `top_resolved` = false.

The ステージ総合力 top set (`power_top`) is the reference each row's deck is compared with. ステージ総合力 reads can
be garbage: the real catalogue has 716506, 52921, 17017 and 194. `implausible_power` fits a robust line of power on Vo + Da + Vi
(Theil–Sen slope, median intercept; about 610 + 3.39 × stats on ことね). It flags a power off the line by more than
35% of the line and 5 robust SD, and such memories rank last. 学園生活#4's 1653 at stats 226 lies on the line; a
ratio test had flagged it.

`stability` describes the returned `sets[0]`:

- `top_from`, `top_resolved`, and `top_pct_unresolved` (its % is a guess);
- the share of sets played and the probe;
- the held-out greedy z, bootstrap and whether it keeps the order;
- race's z, bootstrap, seeds played, and whether it agrees with greedy.

**Race depth** (2026-12-10, `ROLLOUTS` 32 → 128). Only the race takes rollouts, so the question was whether the
greedy screen still picks the right finalists for a 128-rollout player. Three runs per stage on a frozen copy of
the live data (the box rewrote road.json and the catalogues mid-run): `--rollouts 32`, `--rollouts 128` (the new
default: greedy screen + 128 race), and an all-128 reference (`--rollouts 128 --finalists 10 --race-z 99`: greedy's
top 10 all raced on all 32 seeds). Race-best is the finalist with the highest race mean, which is what memform's
`decide` forms; the ranker's own top stays greedy's unless race resolves (z ≥ 2). 4 jobs (8 for all-128), with the
game and the live agent running:

| Stage | 32: top / race-best (mean) | 128: top / race-best (mean) | all-128: best of 10 (mean) | s at 32 / 128 / all-128 |
|---|---|---|---|---|
| 氷渡香名江 24 (集中) | #3+0,2,5 224k / #2+0,3,5 236k | #0+2,3,5 422k (n 8, resolved) = race-best; 394k at 32 seeds | #0+2,3,5 394k; the 7 sets below greedy's 3 ≤ 321k | 244 / 208 / 1768 |
| 葛城リーリヤ 24 (好印象) | #4+0,1,11 92k / #4+0,1,7 105k | #4+0,1,11 108k / #4+0,1,7 131k | #4+1,7,11 134k (greedy's 9th; +3.6k ≈ 0.5 SE over #7: noise) | 258 / 635 / 1297 |
| 藤田ことね 26 (好印象) | #1+0,3,6 49.2k = race-best | #1+0,3,6 49.1k / #0+2,4,6 49.3k (a tie) | #0+2,4,6 49.3k | 236 / 392 / 569 |

The race is deterministic, so a set raced in both the 128 run and the all-128 run scores the same (香名江's
top 394,218 / ことね's 49,324 in both). So the 128 race over greedy's 3 finalists finds the all-128 best (within
noise for リーリヤ), and the greedy screen stays. Depth changes the pick only for the 集中 deck (香名江: Main #0
instead of #3, 394k against 333k at 128). 32 rollouts put her at 224–236k, against real finals of 204–367k. Time:
a ranking whose race resolves early is no slower (香名江 208 s), while one that plays all 4 blocks takes 4–5 times as
long. On the live data at 03:01 香名江 went from 113 s to 1310 s, because the race ran all 32 seeds. memform's
re-ranking always does (`--race-z 99`), so allow about 20 min for each of its two runs. To repeat, run the
three `tools/exam/memsets.py --idol … --stage … --out …` commands above per stage, with `GK_DATA` on a copy of
the data dir (master/, gbench/, zukan/, road/stages, road/scout, road/memories/*.json).

`finalists` lists the finalists' keys (`Main + Sub + …`) for the agent's preview read.
`rerank(cat, bases, result, measured)` (CLI `--rerank result.json --measured reads.json`) plays just those sets
again with the read %. With a stage table the read is a check of the computed %. A measured key is parsed
(`parse_set_key`: any Sub order), and a key that matches no ranked set raises. When the catalogue's `stage` is not
the ranked stage, every read and fit % is marked `…@stage N` and unresolved (`pct_read_stage`). A computed % is
not marked, because it is computed for the ranked stage. Each row has its key, deck, the deck diff against the ステージ総合力 top set, items,
multipliers with `pct_source` / `pct_beyond`, 体力, greedy, held-out and race mean / p10 / p50 / p90 /
P(target), and notes.

Cost on this box (12 cores, load 2–5, `--jobs 4`), with master bases:

| Catalogue | Stage | Sets | Played | Greedy games | Race games | Wall |
|---|---|---|---|---|---|---|
| hand fixture (6 memories, 2 plans) | 24 | 6 | 100% | 648 | 96 | 39 s |
| synthetic 20 memories (12 好印象 + 8 好調), same plan | 24 | 2,260 | 11% | 5,288 | 128 | 53 s |
| the same, `--cross-plan` (no race) | 24 | 19,380 | 6% | 21,336 | – | 27 s |
| real ことね catalogue (27 memories, 2026-12-09) | 26 | 29,280 | 3.4% | 15,544 | 96 | 49 s |

The synthetic and fixture runs predate the 2026-12-09 fixes. On the real catalogue:

- The local search converged, and none of the 64 probe sets beat the top.
- The three finalists are all Main 世界一可愛い私#0 + three of #2, #3, #4, #6. The third finalist is the
  ステージ総合力 top set.
- Greedy means are 34.4k, 33.0k and 32.4k. The held-out z of the top over the runner-up is 1.86, with bootstrap
  0.97.
- Race does not separate them: z −0.32 after 32 seeds. So the top is greedy's, marked unresolved.
- Every finalist's % lies 35–46% past the samples on Vo and Da. The agent's preview read decides.

Computed against fitted % on stage 24, run on 2026-12-09. The catalogues were read on stages 26 and 25.
`--fit-pct` gives the old way. A run takes 80 s (ことね) or 52 s (香名江).

- ことね. The fit gave the top sets Da 3900–4200% and Vi 1100–1300%. The computed values are Da 3281% and Vi
  2000–2200%, with every set resolved. The ステージ総合力 top set (#0 + #1, #2, #3) computes to 561 / 2962 / 1705%,
  as the game showed. Its Vi 2179 is just under the 2188 criterion, so all three % drop by 10%. The new first is
  Main #1 + #0, #4, #6 (573 / 3281 / 2203%). The second is Main #3 + #0, #4, #6 (546 / 3281 / 2007%, as the
  game read that set). The third is Main #1 + #0, #2, #6. The fitted run's top was Main #0 + #3, #4, #6. Race
  still does not separate them (z 0.33).
- 香名江 (config derived from 雨夜燕's ladder). The fit gave Vo 2300–2700% and Vi 5900–6800%. The computed values
  are Vo 1640–1750% and Vi 3737%. Every 3-Sub set lies past Vi's last curve point, so Vi is flat, and the order
  rests on Vo, Da and the deck. The baseline computes to 1737 / 832 / 3737%, the saved stage's setup read. The
  finalists are Main #3 + #0, #2, #5, Main #0 + #2, #3, #5 and Main #3 + #0, #1, #5. The fitted run's top was
  Main #0 + #1, #3, #5.

### Choice points

Every effect where the player picks (「…を選択し…」) is a **choice point**: the engine lists the options and asks `sim.choose`, and has no policy of its own. An option is a card instance keyed by `sim.option_key` = (card name, its mods), so identical cards are one option and a key means the same card in any world; `None` is "choose none". `choose` takes the next key in `State.forced` when it is one of the options (a card name also matches, for the emulator's API), and otherwise draws one uniformly from the rng. Every choice point met is logged in `State.chosen` as `(kind, option keys, key taken)`. `sim.choice_points(state, action, forced=())` plays `action` on a copy with a fixed rng and returns that log: the options the play meets. Who decides: the search's root (Search, Choice points) and the road agent's popup lookahead (アイドルへの道 battles, step 5); inside rollouts, the uniform draw (no hand-tuned score for a choice the rollout value cannot judge: `value` ignores the deck, so a greedy rollout could not tell one copy from another).

Inventory (2026-12-09: every 「選択」 in `data/master/cards.json`, `items.json` and `road.json`; the 「…を選択して獲得/強化/削除/チェンジ/コピー」 and 「相談/活動支給選択時」 ones are produce-phase effects, not battle ones):

| Text | Effect | Options | In game |
|---|---|---|---|
| 「アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製（試験・ステージ内5回）」 (road P item, stage 24; `Zone copy_hand_bottom`, n = N) | the chosen card's copy goes to the deck's bottom | none, or each non-trouble hand card left after the play (ASSUMPTION: trouble cards cannot be picked); N times, none ends it | the 選択 popup (「スキルカードが選択されていません」, キャンセル / 決定, small tiles at x 105 + 110·k, y ~342); handled (`pick_choice`) |
| 「手札を選択し、保留に移動」 (レスポンスの基本, 潜在能力, ノンストップ; `hold_hand`) | the card goes to 保留 | each hand card but 眠気 and the card itself; no none | a picker not yet seen live: `pick_choice` taps it like the copy popup and logs a warning (TODO live) |
| 「山札（か捨札）にあるスキルカードを（N枚（まで））選択し、保留に移動」 (新たなステージ, 覚悟, 本領発揮, 切磋琢磨, 星を散らせ, 愛情レインボー, …; `hold_pick`, `src` deck/pile) | the cards go to 保留 | each pile card but 眠気 and the card itself, N times; no none (ASSUMPTION: the parser keeps no 「まで」; only 本領発揮's 「2枚まで」 has it) | a pile picker not yet seen live (its order is unknown): `pick_choice` takes the first tile and logs a warning, so the mirror may hold another card (TODO live) |
| 「山札か捨札にあるスキルカードを1枚選択し、コストを消費せず使用」 (先生でアイドル！, あさり推し♡, NEOインパクト) | play the card free | — | not parsed (`Unknown`, skipped) |
| 「山札か捨札にあるスキルカードを2枚まで選択し、山札の一番上に移動」 (好きを集める一番星) | to the deck's top | — | not parsed |
| 「除外以外のスキルカードを1枚選択し、コストを消費して使用」 (高みへ羽ばたく一番星) | play the card | — | not parsed |
| 「除外以外のスキルカードを2枚まで選択し、パラメータ上昇回数増加+1・…」 (恩に報いる一番星) | change the cards | — | not parsed |

A new choice effect calls `choose` with its options; nothing else changes: the search expands it and the road agent answers its popup from the mirror's log.

The copy item's use: opening the 選択 page spends it (the user, 2026-12-09), so choosing none spends it too, and the engine decrements the trigger's `(試験・ステージ内5回)` whatever is chosen. Saving a use for a better card is therefore a choice of which active card to play and when, which the play search makes (its rollouts spend the uses as they play actives).

### Search

`evaluate(state, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None)` → `{action: (mean final score, rollouts)}`, or `(mean, rollouts, P(final ≥ target))` with a `target` (e.g. the pass line, or the 1st-place rival's score); `choose(...)` returns `best(stats)`: highest P(reach) with a target, else highest mean. Actions are hand card instance ids or `REST`; only `legal_actions` (one per identical copy) are returned. `solver` is a `SOLVERS` name, optionally with parameter overrides for experiments (`"race:z=3.5,eps=0.05"`); `DEFAULT = "race"`. A seeded `rng` with `max_rollouts` and one worker gives the same result every time (`tests/exam/test_search.py`).

**Objectives.** `evaluate(…, objective=)` and `choose` take what to maximise over each action's rollout finals (`OBJECTIVES`): `mean` (the default, and the only one before), `target` (P(final ≥ `target`); the default when a target is given; needs one), `upside` (the 90th percentile: hope for the best, for stages scored on the highest score, not the rank) and `safe` (the 10th percentile). The stats get `objective` and `value` (action → that objective's value) and `best` ranks by `value`, then mean. For the percentiles racing drops nothing early (`z` = 10⁹ for race / plan), so every action is rolled in the same worlds and the quantiles compare paired; they use the whole budget. With a target the tuples carry P(reach) for any objective (from the samples when the solver did not race on it). The rollouts are the same `playout` for every objective: the real later moves follow the objective through the search at each decision, the rollouts only estimate each action's distribution. Bench (`bench.py --solvers "race;race@upside;race@safe;race@target" --targets FILE`, 2 s, seeds 100–111, the 20 stages saved on 2026-12-09; each stage's target the p75 of `race` in the earlier 2 s run), per-stage ratios to `race` averaged:

| Objective | Mean | p10 | p90 | max | P(≥T) | Think / decision |
|---|---|---|---|---|---|---|
| `mean` (`race`) | 1.000 | 1.000 | 1.000 | 1.000 | 0.388 | 0.92 s |
| `upside` | 0.926 | 0.899 | 0.937 | 0.952 | 0.312 | 1.82 s |
| `safe` | 0.905 | 0.918 | 0.890 | 0.924 | 0.283 | 1.77 s |
| `target` | 0.982 | 0.990 | 0.973 | 0.997 | 0.338 | 1.02 s |

Each objective loses to the mean even on its own statistic (`upside` lowers p90, `safe` lowers p10, `target` lowers P(≥T)), so `mean` stays the default and the others are opt-in. Likely why: a per-decision quantile (or hit rate) of the rollout policy's finals is a much noisier signal than the mean (the percentiles also give up early elimination, so the good actions get fewer rollouts), and choosing by the rollouts' p90 at each turn does not compose into a higher p90 of the real game. Not tried yet: a risk-seeking utility (a convex function of the score) raced like the mean, and rollouts that follow the objective.

**Spread.** `evaluate` returns a `Stats` dict: the same action → tuple map, plus `stats.samples`, action → the final score of each of that action's rollouts (pooled across helper processes by `_merge`; empty for a single legal action, which is not searched). `spread(stats)` → action → `{p10, p50, p90, sd, se}` or None; `evaluate_spread(state, budget, rng, max_rollouts, solver, workers)` → action → `{mean, calibrated, rollouts, p10, p50, p90, sd, se}`, and gives a forced move (one legal action) its own `playout`s (≤ 0.3 s, at most 200) so every position has a prediction. Two kinds of uncertainty, not to be mixed up:

- *Outcome spread* (p10–p90, sd): draw luck. Where the final score lands, 80% of the time, if this action is played and the rest is played by the rollout policy. It does not shrink with more rollouts; a safe card shows a narrow band, a gamble a wide one, even at the same mean. The quantiles are shifted by (reported mean − sample mean) so they sit around the reported mean, which racing anchors on the leader for actions that dropped out.
- *Uncertainty of the mean* (se = sd / √n): how sure the search is about the mean itself; it shrinks with rollouts. Actions that drop out of a race early have few rollouts, so their se (and their quantiles) are rough. Racing compares actions by paired differences in common worlds, which are much tighter than two se's suggest.

Both describe the rollout policy's play from here, not perfect play: the real outcome with a stronger player is higher.

**Per-turn projection.** `playout(..., trace=list)` appends the score after every turn end, and race keeps each rollout's trace per action in `stats.traces` (pooled like `samples`; `evaluate_spread` keeps them too, a forced move included; `ucb` and `race-untuned` record none). `projection(stats, action, turn)` → `{rollouts, turns: [{turn, p10, p25, p50, p75, p90}]}`: for each turn end from the current turn to the last, the quantiles of the rollouts' score then; the last is the final-score distribution. Quantiles are per turn (a fan), not one rollout's path. Like the spread, this is the rollout policy's play; it is biased low against the real search, more so early in a battle, which is why the predicted final rises over a played battle (the console plots that history as a calibration line).

**Choice points.** In `race` (and `race-untuned`), a play that meets choice points (Exam engine, Choice points) is several root candidates, one per answer: `variants(state, action)` probes the play (`sim.choice_points`) and lists the forced keys for every option of the first point, and of the later ones while the count stays within `MAX_VARIANTS` (24; past it the later points are left to the uniform draw). Each (play, answer) races like an action, with the answer forced in every world (`State.forced`); an action's numbers are its best answer's, `stats.choices` maps it to that answer's keys, and `stats.variants` / `stats.vsamples` keep every answer (pooled across helper processes; `_score` picks the best by the objective). So a play's value already includes answering its popup well, and the copy item's spent use is in every candidate's rollouts. `evaluate_choices(state, action, budget)` races only that play's answers, with `budget` seconds (or `max_rollouts`) per answer, and returns `[(keys, mean, rollouts, objective value)]` best first: the road agent's popup lookahead. `plan`, `ucb` and `gnrpa` do not expand (their rollouts and root draw choices uniformly). A forced key that is not among a world's options (a draw before the choice went otherwise) falls back to the uniform draw. Bench (2026-12-09, `bench.py`, 0.5 s a decision, 16 seeds × 氷渡香名江-24, 藤田ことね-24 and the 氷渡香名江 / 葛城リーリヤ / 藤田ことね `-x` configs (葛城リーリヤ-x has no choice point: its row is noise); mean ratio to the old engine, which copied the hand card with the most raw parameter, paired by seed): root expansion 1.203 ± 0.050 (氷渡香名江-24 1.37, 藤田ことね-24 1.20, the others 1.07–1.25); with `--choice-budget 0.5` (the road agent's popup race) 1.240 ± 0.041 (0.44 s a decision vs 0.33); no expansion (`race:expand=False`, every choice drawn uniformly, so no decision at all) 0.938 ± 0.037. A re-run (8 seeds, the five stages that do have the copy item: 葛城リーリヤ-24 in place of 葛城リーリヤ-x) gave 1.18 and 1.25; stages without choice points (氷渡香名江-10 / -20, 葛城リーリヤ-19, 葛城リーリヤ-x) gave 0.92–1.05, noise of the timed budget, and the same fixed number of rollouts took 11.4 s on both engines. So the raw-parameter pick was worth something over a coin flip but far less than searching the answer, and uniform choices inside rollouts are enough once the root searches it.

**race** (default): racing with common random numbers. Each round samples one world: a shuffle of the draw pile (the pile's contents are known, its order is not: the state's stored order, which in the road mirror is arbitrary, is never trusted) and a seed; every action still in the race is played in that same world and finished with `playout`. After 8 rounds, every 2 rounds, an action whose paired difference to the leader is below zero by more than `z` = 2.5 standard errors drops out. It stops at the budget, or as soon as one action is left (so it often uses less than the budget). Means are reported anchored on the leader by the paired difference (lower variance than raw means). With a target, the race runs on reaching it (ties broken by score) and rollouts always go to the end.

`playout` is the rollout policy: one-step greedy on `value` (each legal action applied to a copy and scored; the chosen copy becomes the next state), no random moves (ε = 0 tested best: 0.05 lost 3%, 0.15 lost 6%). `value` dispatches to `value_timed` when `timed` is set (now the default for both `センス` and `ロジック`, mirrored identically in `crates/gk-exam/src/search.rs` and `server/gk/exam/search.py` to `max_abs_diff = 1.137e-13`). Non-timed `WEIGHTS[""]` (still used for `アノマリー`) scores score + the turn multiplier average × (好印象 triangle, 集中, 好調/絶好調, やる気, 元気, 体力, 全力値). Schedule-aware `value_timed` extends `PlanWeights` / `WEIGHTS` with per-turn effective multipliers (`fut[i] * score_boost * score_down`, accounting for turn-end buff ticks when `turn_over` is true), reachable deck `once`/repeatable `ScorePct` finishers (`CardPool::eval_info` / `_card_eval_info`: holds `once` genki/motivation/impression finishers for peak-multiplier turns while dropping reachability to 0 when the card cannot cycle back before exam end), remaining `plays_left`, extra-turn baseline (`turn_val`), excess `好調` stacks beyond remaining turns (`good_excess`, for 絶好調 + threshold events), active `gain_*`/`cost_cut`/`half_cost`/`repeat`/`debuff_immune` buffs (`buff`), `debuff_order` + turn-lockout debuffs (`no_mental`/`no_active`/`no_card`/`slump`, `debuff`), `no_genki` penalty (`no_genki`), trouble cards in active piles (`trouble`), installed triggers (`trig`), and pending `delayed` score/draw and conditional stage-event `If` effects (`delayed`). `tools/exam/tune.py` fits weights by coordinate search on greedy self-play.

**Calibration.** The predicted final (the chosen action's mean) is biased low early in a battle, because the rollouts are played by the greedy `playout`, weaker than the search that really plays them; so it rises over a battle instead of staying flat. `bench.py` measures it: predicted − actual final, as % of the actual, by fraction of turns left (bias / RMSE), and fits the per-bucket factor 1 / mean(predicted / final). At 2 s, 12 seeds (100–111) × 16 stages, main 2026-12-08 (the run above):

| Rollout policy | ≥75% left | 50–75% | 25–50% | <25% | factors |
|---|---|---|---|---|---|
| `ucb` | −52.3 / 54.9 | −34.8 / 38.8 | −17.2 / 21.7 | −5.8 / 10.3 | 2.098 1.533 1.208 1.061 |
| `race` | −19.9 / 29.5 | −11.7 / 20.7 | −4.0 / 11.4 | −0.7 / 6.0 | 1.248 1.132 1.041 1.007 |
| `race`, `センス-timed` | −13.1 / 27.4 | −7.6 / 17.7 | −3.2 / 12.0 | −0.6 / 5.3 | 1.151 1.083 1.033 1.006 |
| `race:types=True` | −18.3 / 29.2 | −10.9 / 19.9 | −3.8 / 12.6 | −0.9 / 6.4 | 1.224 1.122 1.040 1.009 |

Earlier, at 0.5 s, 16 seeds (500–515) × 14 stages, on the engine before dc160cc:

| Rollout policy | ≥75% left | 50–75% | 25–50% | <25% | Mean final vs `race` |
|---|---|---|---|---|---|
| `ucb` (hand-set `heuristic`, 15% random) | −43.1 / 46.6 | −25.4 / 29.7 | −9.9 / 13.9 | −3.1 / 6.6 | 0.850 |
| `race` (`センス` weights) | −16.3 / 26.4 | −6.9 / 15.6 | −1.1 / 7.5 | −0.4 / 4.1 | 1.000 |
| `race`, `センス-timed` weights | −11.8 / 21.8 | −4.2 / 12.4 | −0.7 / 6.6 | +0.1 / 3.9 | 0.969 |
| `plan`, `センス-timed` weights | −11.7 / 22.8 | −4.7 / 13.8 | −1.0 / 7.4 | +0.2 / 4.0 | 0.963 |
| `race:depth=2` | −18.7 / 29.6 | −12.8 / 19.9 | −4.7 / 9.6 | −0.9 / 4.9 | 0.849 |

The timed value shrinks the early bias by about a quarter but does not raise the score (this run 0.97, others +1%: noise), depth 2 is worse on both. RMSE stays large because it is mostly draw luck, which no correction removes. `calibrated(state, mean, solver)` multiplies a mean by the factor for the turns left (`CALIBRATION`: points at 87.5 / 62.5 / 37.5 / 12.5 / 0% left, linear between, flat past the ends; from the 2 s run: `race` 1.248 / 1.132 / 1.041 / 1.007 / 1, `ucb` 2.098 / 1.533 / 1.208 / 1.061 / 1). On the 0.5 s run, fitted on even seeds and checked on odd ones, it took `race`'s bias from −14.8 / −6.4 / −1.3 / −0.7% to +3.6 / +1.0 / −0.5 / −0.6%. It is display only (`evaluate_spread`'s `calibrated`); decisions use the raw means. Refit after a change to the rollout policy (the factors line of `bench.py`'s calibration table).

**ucb**: the first solver, kept for comparison: UCB1 over the root actions, each rollout plays the action and finishes with `rollout` (one-step greedy on the hand-set `heuristic`, 15% random moves), with the stored draw order taken as known. `race-untuned` is race with that rollout.

**Strategic planning (tried, not the default).** Three ways to plan past the root play, each selectable and each measured against `race` at equal wall clock, paired seeds:
- `plan`: race over whole turn plans instead of single plays. `turn_plans(state)` lists the ordered plays to the turn's end (REST, or no plays left), one per distinct result in a scratch world (so two independent cards in either order count once; up to 48 plans). In each world a plan is followed until a step is not playable there (a draw went otherwise), then `playout` takes over; the result is reported per first play. With one play left it is `race`.
- `value_timed` (weights with `"timed": 1`, entry `センス-timed`): a resource is worth the multipliers of the turns that will pay it out (集中 the next `focus_h` turns, 好調 / 絶好調 their remaining turns, 好印象 each turn end while it lasts, スコア上昇量増加 its turns), not the average, so a greedy rollout can see that banking on a Da ×6.7 turn pays at the next Vi ×28.66. Refitted with `tune.py --set timed=1`: the greedy policy alone +7.9% on held-out seeds over the `センス` entry.
- `depth=2` (`race:depth=2`): the rollout policy scores each play after the turn end, the next draw (one fixed draw for all candidates) and the best next play. With the depth-1 weights the greedy policy lost 21% (`センス-timed` at depth 2: −17%), so it was not taken further.

Bench (`race` = 1.000): 0.5 s, 24 seeds (200–223) × 10 stages: `race` with `センス-timed` 1.010, `plan` with `センス-timed` 1.010. 2 s, 16 seeds (300–315) × 11 stages: `plan` with `センス-timed` 1.004, `race:zf=4` (the last runner-up needs 4 standard errors) 0.989. 4 s, 16 seeds (400–415) × 12 stages: `plan` with `センス-timed` 1.002 (think 1.37 s vs 1.33 s a decision). All within the bench's noise, so `race` stays the default: the rollouts already carry the timing (the per-type multipliers are in the state), and the gain from more rollouts (+10% per 4×) is larger than from any of these. `bench.py --trace` prints a game's decisions; on 氷渡香名江-11 (Vi ×28.66, Vo ×12.95, Da ×6.7) `race` builds 集中 from 2 to 84 over the game, plays build cards on the Da turns (T11: 存在感+ then 覚醒, T18 the same) and its score cards on the Vi turns (T9, T12, T14: シュプレヒコール+ first), though not always (T15, a Da turn, opens with シュプレヒコール+).

**GNRPA (trial, not the default).** `gnrpa`: hiro-gakumas-hero's search idea (docs/research/hiro-gakumas-hero.md §4), written from the paper (Cazenave 2020, generalized nested rollout policy adaptation), not their code. Each sampled world (draw pile order and seed) is solved by nested levels: level 0 a softmax playout over move codes (turn, play of the turn, card) plus a bias (REST −1, or with `prior_temp` the tuned `value` after the move over that temperature), level l runs `iters` level l−1 searches and adapts the policy toward the best line so far; each world votes for its best line's first move. Python affords far less than hiro's 2 levels × 60 iterations (about 230 uniform playouts a second here, ×2.6 a greedy one), so the defaults are 2 × 6. Bench, seeds 100–111, all stages, `race` = 1.000:

| Budget | Solver | Mean ratio | Think / decision | Early bias (≥75% left) |
|---|---|---|---|---|
| 2 s (16 stages) | `gnrpa` (2 × 6) | 0.885 | 2.08 s | −28.4% |
| | `gnrpa:level=1,iters=30` | 0.797 | 2.07 s | −22.2% |
| | `gnrpa:prior_temp=3000` | 0.862 | 2.32 s | +30.0% |
| 4 s (17 stages) | `gnrpa` (2 × 6) | 0.960 | 4.08 s (`race` 1.51 s) | −32.4% |

It closes in with time but loses at both budgets while `race` stops early, so it stays a trial. A world's best line knows that world's draws: with the value prior that shows as over-prediction (+30%); with the plain prior the lines are weak (under-prediction worse than `race`'s). The idea may pay in a compiled engine, where hiro's iteration counts are affordable.

**Search research (2026-12-10, trials, none the default).** The question was whether a search can go deep without brute force, as a chess engine does, and what a full produce run needs: thousands of deck evaluations, each a whole-battle estimate. Prototypes sit behind solver names and tools, so nothing live changes: `mcts`, `sh` (`gk/exam/research.py`), `race:model=` / `race:leaf=` (`gk/exam/learned.py`), `race:elim0=`, and `tools/exam/learn_value.py`, `distill.py`, `deckeval.py` (docs/setup.md §7, Search research tools). All runs: `bench.py --rollouts` (equal simulations: the box was at load 15–35 from other sessions, so wall-clock budgets were not comparable), stages 氷渡香名江-24 (集中, copy item), 藤田ことね-24 and 葛城リーリヤ-24 (好印象), seeds 100–107, mean of the per-stage ratios to `race#128` (128 rollouts a decision, workers 1). 8 seeds is coarse: 氷渡香名江-24's per-game sd is about 120k, so only gaps over about 15% on the mean are real.

| Solver | Mean ratio | 氷渡香名江-24 | 藤田ことね-24 | 葛城リーリヤ-24 | CPU / decision |
|---|---|---|---|---|---|
| `race#128` (baseline) | 1.000 | 370k | 202k | 94k | 0.44 s |
| `race#32` (the ranker's race) | 0.834 | 204k | 212k | 85k | 0.16 s |
| `race:elim0=4#32` (eliminate from round 4) | 0.765 | 174k | 180k | 88k | 0.14 s |
| `sh#32` (successive halving, CRN, choice answers expanded) | 0.849 | 263k | 182k | 89k | 0.13 s |
| `sh#128` | 1.008 | 389k | 197k | 94k | 0.52 s |
| `mcts#128` (open-loop UCT, choice answers at the root) | 0.940 | 297k | 193k | 101k | 0.50 s |
| `mcts:pw=0.5#128` (+ progressive widening on the tuned value) | 0.989 | 348k | 202k | 97k | 0.54 s |
| `race:leaf=v1,horizon=3#128` (3 tuned turns, then the learned value) | 0.631 | 265k | 138k | 47k | 0.14 s |
| `race:leaf=v1,horizon=3#384` | 0.627 | 254k | 148k | 44k | 0.30 s |
| `race:model=q1#128` (rollouts greedy on the distilled policy) | 1.044 | 406k | 205k | 97k | 1.55 s |
| `race:model=q1#40` (about equal CPU) | 0.816 | 222k | 181k | 90k | 0.60 s |

Findings, with the dead ends:
- *How the budget is spent.* `race` plays every surviving root candidate (each play × each answer to its choice points) in the same sampled world, finishing with the tuned one-step greedy `playout`; no candidate can drop before round 8. At 32 rollouts and 4–6 candidates that is 5–8 rounds, so nothing is dropped and each candidate gets 5–8 rollouts. The 集中 deck's 204k at 32 vs 370k at 128 is that noise: its per-rollout sd is about 45k at turn 1 against action gaps of a few thousand. Allocation is not the fix: dropping earlier (`elim0=4`) loses, and successive halving, which does drop at 32, ties `race` at 32 and at 128. The ranker's 32 rollouts are too few for 集中 decks whatever the allocation.
- *Tree search.* Open-loop MCTS (a node is an action sequence; each iteration re-samples the draws, ISMCTS availability counts) loses 6% at equal simulations; with progressive widening ordered by the tuned `value` it ties (0.99). It has no common random numbers across root actions, which is what `race` lives on, and at 128 simulations its tree is 1–2 plies under the root, where `plan` (whole-turn plans with transpositions, above) already found nothing. Like GNRPA, it needs 10–100× the simulations before depth pays, so it waits on a compiled engine.
- *Learned state value (`learn_value.py`).* An MLP over generic state features (resources, the next 8 turns' multipliers, buffs, pile sizes) plus a set encoder over cards (a learned 16-d embedding per card name, summed per zone: draw pile, hand, discard), trained on 925k states from 40k tuned-greedy self-play games with decks perturbed to 5–30 cards (4 cores: 6.5 min of games, 2 min of training, numpy on CPU; the box has no CUDA GPU, Intel Iris Xe only). It predicts (final − score) / remaining multiplier with R² 0.78 on held-out states, yet greedy on it plays at 0.67× the tuned greedy, and as a leaf after 3 tuned turns it loses 37% in search. Regressing a state's value on Monte-Carlo returns does not rank sibling plays: their differences are small next to the model's error, and its per-stage bias at turn 1 runs −20% to +68%. Dead end as a move picker or leaf. (gemini's ridge trial found the same sign flips.)
- *Distilled search advantages (`distill.py`), the one that works.* The same network trained on what the search knows: at 20% of the decisions of 1,500 self-play games, every legal play's paired Q (16 common worlds of tuned rollouts, as `race`), target (Q − mean Q) / remaining multiplier, loss on group-centred outputs, so it learns only which play is better (8,654 decisions, 12 min on 3 busy cores, 50 s training). Greedy on it against the tuned greedy, 8 seeds × 41 stages: mean ×1.23, geometric mean ×1.11, median ×1.10, better on 23 of 41; on 集中 ×1.47 (氷渡香名江-24, -19), ×1.51 (-x); on the untuned ロジック decks up to ×4 (篠澤広-5, 花海佑芽); worse on 藤田ことね (×0.65–0.88) and 秦谷美鈴 (×0.66–0.82). Inside `race` it is +4% at equal simulations (noise) but each rollout costs 3.4 greedy rollouts (numpy's per-call overhead on a 4-play batch, not the arithmetic), so at equal CPU it loses (0.82). Expert iteration round 2 (Q from q1's own rollouts, 8,601 new decisions, 30 min): trained on its own data only it is weaker (geometric mean ×1.07, median ×0.98); trained on both rounds pooled (17,255 decisions, `q12`) it is the best: geometric mean ×1.24, median ×1.11, better on 29 of 41 (氷渡香名江-24 ×1.68, 藤田ことね-24 ×1.02, 秦谷美鈴 ×1.05–1.18, 藤田ことね-26 still ×0.74). The data, not the round, is the limit so far: each round's decisions are cheap, and the pool keeps growing. gemini's list of what `value()` ignores (installed `以降` triggers, an upcoming 集中2倍 event, once-only finishers still in the deck) was not checked one by one: the distilled policy learns from the search's Q, which sees all of them, so it needs no hand features for them.
- *Engine speed.* A tuned-greedy playout costs 7–14 ms CPU in CPython (氷渡香名江-24: 136 state copies and about 17k Python calls a game; `apply` 48%, `_fire` 18%, `copy` 9%). PyPy, warmed up, runs it in 6.1 ms against 11.2 ms: 1.8×, held back by the per-copy allocations. gemini's C trial (5,541 vs 65 games/s, 86×) is a hand-written 15-field card model with the stage hard-coded, not the rule interpreter, so it is a ceiling. A Rust port that interprets the compiled rules over a flat, allocation-free state should land at 30–80× (each of the ~17k calls is 0.65 µs in CPython, 10–20 ns compiled). That outweighs every algorithm here: the rollout count is what the bench rewards (`race` 32 → 128: ×1.2 overall, ×1.8 on 集中), the distilled policy's 3.4× rollout cost drops to near nothing once the model runs in the same compiled loop, and MCTS / GNRPA only need depth once 10–100× simulations are affordable.

**Deck evaluation (produce research).** `deckeval.py` builds one-card variants of a stage deck (remove, add, swap, upgrade) and scores cheap estimators against a reference: each variant's mean final over 16–24 seeds played by `race@64` (memsets' race at double rollouts), every variant on the same seeds.
- *The reference itself is the problem on 集中 decks.* 氷渡香名江-24, 16 variants × 16 seeds: per-game sd 124k against variant means of 246–329k; the split-half ρ (even vs odd seeds) is −0.53, so 16 strong-play games per deck cannot rank one-card changes, at 167 CPU s per deck. Ranking them by search-played games would take hundreds of games per deck. No estimator could be scored against it (greedy@256 ρ 0.19, race@8 ρ 0.54, all noise). 藤田ことね-24 (好印象, per-game sd 35k, variants 119–191k, reference 24 seeds, split-half ρ 0.73) can be scored: Spearman ρ against the reference and the share of the 53 clearly ordered pairs (paired gap > 2 s.e.) each estimator orders the same:

| Estimator | ρ | Pairs | CPU / deck | Decks / s / core |
|---|---|---|---|---|
| `race@64` games × 24 (reference) | | | 237 s | 0.004 |
| `race@8` games × 24 | 0.77 | 100% | 39 s | 0.03 |
| tuned greedy × 16 / 64 / 256 | 0.68 / 0.92 / 0.94 | 91 / 100 / 100% | 0.18 / 0.73 / 2.8 s | 5.5 / 1.4 / 0.36 |
| greedy × 16, coupled deal (every reshuffle) | 0.95 | 100% | 0.18 s | 5.6 |
| greedy × 64, coupled | 0.90 | 100% | 0.73 s | 1.4 |
| learned value `v1` of the turn-1 state, 1 deal | 0.66 | 93% | 2 ms | 455 |
| same, 16 deals | 0.63 | 89% | 34 ms | 30 |
| greedy on `v1` × 16 | 0.74 | 91% | 0.48 s | 2.1 |

  On this 好印象 deck the tuned greedy ranks deck changes as the search does (ρ 0.92–0.95, every clear pair), and coupling makes 16 games do what 64 do: 0.18 CPU s a deck, 5.6 decks a second a core, about 20 a second on the 4 search cores. The learned turn-1 value orders 93% of the clear pairs with no playout at all (455 decks a second a core): a screen, not a judge. On 集中 decks the greedy under-plays (×0.4 of the search's mean on 氷渡香名江-24), so its ranking there is unverified; that is where the distilled policy (×1.68 the greedy there) belongs.
- *Common random numbers for decks.* `stage.build(cfg, seed)` shuffles `range(len(deck))`, so a deck one card longer gets an unrelated deal and same-seed pairing does nothing for adds and removes. `deckeval.build_keyed` (`full=True`) deals by hash(seed, reshuffle count, card name without "+", copy number): every card the two decks share keeps its relative order in every reshuffle (the rng's `shuffle` is replaced, `sim.py` is untouched). Variance of the paired difference to the base deck, 128 greedy worlds, sample multiplier against unpaired sampling (median over variants):

| Change | 氷渡香名江-24 same seed | keyed (first deal) | keyed (every reshuffle) | 藤田ことね-24 same seed | keyed (first deal) | keyed (every reshuffle) |
|---|---|---|---|---|---|---|
| add a card | 1.1× | 1.3× | 1.7× | 1.4× | 1.9× | 2.1× |
| remove a card | 1.0× | 1.5× | 2.1× | 1.1× | 1.8× | 2.2× |
| swap | 1.0× | 1.7× | 1.7× | 0.9× | 1.6× | 1.9× |
| upgrade | 13.9× | 13.3× | 24.2× | 12.9× | 18.9× | 17.5× |

  So coupling halves the games needed for add / remove / swap, and an upgrade is already compared nearly for free by same-seed pairing (same deck size, same positions). gemini's 16–20× for upgrades is against unpaired sampling, and its 4× for removals did not reproduce (2.2×).
- *Throughput summary* (per core of this box, an 18-turn battle; a 25–30-card produce deck costs about the same a game, since the hand is still 5): search-played games 0.004–0.03 decks/s; coupled greedy × 16 5.6; distilled-policy playouts × 16 ≈ 1.6 (3.4× a greedy playout in numpy); learned turn-1 value 455. A compiled engine multiplies the playout rows by the port's 30–80×: coupled greedy × 16 at 170–450 decks a second a core.

Recommendation. Live play: keep `race` (the bench cannot separate `sh` or `mcts:pw` from it, and they are not better at 32). The gain left in Python is the rollout policy, and the distilled policy is the one learned method that beats the tuned greedy, but only once its inference is cheap. Do the Rust engine first (the rule interpreter over a flat state, `sim.py` kept as the oracle and differential-tested on every rule), then run the distilled policy inside it as the rollout policy, re-distilled each round (expert iteration), and only then try depth (`mcts:pw`, root-paired GNRPA) with 30–80× the simulations. Ranker and produce: raise the race to 128 rollouts for 集中 decks now (the ranker's 32 is the measured gap). Compare deck variants with coupled deals (`build_keyed` with every reshuffle; worth 2× for adds and removes, and upgrades are already paired by the same seed). Screen with the learned value, rank with 16 coupled greedy playouts (distilled-policy playouts on 集中 decks), and confirm only the close calls with search-played games. Keep training the distilled policy, and train the deck value on its outcomes rather than the greedy's.

**Rust battle & search engine (`gk_py`).** Rust `gk_py` (`crates/gk-exam` + `crates/gk-py`, built to `target/release/libgk_py.so` via `cargo build --release -p gk-py` or `tools/exam/build_rust.py`) is the single implementation for both battle simulation (`sim.py`) and search/rollouts (`search.py`, `memsets.py`, `produce_pick.py`); there is no duplicate pure-Python simulator or search fallback. `gk.exam._rust` loads `gk_py` dynamically (`GK_PY_SO` overrides the path; falls back to an installed `gk_py` module, otherwise raises `RuntimeError("gk_py extension not built; run: cargo build --release -p gk-py")`). Because `sim.State` directly wraps a live `PyExam`, `_rust.state_to_exam(s)` clones it in microseconds without JSON snapshot serialization. `search.evaluate`, `search.evaluate_spread` (including forced single-action moves), `search.evaluate_choices`, `search.value`, `search.greedy`, and `search.playout` delegate directly to `PyExam` (`race` with overrides `z`, `zf`, `eps`, `depth`, `min_rounds`, `elim0`, `expand`, `only`, `weights`, `model`, `horizon`; and `beam` via `beam_evaluate` with `width`, `depth`, `worlds`, `mode`, `rollout_depth`, `expand`, `only`, `weights`, `model`) and return the Python `Stats` / dict / list shapes (`samples`, `traces`, `choices`, `variants`, `vsamples`, `choice_values`, `value`, `objective`) so `road.py`, `live.py`, `stage.py`, `deals.explore`, `projection`, `spread` and `pool` work untouched. Rust releases the Python GIL (`py.allow_threads`) and uses `GK_RUST_WORKERS` threads (default 2, keeping CPU headroom while `road.py` runs `ahead` and `start_choice` concurrently on `asyncio.to_thread`). Research prototypes (`mcts`, `sh`) remain in `research.py` and call Rust `search.value`/`search.playout`. In `memsets.py`, `Runner.greedy` batches compatible configs into Rust `gk_py.rollout_deck` (coupled deals with per-seed `type_counts` turn-schedule sampling) and `Runner.race` uses `PyExam.play_game` over a `ThreadPoolExecutor` (GIL released, no forked processes); `memsets.rollout_decks` exposes the coupled deck evaluator directly.

**Multi-turn beam search (`solver="beam"`).** `crates/gk-exam/src/search.rs:beam_evaluate` (exposed via `PyExam.beam_evaluate` and `search.evaluate(..., solver="beam[:width=48,depth=10,worlds=8,mode=auto]")`) performs ply-by-ply multi-turn beam search tailored to known deals (`s.known`) and backward Fisher-Yates reshuffle prediction (`s.reshuffle_u`):
- **World sampling & determinism:** samples `W` coupled world realizations via Latin Hypercube Sampling (LHS) over `s.reshuffle_u` intervals (and uniform `[0, 1)` beyond `reshuffle_u.len()`), collapsing automatically to `W = 1` when `s` is provably deterministic (no unknown deck cards and either no reshuffle possible or point-pinned `reshuffle_u`).
- **Choice points & discard-entry order:** expands root and interior choice points (`初星オブジェ(紫)` copy choices, etc.) and deduplicates transpositions with a 128-bit state key that preserves exact `s.discard` and `s.hand` order whenever `reshuffle_u` is active, so alternative play orders and `once`-card removals actively manipulate post-reshuffle draw order. Stratified beam pruning reserves a floor of beam slots per root candidate to prevent root starvation while committing only completed plies before budget expiry.
- **Modes (`mode=auto|pimc|shared`):** `pimc` runs a determinized beam in each of `W` LHS-coupled worlds in parallel across `workers` threads (with per-wave soft deadlines); `shared` expands a single deterministic prefix tree up to the first uncertain draw/unpinned reshuffle (Phase 1, ~45% budget) and then refines the top-2 frontier trajectories per root candidate across additional coupled CRN worlds for the remaining budget (Phase 2), eliminating small-`W` post-reshuffle variance and clairvoyance bias. `auto` selects single-world beam when deterministic, `pimc` when `reshuffle_u` has active intervals (`reshuffle_pos < len(reshuffle_u)`), two-phase `shared` when only `s.known >= 3` is known, and unbiased CRN `race` when neither opening draws nor active `reshuffle_u` remain.
- **Live opt-in (`GK_KNOWN_SOLVER`):** `road.py` keeps `race` as the default because `beam` uses ~1.8–2.1× the mean think time of early-eliminating `race` and does not yet beat `race` on every stage at every budget when `reshuffle_u` only partially covers later reshuffles. Setting `GK_KNOWN_SOLVER=beam` (or `beam:mode=shared`, etc.) enables it in `road.py` (`Ahead` and on-demand decisions) exclusively on positions with `s.known > 0` or active `s.reshuffle_u`.
- **Benchmarks** (`tools/exam/beam_bench.py` on 6 saved known deals × 2 ground-truth `true_u` seeds, `workers=2`; `tools/exam/rust_bench.py --idolroad --known --limit 30` on 30 fixed-seed `idolroad` problems):
  - *Saved known deals (`known+ru`, geo-ratio vs `race`, mean think/decision):* `beam` (`auto`, `width=48,depth=10,worlds=8`) scores `0.984×` @ 0.5 s (3/6 wins, 0.40 s vs 0.22 s), `0.979×` @ 1.0 s (4/6 wins, 0.70 s vs 0.36 s), `1.018×` @ 2.0 s (3/6 wins, 1.25 s vs 0.58 s); `beam:mode=shared` scores `1.020×` @ 0.5 s and `1.009×` @ 1.0 s. Stages with deep multi-reshuffle `reshuffle_u` show consistent large gains (`葛城リーリヤ-24` ru=33: `+11.9%` to `+36.7%`, `有村麻央-12` ru=31: `+0.9%` to `+6.8%`, `有村麻央-10` ru=47: `+6.8%` to `+7.3%` at 1–2 s), whereas partial-coverage stages (`氷渡香名江-12` ru=11) suffer under 8-world PIMC past R1 (`-15.6%` to `-39.3%`) but gain `+11.2%` under `beam:mode=shared` at 1.0 s.
  - *Saved known deals (`known-only`, opening `s.known` without `reshuffle_u`):* `beam` (two-phase `shared`) scores `0.990×` @ 0.5 s (4/6 wins), `1.011×` @ 1.0 s (4/6 wins, up to `+39.6%` on `氷渡香名江-24`), and `0.854×` @ 2.0 s (3/6 wins).
  - *Fixed-seed known-opening `idolroad` (30 problems, `--known`, vs-oracle geo-ratio):* `rust-race` vs `rust-beam:mode=shared` — **0.5 s:** `0.7798` vs **`0.8052`** (`+3.3%`, Anomaly `+7.7%`, Logic `+5.7%`); **1.0 s:** `0.8356` vs `0.8105` (Logic `+9.6%`); **2.0 s:** `0.8036` vs **`0.8524`** (`+6.1%`, winning all 3 plans: Anomaly `1.0772 → 1.1208`, Sense `0.7357 → 0.7830`, Logic `0.5827 → 0.6360`, hiro-29 `0.7747 → 0.8242` vs hiro `0.5960`). On hidden-deck `idolroad` (`s.known = 0`, 0.5 s), pure PIMC `rust-beam:mode=pimc` drops `0.7695 → 0.7380` from clairvoyance bias (though Logic still rises `0.5741 → 0.6264`), confirming why `auto` falls back to `race` when draws are unknown.

**Bench** (`tools/exam/bench.py`, docs/setup.md §7): each game is `stage.build(config, seed)` played to the end; at each decision with more than one legal action the solver gets a copy whose draw pile is reshuffled by a hidden rng and the budget; its action is checked legal and played on the real state, with the solver's answers to the play's choice points (`stats.choices`; `--choice-budget S` first races them S s per answer with `evaluate_choices`, as the road agent does; other choice points are drawn uniformly). Paired by seed (the same draws until the plays differ). Results on the saved 氷渡香名江 stages (10 at first: 4–12, x; 16 in the latest run: 4–12, 14, 16–20, x; センス, 8–25 turns), this box (12 cores, with the game running), all `race` numbers with the final weights unless noted:

| Run (seeds × 10 stages) | Solver | Mean ratio to the run's first | Think per decision (mean / max) |
|---|---|---|---|
| 0.25 s, 24 × 10 (seeds 0–23) | `ucb` | 1.000 | 0.255 / 0.46 s |
| | `race` with the 2nd / 3rd weight fits | 1.131 / 1.159 | 0.17 / 0.53 s |
| | `race` | 1.174 | 0.173 / 0.51 s |
| | `race`, budget 1 s | 1.295 | 0.466 / 1.15 s |
| | `race`, 4 processes, 0.25 s | 1.302 | 0.165 / 0.54 s |
| 0.25 s, 30 × 10 (first version) | `race-untuned` vs `ucb` | 1.066 | 0.19 / 0.41 s |
| 2 s, 16 × 10 (held-out seeds 100–115; engine before 眠気 / dc160cc) | `ucb` | 1.000 | 2.005 / 2.24 s |
| | `race` | 1.083 | 0.746 / 2.45 s |
| **2 s, 12 × 16 (seeds 100–111; main 2026-12-08 21:40: back-filled stages, engine fixes)** | `race` | 1.000 | 1.077 / 3.03 s |
| | `ucb` | 0.876 | 2.016 / 2.42 s |
| | `race`, `センス-timed` | 0.967 | 1.083 / 3.35 s |
| | `race:types=True` (unread turn types sampled per world) | 0.982 | 1.100 / 2.93 s |

Latest 2 s run, mean final per stage `race` / `ucb` (paired Δ ± s.e.): 4: 79757 / 71590 (−8166 ± 10030), 5: 96679 / 75619 (−21060 ± 5997), 6: 38672 / 39732 (+1060 ± 2502), 7: 90215 / 83058 (−7157 ± 4003), 8: 82067 / 73255 (−8812 ± 7165), 9: 151424 / 133471 (−17953 ± 13181), x: 342416 / 314985 (−27431 ± 25126), 10: 136464 / 116504 (−19961 ± 12458), 11: 125873 / 115370 (−10503 ± 4753), 12: 86959 / 84530 (−2429 ± 8347), 14: 117854 / 124662 (+6808 ± 15779), 16: 118516 / 97159 (−21357 ± 17179), 17: 194489 / 157282 (−37206 ± 29645), 18: 376897 / 232049 (−144848 ± 38893), 19: 351168 / 284777 (−66391 ± 28111), 20: 123580 / 103244 (−20335 ± 5889). `race` p10 ≥ `ucb` p10 on 14 of 16. The earlier 2 s run (pre-fix engine, 10 stages) had `race` +8.3%; the fixed engine and the harder late stages (18–20) widen the gap. `race` stops when one action is left, so it used about half its budget.

What made the difference, in order: tuned rollout weights (the greedy policy alone scores ×1.7 of the hand-set weights' greedy), more rollouts (1 s vs 0.25 s: +10%, 4 processes at 0.25 s: +11%), not trusting the stored deck order and pairing actions on common worlds (`race-untuned` vs `ucb`: +7–8%), no random rollout moves. Tried and dropped: truncated rollouts scored by `value` after 3 or 6 turns (−5% / ±0 at less time), other elimination thresholds (z 3.5 / 5 / none: within noise). The bench has about ±3% noise on its mean ratio at 24 seeds × 10 stages. The weights were fitted on these stages (other seeds), so the gain on another idol's deck is untested; `tune.py --stages` on that idol's saved stages refits them.

**gakumas-bench** (the public problem set hiro-gakumas-hero reports on): `tools/exam/gbench.py` converts its problems onto our rules and scores the solver as a share of the best-known score. See the gakumas-bench section below.

### Fidelity against real battles

`tools/exam/fidelity.py` (`GK_DATA=… server/.venv/bin/python tools/exam/fidelity.py [--trace GLOB] [--worst N] [--rows]`) replays every `data/road/traces/*.jsonl` in a fresh mirror built from its stage config (the trace's `.config.json` snapshot when it has one, else `data/road/stages/<idol>-<stage>.json`; compiled with the current parser), synced to each row's HUD (体力, 元気, score), the status list at a turn's start, the hand, and the turn's type (the schedule's % for that type, else the HUD's). It applies the card that really left the hand and compares the engine with the next row: a "play" when the next row is in the same turn (score delta, 体力, 元気), a "turn" when the play ended the turn (the same after turn end and the next start, plus every status the road agent reads). It prints exact / within-5% rates, the worst mismatches with card texts, unparsed text in played cards, items and events, and notes. OCR noise is handled: a score off the longest non-decreasing run of scores, or 体力 above the maximum, is dropped; a card still in the next hand, or a play that changed nothing on screen, is a missed tap (undone); a turn-ending play is also replayed without the play, and when that fits the next turn's reads better (the tap missed and the turn ended anyway: twice so far, 覚醒 as the last card next to 眠気) it is noted and not compared.

**Stage 19 study** (氷渡香名江-19, 2026-12-08, `tools/exam/replay.py`). The road agent took 1st with 388,462 while its mirror predicted 540–620k from turn 10. Replayed free from turn 1 (`replay.py` keeps the engine's own score and statuses; only hands and plays come from the trace), the engine now ends on 388,462, the game's exact final, once four things are right:

| Cause | Kind | Effect on the same plays |
|---|---|---|
| T15 and T17 held copies of the T16 / T18 events (the schedule doubling fixed in 9230194; the saved stage file was edited to drop them) | stage parse | the T17 copy of 「以降、ターン終了時、スコア+15(3回)」 adds 3 hits at 集中 ~146 to every turn end from T17: +177k (565k instead of 388k). This is most of the predicted-vs-real gap |
| メタモルフォーゼ(披露) ×1.25 was added to スコア上昇量増加 100% (×2.25) instead of multiplying it (×2.5) | engine | −37k (351,615 with the old engine) |
| two taps played the card beside the one meant: T2 立ち位置チェック+ for ひと呼吸+, T11 コール&レスポンス+ for リアクションの基本, each the turn's last play | mirror desync | the mirror kept the wrong card's once, delayed and trigger effects (now `which_landed`). The trace predates `misplay`, so both rows were annotated by hand (`"by": "hand…"`); without them `replay.py` gives 497,027 |
| 集中強化 rounds the boosted 集中 up before ×1.5 | engine | 104 points (T11) |

The other reads: the HUD score's few misreads (20415 for 20413, 2041, 8500, 19849 for 198,496) were rejected or harmless; 絶好調 and 消費体力減少 never showed in the status list at T19–T20 though the score shows them on (the mirror zeroed them, so it predicted low there; the list is now read to its foot). Two road-agent problems are left open: the hand read gives 2–3 cards when the game holds 4–5 (in all traces, 30 of 211 same-turn hand changes show cards that cannot have been drawn), and the cause of the taps that played a neighbour is not known.

What it cost: the race solver (1 s a decision) self-plays the corrected stage to a mean of 603k (median 568k, p10 473k, 12 seeds; `bench.py`). In paired games (12 seeds, `tools/exam/blind.py` plus a variant with the T17 copy in the solver's view only), seeing at most 3 hand cards cost −110k ± 27k (528k → 418k), the spurious event in the solver's view alone −19k ± 38k (noise), both together −136k ± 41k (392k, about what the game gave). So the hand read, not the model, cost the most score; the model errors are what made the prediction wrong.

Under the corrected model (`replay.py --think 2` from the real states, one run each, so a few % is noise) the search would have played differently in a few places: 魅惑の視線 at T9 instead of 精神統一 (+47k: 絶好調 4 turns over T9–T12 while 好調 is 14–15 roughly doubles the T10–T11 Vi hits); 精神統一+ at T16 and T18 rather than 覚醒 / 魅惑の視線 (+45k / +28k: 集中強化 20% on the 集中-heavy hits into the T20 Vi turn); シュプレヒコール+ before 存在感+ at T20 (+5k). The marginal values on the real line (`replay.py` with a status bumped at one turn start): +1 集中 before T12 (集中2倍) ≈ +4.5–5k against +1.0–1.9k after; +1 好調 turn ≈ +9–15k (it raises 絶好調's bonus at T19–T20); +1 絶好調 at T11 ≈ +24k but 0 where no hit follows. About half the final came from T20, the only Vi (×34.83) turn after the 集中 doubling (T20's turn end alone: +99k).

Run on 2026-12-08 (2 traces, 氷渡香名江 stages 11 and 12, 20 turns): play score 25/25 exact, play 体力 34/34, play 元気 23/23; turn score 16/16, turn 体力 25/26, turn 元気 18/19 (both misses one misread 元気 at turn 1), statuses 63/63. Before the fixes: play score 46%, turn score 11%, statuses 48%.

**Divergence report** (`tools/exam/divergence.py`, 2026-12-10; command in docs/setup.md §7). fidelity.py's one-step checks over every usable trace, each check carrying what fired besides the card (`fidelity.Fired`: P item and stage-event triggers, a card's 以降… triggers, delayed effects, 好印象's turn-end hit), grouped by card, by what fired, by stage, by idol, by status and by 体力 / 元気, the groups whose errors share a sign ranked first (a systematic error, not a misread). Config per trace: the snapshot; else, when the stage file's deck lacks hand cards (another set's battle overwrote it), the one memory set of the ranker's results whose multipliers are the HUD's and whose deck holds every hand card (`memset_config`, with every master P item of the stage); else the stage file or `-x-` guess. Left out: a trace that starts after turn 1 (a resume filed as its own trace), and the rows after a resume gap (`traces.resumes`): the mirror rebuilt there loses the 「以降…」 triggers installed before the cut, so neither engine nor mirror could know them. `--custom customs.json` (`{idol: {card: [lines]}}`, outside git) adds customised cards the configs lost; `tools/exam/customs_from_log.py` builds it from the road agent's 「customised:」 log steps (`journalctl --user -u gk-actions | …`), `--add` for one no log shows. It also lists the free-running finals (`traces.run` from turn 1) against the result screens. `tools/exam/set_vs_real.py` plays a memory set's ranker config (`memsets._race`) in variants against the set's real battles.

On the 114 traces of 2026-12-10 (68 used: 17 start mid-battle, 29 `-x-` fit no stage file), main → this change, without / with `--custom`:

| Check | main | this change | main + custom | this change + custom |
|---|---|---|---|---|
| play score exact | 405/597 = 68% | 443/597 = 74% | 471/597 = 79% | 536/597 = 90% |
| turn score exact | 346/703 = 49% | 365/705 = 52% | 479/704 = 68% | 576/706 = 82% |
| statuses exact | 1555/1996 = 78% | 1576/2003 = 79% | 1738/2000 = 87% | 1789/2005 = 89% |
| 好印象 at turn start | 143/416 (41 high / 232 low) | 148/419 | 324/418 | 360/420 (31 / 29) |

What the top groups were, and why:

1. **「以降、スキルカードをN回使用するごとに」 counts from the card after the one that installs it** (engine, `sim.apply`; 葛城リーリヤ-24-1796763946: 夏夜に咲く思い出+ at T2, its +4 came on the 5th card after it, then the 10th). Counting the installing card fired one card early: with it, play score exact 80% → 90% and turn score 71% → 81% on the custom-supplied run; 夏夜に咲く思い出+'s group went from 41 of 44 off to 13 of 46.
2. **The hand read names a P図鑑 一-spelt base card as the + card** (mirror, `traces._pile_name` / `in_hand`). P図鑑 spells 虹色ドリーマ一 with a kanji 一, so the road agent matched the battle's 「虹色ドリーマー」 to 「虹色ドリーマー+」; the mirror then made a + card (好印象+4) the deck never held (the memory's is the base, +1). Now a + read whose folded name is a 一-spelt pile card, with no + copy in the piles, is that card; `sim._upgrade` likewise finds the + card of an 一-spelt base (an in-battle 強化 left it plain before, and the + read would now map back to the base). 「虹色ドリーマー+」 went from 16 of 17 turn checks engine-high to too few mismatches to rank.
3. **A misplay the hands contradict is ignored** (mirror, `traces.misplay`; not when the next hand read is partial, `hand_partial`): the road agent's `which_landed` compares its mirror with a HUD read, so a mirror already off (or a read before the animation ends) blamed the wrong card: 16 of the 22 same-turn misplays of 2026-12-09 left the meant card's count down and the named one's unchanged (氷渡香名江-24 T1 in five battles: 大胆不敵+ left the hand and the next turn showed its 集中+6 / 好調+4, but the misplay named 表情の基本, still in hand).
4. **Customised cards missing from the configs**: not rules, but the largest errors. (a) 藤田ことね's ラブリーウインク+ is customised to 好印象の195%分 (the road agent read it: 「customised: ラブリーウインク+: 好印象+5 / 好印象の195%分」; it fits every play, e.g. T5 at 好印象 48: 94 × 17.05% = 1,603 exact), but the stage file was overwritten by a set without it and the catalogue never had it, so ラブリーウインク+ scored about 0.46–0.66 of the game. (b) **輝くキミへ+ 「持続効果+」**: its trigger becomes 「以降、スキルカード使用時、好印象の50%分パラメータ上昇、好印象+1」. In every 葛城リーリヤ and 藤田ことね trace, 好印象 was exact until 輝くキミへ+ was played and from then on 1 short per later card use (2 under 好印象増加量増加+100%, the installing card itself not counted), and in no trace without it; gakumas-tools' customisation table names exactly this (`kagakimi1`). road.py's `customised` only took a card whose in-battle text differs from P図鑑 in its numbers, so a customisation that adds a clause was never read. Fixed by Card customisations: clause edits are read too, and the scouts' recorded in-battle text 「…好印象の50%分スコア上昇・好印象+1」 is master's 持続効果+ pick exactly.
5. **The memory catalogue holds almost no customisations** (one each for 氷渡香名江 and 藤田ことね, none for 葛城リーリヤ: only road-memories-check wrote them; road-clear battles now write them too, and `customs_from_reads.py --write-catalogue` back-fills: Card customisations), so the set ranker plays these idols' decks uncustomised. For 葛城リーリヤ-24 that is most of the gap between the ranker (90k at 32 rollouts, 94k at 128) and the real finals (84–147k, mean 123k); its battles replayed free with the custom end −20% to −50% off the result screen rather than −31% to −59%, the rest still unexplained (below). 藤田ことね-24's ten went from −6%…−28% to +2%…+18% (six within 4%).

**Customisations from recorded reads** (2026-12-10, Card customisations). The same frozen copy of the data (116
traces, 70 used), main against this change. "reads" is `--custom` with `customs_from_reads.py`'s records (no
hand-entered line); "catalogue" is no `--custom` after `--write-catalogue` on the copy, so only the memory-set configs
(20 traces) gain:

| Check | main | this change | this change, catalogue | main + reads as lines | this change + reads |
|---|---|---|---|---|---|
| play score exact | 478/635 = 75% | 480/635 = 76% | 487/635 = 77% | 578/635 = 91% | 580/635 = 91% |
| turn score exact | 392/735 = 53% | 392/735 = 53% | 404/735 = 55% | 606/735 = 82% | 604/736 = 82% |
| statuses exact | 1630/2069 = 79% | 1630/2069 = 79% | 1630/2069 = 79% | 1806/2069 = 87% | 1853/2071 = 89% |
| 好印象 at turn start (engine high / low) | 148/419 (26 / 245) | 148/419 | 148/419 | 360/419 (30 / 29) | 360/420 (31 / 29) |

Without `--custom` this change also rewrites each config's older line-list customs through master picks
(`divergence.master_records`: 200％スマイル+ and オトメゴコロ+ from the stage files; a non-customisable card's noisy lines,
柔らかな光の中で+ with its numbers swapped, are dropped). The statuses gain over main + the same lines comes from the
`memories` filter: オトメゴコロ+'s やる気消費2 is 世界一可愛い私#4's, and a set without #4 now plays it stock. The
藤田ことね-24 memory-set battles replayed free from turn 1 went from −7%…−30% off the result screen to +2%…+18%
(six of ten within 4%); 葛城リーリヤ-24's from −31%…−59% to −20%…−50%.

**氷渡香名江 stage 24** (ranker 209–257k, real 204,549 / 278,528 / 280,419 / 367,281). The engine is not the cause: replayed free from turn 1 on the real plays it ends on 367,281 and 204,549 exactly and within 3.4% on the third. `set_vs_real.py` on the ranker's top set (36 seeds each): race at 32 rollouts a decision (the ranker's default until 2026-12-10, now 128: Race depth) 211k mean (p10 104k, p90 375k); at 128 rollouts 325k (p10 198k, p90 484k). The live agent searches 2 s a play, far more than 32 rollouts, so the ranker scores her sets with a much weaker player than the one that plays them. 集中 decks need the depth (sequencing 集中 before the Vi turns and メタモルフォーゼ(披露)); 葛城リーリヤ's 好印象 deck gains only 5% from 32 to 128 (90k → 94k), so a 32-rollout race also biases a comparison across plans. Dead ends: the real turn-type order instead of the per-seed draw (204k at 32 rollouts, 330k at 128: no change; an earlier 12-seed run that said +55k was noise); the stage's second master P item 「ターンスキップ時、次のターン、スキルカードを引く」 (road.json kept one P item per stage before masterdata.py's PITEM fix; adding it gave 179k vs 195k at 12 seeds, noise). The turn-type order is fixed per (stage, memory set): every battle of one set saw the same order, other sets of the same stage other orders with the same counts, always ending lowest → middle → highest as `memsets.seeded` draws; a ターン追加 shifts it by one.

Still unexplained: 藤田ことね's T2 オトメゴコロ+ at 好印象 5 gives the game 2 好印象 less than the engine (5 + 5 + 2 + ピッグドリーム貯金箱+'s 5 = 17; the game shows 15, from the next turn's 27). Either the Main's item is the non-+ (+3) or 「好印象が10以上の場合」 is checked before the card's own +5; no trace separates the two. 夏夜に咲く思い出+'s +4 still lands one card off in a few 藤田ことね-24-1796796257 plays (+81, +161). Score deltas of 0 in the game where the engine scores (氷渡香名江-21 T17–T18, the last turns) are stale HUD reads. The 篠澤広-5 and 秦谷美鈴 stage files lack hand cards (another set's), and their finals are 10–440% off: those configs, not the rules, until a snapshot exists. 葛城リーリヤ-24 free-running finals are still 20–50% low with the custom; 葛城リーリヤ-22 is −42%.

### Added turns

The game's rule for ターン追加 (2026-12-10, from the road traces). **The schedule never moves**: the HUD's turns-left dial counts the scheduled turns only, so the game's turn is always N − dial + 1 (N the scheduled count), and stage events and turn types follow that turn, which before turn N is also the count of turns played. **The added turns are played after turn N**, one per ターン追加, each with the dial held at 1, the last scheduled turn's type and multiplier, and no stage event. **「Nターン後」 counts turns played**, so it can land in an added turn (gakumas-tools decrements each delay at every turn end, `EffectManager.decrementDelay`; its `TurnManager` also takes an added turn's type from the last scheduled turn). The engine already ran this way (`ExtraTurn` grows `max_turns` and appends the last multiplier and type; events and delays are keyed by the absolute turn).

Evidence:

- 葛城リーリヤ-24-1796763946 played 私がスター+ at T2 and T6 (each ターン追加+1): the dial went 17 → 16 at T3 as usual, all 32 rows' HUD types match the schedule at N − dial + 1, and T18, T19 and T20 were all at dial 1, type vi (the last). 秦谷美鈴-13 (私がスター at T10: T12 and the added T13 at dial 1, vo) and 篠澤広-5-1796784700 (私がスター at T12: T13 at dial 1, vo, the last type) the same.
- The メタモルフォーゼ countdown (the turns of (支度) left, a clock of its own) gives the same N − dial + 1 in every trace that shows it, and never the agent's own count where they differ (氷渡香名江-18, -20, -22, -23; up to 7 apparent adds in one trace).
- Stage events land on N − dial + 1: 秦谷美鈴-12's T14 event 「スコア上昇量増加50%(5ターン)」 first shows at dial 5 (18 − 5 + 1), and 氷渡香名江-20's T2 「不調19ターン」 first shows at dial 10 (11 − 10 + 1) and its T8 「スコア上昇量増加200%」 on the turn after T7 (dial 5), whose dial read missed the drop (T9 read 3 = 11 − 9 + 1).
- 藤田ことね-26-1796835875, the resume that looked like "the schedule does not count an added turn" (cut at the agent's T13 with 5 left, resumed as turn 12 with 5 left): that deck, its items and the stage's events hold no ターン追加 at all. The agent's T13 came from a false add at T3: the dial read stayed 15 at the T2 → T3 change, and after 仕切り直し+ redrew the hand the next read gave 14, a second "turn change" within T3. The game's 12 with 5 left is 16 − 5 + 1.

So the apparent added turns above dial 1 (43 traces before 2026-12-10 show some apparent add) were the live agent's misreads (a held dial above 1 under a changed hand: a missed tap, a redraw, a stale dial), not the game's; the agent's `turn` in those rows runs ahead of the game's from the first one, which put the mirror's stage events and turn types a turn early. The live agent now counts a held dial only at 1 (アイドルへの道 battles, ターン追加), and the trace reader puts old rows back in the game's numbering (`traces.game_turns`, Road trace replays). The start-of-battle schedule reads in the run log (「stage: turn 1/N … turns …」) agree: of the 335 rows of 25 traces whose two numberings differ, 334 match the schedule's type in the game's numbering and 76 in the agent's. The stage files' `turns` (`data/road/stages/*.json`) were written from the HUD at the agent's turn, so the ones saved before 2026-12-10 carry the shifted types; the trace's snapshot or the run log's schedule read is the reference. A held dial above 1 can also be a real turn change the dial missed: in 14 old traces the 5 → 4 drop was never read (the dial read 5 for the whole turn after it), so the live agent also takes the HUD showing the next turn's scheduled type as a turn change (`held_dial_shows_next_turn`; on the logged schedules it catches 9 of the 12 such changes and flags none of 34 same-turn hands; a turn change with an unchanged type is still left to the next drop).

Divergence on a frozen copy of the 116 traces of 2026-12-10 (`divergence.py`, exact), main → `game_turns`, with `--custom`: play score 554/616 = 90% → 571/621 = 92%, turn score 591/721 = 82% → 603/714 = 84%, statuses 1813/2034 = 89% → 1827/2005 = 91%; on the 43 traces with an apparent added turn: play score 90% → 95%, turn score 283/350 = 81% → 294/342 = 86%, statuses 859/991 = 87% → 873/962 = 91%. Without `--custom`: turn score 53% → 54%, statuses 79% → 80% (43 traces: 49% → 50%, 74% → 77%). The check counts move because rows now group into the game's turns. Two cases stay wrong in old traces, since a row records the dial after the agent's clamp, not whether it was read: a stale dial at a real turn change whose agent changes do not add up (left at the turn before), and repeated taps at dial 1 counted as more added turns (秦谷美鈴-12's last row).

### Assumptions to check against the live game

Confirmed by the road traces (tools/exam/fidelity.py, 氷渡香名江 stages 11–12, センス/集中):

1. 好調 ×1.5; 絶好調 adds 0.1 × 好調 turns to 好調's bonus; 集中 adds once per hit; 好調効果を2倍適用 doubles the bonus; 集中効果を1.5倍適用 adds 1.5×集中.
2. The rounding: ceil after adding 集中, ceil after the multipliers, ceil after the turn % (one rounding at the end was off by up to 15% on small hits; 柔らかな光の中で+ at 集中 5 in 支度: ceil(7×0.75)=6 → 172). The earlier live preview (Vi 1905%, 減少20%, 好印象 33, 好印象の260%分 → 1315) also fits only this way: ceil(85.8)=86 → ceil(68.8)=69 → 1315. 集中強化 rounds the boosted 集中 up before 集中効果を1.5倍適用 (stage 19 T11, 集中 67 + 20%: コール&レスポンス+ `ceil(34 + 81×1.5)` = 156 gave the game's 32,915; unrounded 155 gave 32,811). Whether it is ceil(集中×1.2)×1.5 or ceil(集中×1.5)×1.2 the data cannot tell (both 156).
3. メタモルフォーゼ: (支度) the first 10 of 20 turns, 集中/好調/絶好調 gains +1, score ×0.75; then (披露) score ×1.25 and gains −1. The ×1.25 is a factor of its own, not one more 増加 %: with スコア上昇量増加 100% the hit is ×2 × 1.25 = ×2.5, not ×2.25 (stage 19 T13: リアクションの基本 9,270 exact; the additive model gave 8,350, and over the battle it lost 37k of 388k). The ×0.75 of (支度) is modelled the same way (separate from 減少 %), unconfirmed against a 減少 status. (In-game text from [skypenguin](https://skypenguin.net/2026/11/15/post-176914/): 「前半ターンの間、集中・好調・絶好調の増加値を＋1、パラメータ上昇を25％減少」, 「パラメータ上昇量を25％増加、集中と好調、絶好調の増加量を-1」.) It is a mode the status list does not show, so `_schedule` applies it even when a mirror starts later.
4. Turn statuses newly applied (from 0) during a turn do not tick at its end; turns added to a running status do (好調 1 + 8 + 4 at turn 5 showed 12 at turn 6; 絶好調 newly 5, −1 used, showed 4).
5. 元気 is spent before 体力; 元気増加無効 does not block 固定元気 (the P item's ビジュアルターン 固定元気+2 still came under it).
6. 1-turn % buffs from a card (パラメータ上昇量増加30%(1ターン)) still show at the next turn start.
6a. From stage 19 (氷渡香名江, 20 turns, replayed to the exact final, below): an event's 「スコア上昇量増加100%」 with no turns is permanent (the list showed 100% with no turn count from T8 to T20); 「集中2倍」 doubles the 集中 held at that turn's start (67 → 134); 「以降、ターン終了時、スコア+15(3回)」 is three hits of 15 at every later turn end, with 集中, 好調/絶好調, the boost and 披露 (T18 end, with 柔らかな光の中で+'s delayed 2×2: 28,020 exact); 絶好調's +0.1 × 好調 turns again matched at T19–T20.

Taken from gakumas-tools / the wikis, not yet seen in a trace (no trace has used them):

7. 好印象 scores at turn end as a hit of 好印象 × (1+好印象強化), so 集中/好調/指針 and the three roundings apply, then ticks down like a turn status (no tick when newly applied that turn). The rounding fits the earlier live observation that 好印象 per point came out at ~0.83× and ~0.89× of the turn % under 減少20% (ceil(0.8n)/n for n = 6 and 9). Whether 集中/好調 really add to it is the reference's choice and unconfirmed.
8. 不調 ×0.667 on card score (master data `examGimmickParameterDebuffPermil` 667; gakumas-tools had fitted 0.668); 不安 ×0.67 on 元気 gains (rounded up here); スランプ: no score.
9. 指針: score 強気 ×2 / ×2.5, 温存 ×0.5 / ×0.25, 全力 ×3, のんびり ×0; 体力 cost 強気 ×2, 温存 ×0.5 / ×0.25, のんびり ×0, rounded up; 強気2 −1 体力 per card. 全力 is entered at the next turn start (not the moment 全力値 reaches 10), gives one play and brings 保留 cards to hand, and lasts until the next turn start; 全力 no longer zeroes the cost. Leaving 温存2 also gives 固定元気+5.
10. 保留 cards stay held until 全力 (or an effect) brings them to hand. Which card "選択し、保留に移動" holds is a choice point (Choice points), decided by the search.

Still guesses:

11. %-of-resource score (元気の120%分…) goes through the same 集中/好調/指針 modifiers as パラメータ+N (gakumas-tools does the same).
12. 消費体力削減 lasts the whole exam and stacks; やる気 adds to every non-固定 元気 gain; 増加量増加 % and 追加 apply to the gained amount, rounded up.
13. 熱意 lasts until turn end (unless 熱意延長).
14. 眠気 is playable: cost 0, no effect, レッスン中1回, so playing it spends a play and moves it to 除外 (no longer counted by 除外以外にあるトラブルカード). It was modelled as unplayable until the user pointed out the game allows it (2026-12-08). 低下状態無効 blocks one.
15. A turn from ターン追加 keeps the last turn's multiplier and type (confirmed: Added turns above).
16. "以降のNターンの間、ターン開始時…" starts on the next turn; "レッスンCLEARのN%以下" is always true in an exam.
17. 低下状態無効 blocks by effect type whatever the source (Simulator above; hiro-gakumas-hero's `IsBlockAddStatus`). Whether it blocks 眠気 (a card, not a status add) is still a guess.
18. 好印象追加発動+N: 好印象's turn-end score happens N more times while it lasts.
19. `直前に…を使用した状態` is the last card played, whatever the turn; REST does not clear it.
20. Stage-event statuses, from the wikiwiki 強化/低下状態一覧 (gakumas-tools has none of them): 弱気N takes N off every 元気 gain after やる気 is added, and does not tick down; 手札減少N draws N fewer cards at turn start for its turns; スランプ: no score at all; 元気増加無効 does not block 固定元気. 気まぐれ: after each turn-start draw from turn 2, each hand card's cost that turn is one of master data's `produceExamPanicStaminaCandidates`, uniform. Whether that cost is before or after 指針 / 消費体力減少 is a guess (before, here: hiro's `SetTemporaryStaminaConsumptionFix`).
21. 「除外にあるスキルカードを山札の一番下に移動」 moves every removed card (master data: pick range All); their order at the bottom is a guess. 「集中2倍」 doubles the 集中 held now (a direct `MulRes`, not a 増加量 buff, and no メタモルフォーゼ ±1: hiro's fixed add).
22. 「ターン開始後」 triggers run after the turn's draw (`turn_drawn`), 「ターン開始時」 ones before it (hiro's turn-start order). 精神統一's 「以降の3ターンの間、ターン開始後、スキルカードを引く」 and stage 18's T3 event are of the first kind.
23. The last turn's end does not tick statuses (hiro, `exam.py` lines 1254–1258). fidelity.py grows the mirror's turn count from each row's turns left, since a config can hold fewer turns than the battle had.

## Exam emulator

`server/gk/exam/stage.py` plays a stage battle without the game, for the web console: build it from a stage config, play cards, undo, mirror the real game's draws, and ask the search for the best play. The gateway serves it under `/api/exam/` (sessions in memory, the 50 most recently used kept; gone on a gateway restart).

**Stage config**, as the road agent writes it to `data/road/stages/<idol>-<stage>.json` (also what `POST /api/exam/sessions` takes):

```json
{"idol": "氷渡香名江", "stage": 3, "saved": 1765170000, "stamina": 36, "pass_rank": 3, "from_turn": 1,
 "mults": {"vo": 12.92, "da": 6.68, "vi": 28.52},      // one per turn type for the whole battle; 1292% → 12.92
 "turns": ["vi", "?", "vo", …],                         // each turn's type; "?" = not read: the average of the three
 "events": {"3": "集中が2以上の場合、…"},               // absolute turn → event text
 "items": ["P item text", …], "extra_draw": 0,
 "deck": ["card name", …],                             // P図鑑 names, "+" for 強化
 "custom": {"card name": {"effects": [edit, …], …}},  // a customisation record (Card customisations); an older
                                                       // file's ["effect line", …] (these lines instead) still works
 "rules": {"source": "<hash of events, items, custom>",   // compile_stage; the text above stays for people
           "events": {"3": [rule, …]}, "event_text": {"3": "if focus>=2: …"},
           "items": [[rule, …], …], "item_text": ["whenever turn start, if vi turn: gain genki +2 (fixed)", …],
           "custom": {"card name": <card DB entry>}, "partial": ["イベント T3: <text with unknown parts>", …]}}
```

`deck` and `turns` are required; `stamina` defaults to 30, and `max_stamina` (optional) is the 体力 maximum when the battle starts below it (default `stamina`). The game uses one multiplier per turn type for a whole battle, so a stage stores three and each turn only its type (`stage.stage_turns(config)` → `{mults, turns}`, `turn_mults` → each turn's). Older files hold `turns: [{type, mult}]`; they still load: each type's multiplier is the most common value among its turns (a misread turn does not count), `?` turns are skipped, and a type with no turn is solved from the `?` turns' average (else the average of the known ones). `Session` / `build(config, seed)` need a compiled config (a `ConfigError` otherwise; `POST /api/exam/sessions` compiles one first). Each card comes from the rule DB by name (a `custom` one from `rules.custom`), then `new_state(start=False)`, `add_stage(events, items, turn types, extra_draw, now=0)`, `begin`. The emulator always starts at turn 1, even when the config was read mid-battle (`from_turn` > 1). A name not in the rule DB is a 400.

`Session` holds the state, its rng, the config, an undo stack (state copy + rng state + log length per action), a log and `preds`: move number (the undo stack's length when searched) → the solver's prediction there. A `recommend` (おすすめ, the console's 毎手おすすめ toggle, the browser autoplay) stores one against the current move, replacing an older one; `undo` drops the predictions past the move it returns to, `stage` drops all (they used the old multipliers). A play runs `end_turn` by itself once the turn is over, so a session sits at a turn with plays left or is `done`.

| Route | Body | Returns |
|---|---|---|
| `GET /api/exam/cards` | | `[{name, plan, type (active/mental/trouble), rarity, upgraded, cost, cost_kind (stamina/stamina_direct/resource), icon, effects: [source lines], parsed, status (ok/partial/override), rules: [JSON rules], use_if: [JSON conditions], rule_text}]`, one per rule DB name |
| `GET /api/exam/rules` | | `{cards: name → card rule entry, items: name → P item rule entry}`: the rule DB as the console's rule views read it (overrides applied; about 1 MB) |
| `GET /api/exam/stages` | | `[{key, idol, stage, turns, deck_size, saved}]` from `data/road/stages/*.json` (`key` is the file stem) |
| `GET /api/exam/stages/{key}` | | that config, always in the `{mults, turns: [type]}` form (an old file is converted); `custom` as `{card: lines}` (each record's effects applied to the rule DB text) and the records under `custom_effects` |
| `POST /api/exam/sessions` | `{config, seed?}` | view; a config without up-to-date `rules` is compiled first (`ensure_compiled`) |
| `GET /api/exam/sessions/{id}` | | view |
| `POST /api/exam/sessions/{id}/play` | `{action: <inst> \| "skip", choice?: [card name \| null]}` | view; `choice` answers the play's choice points in order (null: none; a recommend row's `choice`), any other is drawn uniformly. 400 `{error}` when the card is not in hand or not playable, or `choice` is not a list of names/null |
| `POST /api/exam/sessions/{id}/undo` | | view; 400 when there is nothing to undo |
| `POST /api/exam/sessions/{id}/stage` | `{mults?: {vo?, da?, vi?}, turns?: [type × turn count]}` | view: the type multipliers and/or turn types change in place (`Session.set_stage`), so every turn of a type rescores; the undo steps are rescored too. 400 on a non-positive multiplier, an unknown type or a wrong-length list |
| `POST /api/exam/sessions/{id}/hand` | `{names: [...]}` | view: the hand becomes exactly these cards, taken from the hand, then the deck, then the discard; the cards dropped go back into the deck, which is reshuffled. Undoable |
| `POST /api/exam/sessions/{id}/recommend` | `{budget: s ≤ 5, objective?: mean \| target \| upside \| safe, target?: score}` | `{ranked: [{action, name, mean, rollouts, p10, p50, p90, sd, se, choice?}], took, precomputed, projection}`: the search on a copy, in a thread, best mean final score first; with an objective other than mean (or a target) a fresh search for it, not the speculation cache, ranked by it: rows add `value` (the objective's) and `p_reach` with a target, and the reply `objective`; 400 for an unknown objective or `target` without a score; `action` is an inst or `"skip"`; `choice` (card names, null for none) is the searched answer to the play's choice points (Search, Choice points), when it meets any. The best row's `{mean, p10, p50, p90, se, name}` is kept as the prediction for the current move (`timeline`). `projection` is `stage.project` of the best row (`search.projection` plus `action`, `name`), also kept for the current move as the view's `projection`. `precomputed` is null for a fresh search, or `{age: s since its last slice, searched: s of search in all, refining}` when served from speculation (below) |
| `POST /api/exam/sessions/{id}/autoplay` | `{budget, objective?, target?}` | view after playing the best action (that much search each, with its row's `choice`) to the end, capped at 120 s in all. Each play is its own undo step |

Unknown session: 404. Operations on one session run one at a time (an `asyncio.Lock`), so a `GET` during an autoplay waits for it.

**Speculation** (`server/gk/exam/speculate.py`): after a recommend, the session searches ahead for the decision that follows the best and the second-best play, when that decision does not depend on luck, so the next recommend answers at once.

- *Which next decisions are known.* `next_decision(state, action)` plays the action on 6 copies, each with its own rng that also shuffles the draw pile first (its order is unknown to the player and to the solver; the emulator's stored order is never peeked at), runs the turn end and next turn start when the play ends the turn (as `Session.play` does), and compares the copies' `decision_key`. All equal: that state is the next decision; any different, or the battle over: None. No per-card rules: whatever an effect does with the rng shows up as different keys. So a play that keeps the turn open and draws nothing passes, and so does a turn end whose draw takes the whole draw pile (deck ≤ draw count, no reshuffle of a larger discard), while a draw from a larger pile, ランダムな強化済みスキルカードを生成 or a random card moved into the hand fail.
- *The key.* `decision_key(state)`: every State slot but `lib` and `skipped` (a shared tally), made hashable; the piles (`deck`, `hand`, `discard`, `removed`, `held`) as sorted instance ids, so pile order does not count, because `race` reshuffles the draw pile in every world anyway (the old `ucb` solver trusts the order; the emulator does not use it). A random effect whose result is only a pile order (眠気 inserted at a random place in the draw pile, with no draw before the decision) therefore passes, and correctly: nothing the search sees differs. Cards (not hashable) count by identity: within a battle they are the library's shared objects. Instance ids are part of the key, so a cached ranking's actions are valid for any state with the same key.
- *The cache.* `Session.specs`: decision_key → `Spec` (pooled `evaluate` stats from its slices, seconds searched, last slice time), the 16 most recent. Every recommend looks its state up first: a spec searched for at least the asked budget is served (`precomputed`); one still queued or running is moved to the front, given that budget, and waited for (never longer than a fresh search would take); otherwise a fresh search runs and is stored as a spec too, so undoing back to a searched decision is served from the cache. The cache is keyed by the real state, so a wrong guess is only a miss, never a wrong answer. A stage edit (`set_stage`) empties it; a play, undo or hand change stops the session's queued specs for any state but the new one (what they searched stays, so a finished one can still serve).
- *The worker.* `SPECULATOR`, one daemon thread for all sessions, runs queued specs one at a time in 0.2 s slices (`evaluate` with the helper pool, pooled by `search.pool`). A player's search enters `SPECULATOR.user_search()`: it waits for the slice in flight (at most one slice) and no slice starts while it runs, so speculation never shares the CPU or the helper pool (`_HELPERS_LOCK`) with it. The queue after a recommend is: the best play's next decision, then (after a cache hit) the served state again, refined to twice the budget (`refining: true`; a later recommend gets the refined ranking), then the second-best play's next decision. A forced next decision (one legal action) gets one `evaluate_spread` pass for its prediction.
- On 氷渡香名江-8 at 0.15 s a decision, 15 of 26 decisions of a battle were served from speculation (in 1–20 ms instead of the search).

The view and the ranking are built by two module functions any battle can use (the live feed does): `stage.battle_view(state, config, stage_turns, stage_items, card entries, unparsed, rules_cache)` is the view minus the session's own fields (`id`, `seed`, `log`, `can_undo`, `timeline`), and `stage.rank_rows(state, stats)` is the `ranked` list from either `search.evaluate_spread` rows or plain `search.evaluate` stats (the spread then comes from the stats' rollout samples, `search.spread`). `stage.prediction(row)` is a row as a timeline `pred`.

**View**:

```
{id, seed, turn, max_turns, done, score, stamina, max_stamina, genki, plays_left, can_undo,
 mults: {vo, da, vi}, turns: [{type, mult}], current_type,   // turns: derived, type "?" when unknown
 statuses: {impression, motivation, focus, good, perfect, fullpower, enthusiasm, stance, stance_level,
            cost_cut, debuff_immune, <turn buffs: half_cost, double_cost, bad, anxiety, no_genki, …: turns left>,
            <% buffs: score_down, score_boost, boost_*, gain_*, impression_extra, …: summed %>},   // nonzero only
 hand: [{inst, name, playable, cost, preview, icon, effects, rules, rule_text, rule}],   // effects: source lines; rules: JSON; rule_text: readable;
                                                 // rule: the card's whole DB entry (card_to_rule: type, cost {stamina, direct, resources}, flags, use_if, rules, source_text)
 deck, discard, removed, held: [names],          // deck order is the draw order reversed (top = last)
 events_ahead: [{turn, text, rules, rule_text}], // config events after the current turn, with their compiled rules
 log: [{turn, text, kind, diff?, name?, icon?}],   // play rows carry the card's name and icon
 pass_rank, unparsed: ["<card or イベント Tn or Pアイテム>: <text>"],
 timeline: [{move, turn, type, score, pred: {mean, p10, p50, p90, se, name} | null}],   // one per move so far + now
 projection: {action, name, rollouts, turns: [{turn, p10, p25, p50, p75, p90}]} | null,   // the current move's best play:
                                                 // score at each turn end from now on (search.projection); null until searched
 items: [{text, rules, rule_text, name, icon, uses_left: [n, …]}]}   // the stage's P items
```

`items` (`stage.stage_items` + `item_uses`): each stage P item's text and compiled rules. `name`/`icon` are the P図鑑 item in `rules/items.json` whose compiled `rules` are identical (the stage stores the effect text, not the item name), null when none matches or the rules have an `unknown` part. `uses_left` has one entry per top-level `trigger` with a `limit`, in rule order: the count left on its installed trigger in `state.triggers` (matched by value, owner `None`), 0 once it is used up or expired.

`preview` (null when not playable) is `apply()` on a copy with a scratch rng: `{score_gain, turn_end_gain, stamina, genki, statuses: {name: change}}`; all but `turn_end_gain` are the immediate changes (a stance change shows its new name). `turn_end_gain` is what the card adds by the end of this turn: the score after playing it and then closing the turn, less the score after スキップ and closing the turn, each on a copy with a fresh `random.Random(0)` (so draws and random picks match). Closing the turn is `sim.close_turn`: delayed turn-end effects, `turn_end` triggers, 好印象 scoring, discard and the turn ticks, but not the next turn's start (delayed start effects, the next stage event, `turn_start` triggers, 全力 entry, the draw), which belong to the next turn and would add the same or unrelated noise to both branches. A card that leaves plays (`plays_left` > 0) still closes the turn right after it: no further plays are counted. So a 好印象 card reads `score_gain` 0 with `turn_end_gain` 好印象 × the turn's multiplier, and a plain hit reads the same in both while 好印象 is held (it scores in both branches); a play that spends something the turn end uses (a 好調 that a turn-end item checks, say) can read lower. `stage.skip_turn_end(state)` is the スキップ baseline; `battle_view` computes it once per view and passes it to every card's `preview(state, inst, base)`. Cost: about 35 µs a card before, 70–90 µs now including the shared baseline (real stage configs, 2026-12-09); a whole battle view stays under 0.5 ms. The emulator and the live feed both build the hand through `battle_view`, so both carry it. `log` kinds: `turn` (turn N starts, with type and multiplier), `event` (that turn's event text; its effect shows in the previous `turn_end` diff), `play`, `rest`, `turn_end` (score from 好印象 and turn-end effects), `hand` (override), `end`. `diff` is the same changes map as a preview. `icon` is a gateway path (`/zukan/icons/card/NNNN.png`), null for generated cards such as 眠気. `unparsed` lists what the engine skips: card lines and event / item text the compiler could not read (`unknown` rules; the stage's from `rules.partial`).

### Road trace replays

`server/gk/exam/traces.py` lists the road agent's battle traces (`data/road/traces/<idol>-<stage>-<start>.jsonl`, アイドルへの道 battles, Battle traces) and replays one in the engine for the console's Replays view; read-only. The replay is `run`, the same one `tools/exam/replay.py` prints: free-running from turn 1 (the engine keeps its own 体力, 元気, score and statuses), taking from each row only the hand (draws are luck), the card that really left the hand (the next row's `misplay` when the tap played another card; nothing for a missed tap, a card still in the next hand of the same turn) and the popup answers (`choices`). A trace that starts mid-battle (a resume filed as its own trace before 2026-12-09) starts the engine at its first row's turn, synced to its HUD and status list. Turn ends after the last row are run only when the trace reached the last turn. HUD score misreads are dropped as in fidelity.py (`clean`). Rows are read in the game's turn numbering (`game_turns`, applied by `read_file`, so fidelity.py, divergence.py, replay.py and the resume replay get it too): `turn` becomes N − dial + 1 (Added turns), the agent's own count kept as `turn_agent`. A row whose dial did not drop is placed by the agent's turn changes only when their count up to the next drop equals the turns the dial moved, or as a new turn when its HUD turn type differs from the row before's (up to the next drop's turn); else it stays in the last drop's turn. Rows at dial 1 count the agent's turn changes from N on (the added turns). `scheduled_turns(rows)` is N; `total_turns` includes the added turns; the replay grows the engine's schedule only for a row past N at dial 1 (`Mirror.observe_turn`: a stale dial above 1 gave turn + dial − 1 past N, a phantom last turn); `resumes` still reads the agent's count for "the turn went back".

**Stage config** (`config_for`), in order: a `config` key the caller names (`chosen`, any of `data/road/stages/*.json`); the trace's `<name>.config.json` snapshot (`snapshot`, the config as that battle read it; written since 2026-12-09); `data/road/stages/<idol>-<stage>.json` (`stage`: overwritten by every later battle of that stage, so the deck may be another memory set's); for an `-x-` trace (stage unknown), the idol's stage file whose turn count, turn types and type multipliers match every row's HUD, the one whose deck holds the most of the trace's hand cards (`guess`; `<idol>-x.json`, the last unknown-stage battle's config, is a candidate too); else `none` (409). Every answer carries `deck_missing`, the hand cards the deck lacks (眠気 aside). On the 2026-12-09 data: 58 traces replay from their stage file, 13 `-x-` traces are guessed, 41 `-x-` traces fit no saved stage (their configs were overwritten) and replay only with a chosen file. The config is compiled with the current parser.

| Route | Body | Returns |
|---|---|---|
| `GET /api/road/traces` | | one summary per trace, newest first, cached on the file's (mtime, size): `{name, idol, stage (int or null for -x-), started (unix s from the name), mtime, rows, first_turn, last_turn, total_turns (turn + turns_left − 1 of the last row), turns (distinct), last_hud (the last HUD score with misreads dropped: the score before the last play), last_mirror (the agent's mirror after the last play), config (has a snapshot), memset (the formed set's key, first row), complete (starts at turn 1 and reaches the last turn), resumes (rows after a resume mark, or for older traces ≥ 120 s after the one before, or the turn going back), misplays, choices, missed (plays whose `prev_landed` is false), partial_hands (rows with `hand_partial`), final (the final mark as `{result, score, rank, rivals, mirror, t}`, or null)}` |
| `GET /api/road/traces/{name}` | | `{name, summary, rows, marks}`: the play rows as stored, and the mark rows (Trace rows) with `at`. `name` with or without `.jsonl`; only a file listed in the traces directory (no path is built from it), else 404 |
| `POST /api/road/traces/{name}/replay` | `{config?: stage file key}` | `{name, summary, config: {source, key, note, candidates: [{key, fit}], deck_missing}, steps, log, final: {engine, done, game}, marks}`. One step per row: `{i, turn, turns_left, type, mult, t, view (the engine before the play, hand synced, in the emulator's view shape without log or timeline), ranking ({ranked: [{action (inst or "skip"), name, mean, p10, p90, rollouts: 0}]}, the row's `ranked` on the view's hand; p10 / p90 null for older rows), played (inst, "skip" or null), card (the card that left the hand, "SKIP", or null), meant (the row's play), ok (the engine found it playable), gain, forced (popup answers), engine {before, after, stamina, genki, stamina_after, genki_after}, hud (the row's HUD, `score` cleaned, `score_raw` as read), hud_next (the next row's HUD), mirror {before, after} (the agent's mirror scores), statuses_read, status_cmp ([{name, engine, game}] at a turn start with a status read, else null), ranked (as stored), landed (the next record's `prev_landed`: true, false or null), hand_count, hand_partial (as stored, null for older rows), notes [{kind: resume / misplay / choice / landed / warn / read, text}]}`. `final` is `{engine, done, game}`, `game` the final mark (as in the summary) or null; `marks` the mark rows with `at`. `log` is emulator log rows with `step`, the first step whose view comes after them, ending with a `result` row when there is a final mark. 404 for an unknown trace or config key, 409 `{error, config}` when no config fits, 400 for a deck card the rule DB lacks. Takes 10–100 ms; the body is 100–300 KB |
| `POST /api/road/traces/{name}/session` | `{step, config?}` | an emulator session (`Session`, seed 0) holding the replayed engine at `step` before its play, registered like `POST /api/exam/sessions`: its view plus `config` (the compiled config, for the Emulator's draft; `custom` as lines and the records under `custom_effects`, as `GET /api/exam/stages/{key}`). 400 for a step out of range |

**Trace rows** (`gk.agent.road.trace`, one JSON object a line). A play row: `{t, turn, turns_left, type, mult, hud: {hp, genki, score, rivals}, statuses (the status list when read this turn, else null), hand (names read), play (card or "SKIP"), ranked, sim_before, sim_after, misplay?, choices?, memset? (first row)}`. Added 2026-12-10, absent in older traces (readers treat absent as unknown):

| Field | Shape | Meaning |
|---|---|---|
| `hand_count` | int | cards the settling reads of this hand saw between them (`road.hand_count`: x positions / 12 pooled over the reads, neighbours one step apart counted once), at least `len(hand)` |
| `hand_partial` | bool | `hand_count > len(hand)`: the hand read missed cards another read of the same hand saw (a crowded hand) |
| `ranked` | `[[name, mean, p10, p90], …]` | the top 5 of the search, best first; `p10` / `p90` are `search.spread`'s quantiles of that action's simulated finals (shifted onto the mean), null without samples. Older rows are `[name, mean]` |
| `prev_landed` | bool or null | whether the previous play row's tap played the card meant, by this read (`road.tap_landed`): false when `which_landed` found another card played (`misplay`) or, in the same turn, the card is still in the hand as often as before (a SKIP that left the turn going); true when the turn moved on with no misplay, or the card left the hand; null with no previous tap |
| `lifts` | `[[x, title, verdict], …]` or absent | each select tap of this play (Battle timing, third pass): the x tapped, the detail box's title as read (null when no box or no read in time) and `lift_verdict` (`ok`, `wrong`, `unknown`). Absent for SKIP and in rows before the third pass |
| `best_final` | int or null | the highest final score of any rollout of this play's search (`doom.search_finals`), what the retire rule compares with the target |
| `target` | int or null | the battle's target when the row was written (as in the stage config) |

Mark rows carry `kind` and no `hud`, so play-row readers skip them (`traces.read_file` splits them out and adds `at`, the number of play rows before):

| `kind` | Fields | Written |
|---|---|---|
| `resume` | `{t, turn, turns_left, replayed (rows replayed into the mirror, 0 for none), config ("snapshot" / "read" / null), note (why nothing was replayed, or how many rows past the resume were left out, or null), prev_landed: null}` | when a battle resumes in this trace, before its next play row |
| `final` | `{t, turn, result ("合格" / "不合格"), score (our final Pt from the result screen, null when not read), rank (null when not read or failed), rivals (the others' final Pt best first, null when not read), mirror (the mirror's final score), prev_landed: null}`; a retired try has `result: "retire"`, score, rank and rivals null, and `why` (the retire step's text) | when the battle ends, after the result read, or before a retire (Early retire) |

`prev_landed` on a mark is null: there is no read after the last play before a cut or before the result. Not in a trace: the hand beyond what the reads saw (`hand_partial` marks it).

### Fixed deals

アイドルへの道 shuffles with a fixed seed. Found in the traces of 2026-12-09/10 (`tools/exam/deals.py` reports it for every deal):

- **Same memory set, same stage: the same deal.** Every multi-try group with one set read the same opening hand and the same draws up to the first reshuffle. 有村麻央 stage 12 (set はじまりはカッコよく#0 + Fluorite#0 + はじまりはカッコよく#1): 4 tries, all opened アイドル魂 / 花萌ゆ季節+ / 盛装の華形+, then ひと呼吸 ハイタッチ 楽観的, 大声援+ アイドル宣言 振る舞いの基本, らしさ ステージングの基本 鳴り止まない拍手+, and so on for all 17 cards, though they played differently from turn 1. Stage 10 (3 tries), 11 (2), 藤田ことね 24 (11 tries over a day, all with one opening) and 26, 篠澤広 5 (4) and 花海佑芽 13 (2) agree the same way. The only position differences are cards a hand read missed (`hand_count` shows them), which shift that turn's later cards by one.
- **The play order does not change the order, only how far along it the battle is.** A draw effect (花萌ゆ季節+, アイドル宣言's draw 2) takes the next cards of the same sequence: 有村麻央 stage 10 drew 楽観的 盛装の華形+ mid-turn in every try.
- **Another stage or another set: another deal.** The same set opened アイドル魂 / 鳴り止まない拍手+ / 大声援+ on stage 10, アイドル魂 / アイドル宣言 / トークタイム on 11 and the cards above on 12. 氷渡香名江 stage 25: set #1 + #0, #3, #5 opened ひと呼吸+ / 立ち位置チェック+ / 楽観的 twice, set #3 + #0, #2, #5 opened 立ち位置チェック / ひと呼吸+ / 一発勝負. The seed is per (idol, stage, deck).
- **At a reshuffle**, the game runs **backward Fisher–Yates with front-draw** on the discard pile (in discard-entry order) from **one continuous deterministic RNG stream** (`u_0, u_1, …`) shared across all reshuffles (`R1`, `R2`, …): `for i = n-1 down to 1: swap(arr[i], arr[floor(u_k * (i+1))])`, drawing `arr[0], arr[1], …, arr[n-1]`. Confirmed live on 氷渡香名江 stage 12 (E0–E3b) and retroactively on 有村麻央 stages 10 and 12 (see Reshuffle discovery & prediction below).

`server/gk/exam/deals.py` turns this into data:

- `pile_draws(rows, deck, extra_draw)`: one trace's draws from the initial pile in order. A turn's draws are its first hand (in screen order, left to right: mid-turn draws come in on the right); a later read in the turn adds the cards that came in after the play. A turn-start read short of 3 + 応援 cards gets a `None` for the missed card. A card the deck does not hold counts when a turn drew it (a trouble card such as 眠気 that the stage put in the pile) and is skipped when a later read added it (made in battle). It stops at a partial read, a trace not starting at turn 1, a jump in turns, a card drawn more often than the deck holds it, or once the pile is used up.
- `merge(orders, deck)`: one order for a deal from all its tries. They are merged on their longest common subsequence, inserting the rest by position, so a card one read missed comes from another, and capped at the deck's count of each card.
- The deal file `data/road/deals/<idol>-<stage>.json`: `{idol, stage, updated, deals: {key: {memset, deck, order, reshuffle_u, tries: [{trace, t, draws, plays: [[turn, card], …], score, rank, result, mirror, reshuffles}]}}}`. `key` is `set:<Main + Subs sorted>` when road-clear formed the set, else `deck:<md5 of the sorted deck>`. `reshuffle_u` holds the inferred continuous-stream backward-FY `[lo, hi]` uniform intervals `[[lo_0, hi_0], …]` intersected across all tries of the deal (`deals.infer_reshuffle_u`). `road.record_deal` adds each battle when it ends: at the final mark and before a retire. `tools/exam/deals.py` rebuilds all of them from the traces.
- `reshuffles(rows, order, once, include_groups=False)`: each reshuffle a trace went through, `{turn, src, got}` (plus `got_groups` per-turn draw batch sizes when `include_groups=True`): `src` the discard pile in the order it filled (each play when played, a `once` card to 除外 instead, then the hand left at turn end in screen order — matching `sim.py`'s exact `s.discard` order), `got` the draws from the new pile up to the next reshuffle. `_once_cards(config)` falls back to `rulelang.load_cards()` when a trace's config snapshot has no compiled `rules` section (fixing historical traces where `once` previously defaulted to empty). `add_trace` stores `reshuffles` per try and recomputes `d["reshuffle_u"] = infer_reshuffle_u(d["tries"])`.
- `backward_fy_shuffle`, `backward_fy_intervals`, `intersect_intervals`, `infer_reshuffle_u`, `sample_reshuffle_u`, `reshuffle_pin_stats`, `apply(state, deal, pos=0)`: decompose each complete (or 1-card-short) reshuffle into `[j/m, (j+1)/m)` intervals along the continuous RNG stream, resolve same-turn tail-pair hand swaps and duplicate-card branches, intersect consistent tries across R1, R2, … (rejecting stream-shifted tries without corrupting consensus), and attach `state.reshuffle_u` + `state.reshuffle_pos`.
- `find(rec, memset, deck, hand)`: the battle's deal by key. Without a set key, it takes a deal whose deck is within 2 cards of the read one and whose order starts with the opening hand.

**The search on a known order & post-reshuffle prediction.** `road.attach_deal` runs at battle start, only from turn 1 and not on a resume. If the deal has an order, it puts a `deals.Known(order, len(deck), reshuffle_u=deal["reshuffle_u"])` on the mirror and calls `deals.apply(m.s, deal)` to attach `State.reshuffle_u` and `State.reshuffle_pos = 0`. After every `Mirror.sync_hand`, `Known.align` finds how far along the order the battle is, puts those cards on top of `s.deck` and sets `State.known` to their count (and clears `s.reshuffle_u` if the opening hand does not match the deal). During playouts in both Python (`sim._reshuffle`) and Rust (`gk_exam::engine::reshuffle_discard`, passed via `StateSnapshot.reshuffle_u` / `reshuffle_pos` in `server/gk/exam/_rust.py` and `crates/gk-py/src/lib.rs`), whenever `deck` empties and `reshuffle_pos < len(reshuffle_u)`, the engine runs backward Fisher–Yates on `discard` (reversing onto `deck` since `deck.pop()` draws from the end), sampling each `u_k` uniformly from `[lo_k, hi_k)` and advancing `reshuffle_pos += n - 1`: steps whose interval pins a single `j` for the new pile size `m` are 100% deterministic, while boundary-straddling intervals sample only the 1–2 overlapping outcomes with exact posterior weights. When `Mirror.end_turn()` triggers a 100%-pinned reshuffle (`reshuffle_pin_stats(u, n, pos) == (n-1, n-1)`), `Known.extend_reshuffle` continues tracking `State.known` across the reshuffle (verifying the first post-reshuffle hand and clearing both `known` and `reshuffle_u` if a random effect or misread causes a mismatch). `speculate.decision_key` includes `s.deck[-s.known:]` and (while `reshuffle_u` is active) `tuple(s.discard)` in order.

**Reshuffle study (2026-12-10).** From the traces only (no client inspection): 51 traces, 8 multi-try deals. `tools/exam/deals.py --dry` prints a held-out check: each try's reshuffles predicted from the other tries of its deal, scored as draws predicted in order (longest common subsequence, so a missed read costs one card).

- **Same pile list, same order: holds.** 49/50 draws (有村麻央 12, tries 2–4: reshuffle 1, pile 12, 11/11 twice; reshuffle 2, pile 9, 8/9 and 8/8; the miss is a card a read skipped). Two distinct piles only, both one deal.
- **A fixed per-deal permutation of pile positions for each pile size: rejected.** 73/139 on other piles of the same size, about what random orders score (the LCS of two random orders of 12 is about 5). 有村麻央 12 try 1 against tries 2–4: same turn (6), same pile size (12), same play and skip counts, 5/12. 氷渡香名江 25 (pile 16) 4/16, 藤田ことね 26 (pile 15) 3/9. The one exception is 有村麻央 10 tries 1 and 2 (9/10): the piles differ only in which once card stayed in hand at turn 1 (大声援+ or 鳴り止まない拍手+), in position 0, and the new order puts the other card in the same place.
- **One fixed order of cards (a per-card key, the same for every reshuffle of a deal): rejected.** Pairs of cards in both tries' new orders agree in order no more than chance (有村麻央 12 try 1 vs 2: 33/45 pairs; 氷渡香名江 25: 35/66; random pairs of reshuffles of one idol: 366/839).
- **The new order is the discard order, or its reverse: rejected** (565/1,092 card pairs in the same order).
- **The pile sorted by card id, then a fixed permutation: rejected.** 有村麻央 12 try 1 and 2 differ by one card (ひと呼吸 for ファンサ). Sorted, the two lists match except in a run shifted by one, so the new orders would match at most positions or be one off in a single direction. They match at position 0 only, and pairs such as 楽観的/振る舞いの基本 shift in both directions.
- **A seeded Fisher–Yates (from the end or the front) on one random stream, so the same uniform draws over piles of different sizes: not supported.** On 有村麻央 11 (piles 10 and 9 sharing their first 7 cards), the draw intervals each try implies overlap in 2–5 of 8 steps under every variant and orientation (discard or reversed, draws from the front or the back), against 2.7–3.5 from random orders (p ≥ 0.16). A sort on random keys drawn per position contradicts the same pair outright. A seed search (.NET System.Random, Unity's xorshift128, MT) was not run, for two reasons. The opening shuffle's input order (the deck's internal order) is not observable. The discard order is our reconstruction, not the game's, and the number of draws the stream used before is unknown. So no seed can be confirmed from these data.
- **What is left.** The order is a function of the pile list and of something the plays change other than the pile size and the play count: the random stream's position (if some plays or effects draw random numbers), the pile's contents (but then 有村麻央 10 is a coincidence), or the game's real discard order differing from the reconstruction (the turn-end order of the hand, the held cards). The current data cannot tell these apart. Only an identical line up to the reshuffle is predictable, and that is a repeat the explore step avoids, so the search does not use `predict_reshuffle`.

**Experiment to settle it** (a low stage, which can always be retired: アイドルへの道 battles, Retries; one fixed memory set, so one deal; about 12 tries, each retired once the post-reshuffle draws of two turns are read). Both `road-play` and `road-clear` support scripted mode via two optional params:

- `script`: semicolon-separated per-turn plays (`parse_script` / `pick_scripted` in `road.py`), with comma-separated plays within a turn (`"SKIP;SKIP;アイドル魂,SKIP"`), repeat shorthand (`"SKIP*6"`, `"6*SKIP"`, or `"SKIP*"` / `"アイドル魂;SKIP*"` / `"..."` to repeat the last turn indefinitely), `"SKIP"` (`sim.REST`), card name or substring/0-based hand index matching a playable non-refused card (falling back to `SKIP` if unplayable/missing, or to `SKIP` for extra plays past the turn's list), and `"*"` / `"SEARCH"` / `"AUTO"` (or turns past the script's end) falling back to search. Scripted turns skip `search.evaluate`, search-ahead, `deals.explore`, and doom-retire. In `road-clear`, setting `script` keeps the same memory set across all retries (no `memform.next_set` or `form_deck` rotation, and skips pre-stage `stage_doomed`) and spends all requested `tries`.
- `retire_at`: positive integer turn number. Once `m.s.turn >= retire_at` and the turn's hand is synced (re-reading once on a partial hand), `play_battle` logs an observation row (`play: null, retired: true`) so `deals.record` captures the post-reshuffle hand, writes a `final` retire mark, calls `retire_battle`, and sets `r.road_retired = True`. In `road-clear`, retiring at `retire_at` continues through all requested `tries` and finishes cleanly when the budget is spent.

Pick a deck whose pile reshuffles by turn 5–6 and has at least two non-once cards with no random effect and no draw (X, Y) and one once card (Z).

1. **E0, the baseline.** `script="SKIP*"` `retire_at=N`, 3 tries. The discard is then exactly the opening order, turn by turn. Same new order 3/3 confirms determinism with no plays. A difference means something else is random.
2. **E1, the same contents in another order.** `script="X;SKIP*"`, 2 tries. X goes to the discard before the rest of the hand: the same cards, X moved within turn 1's block. If the new order equals E0's, the shuffle depends on the contents (multiset or sorted). If E0's position permutation applied to E1's pile matches, the shuffle permutes positions with a stream that skipping and playing X leave unchanged. If neither, playing a card moves the stream.
3. **E2, playing changes nothing in the pile.** `script="X;SKIP*"` against `script="Y;SKIP*"` when both are in the opening hand (as in 有村麻央 10), 2 tries each. With E1, this separates "a play draws a random number" from "this card does".
4. **E3, the pile size.** `script="Z;SKIP*"` (Z `once`, so it leaves the pile), 2 tries. Pile n−1, same stream if plays draw nothing. `tools/exam/reshuffle_study.py` fits all 4 Fisher–Yates variants (`fwd/back × asc/rev`, skipping the trivial `m=1` last step via `fy_intervals` / `overlap_count`) and sort-by-random-keys (`random_keys_consistent`, including partial-draw cutoff checks) against E0. If one variant fits E0 and E3 together, the stream is a list of uniforms, and a seed search on it is worth running.
5. **E4, random effects & cross-reshuffle.** If the deck has a card with a random effect (「山札のランダムな位置に」), play it on turn 1 against X, 2 tries; `tools/exam/reshuffle_study.py` also compares reshuffles across turns (`same_turn`) and multiple reshuffles (`R2+`, `R1 vs R2`).

**Reshuffle discovery & live confirmation (2026-12-10).** Controlled E0–E3b trials on 氷渡香名江 stage 12 (`deck:53352c4f3d`, traces `氷渡香名江-12-179689*.jsonl`) plus re-analysis of historical traces with fixed `once` detection settled the reshuffle algorithm completely:

- **Algorithm (backward Fisher–Yates + front-draw on discard-entry order):** `arr = list(discard)` (played non-`once` cards enter immediately when played, remaining hand cards enter left-to-right at turn end — exact match to `sim.py`'s `s.discard`); `for k in 0..n-2: i = n - 1 - k; j = floor(u[pos + k] * (i + 1)); swap(arr[i], arr[j])`; cards are drawn from the front (`arr[0], arr[1], …, arr[n-1]`).
- **Controlled E0–E3b (氷渡香名江 stage 12):** E0 (`n=12`, 3 tries) produced exact index permutation `p12 = [9, 6, 2, 5, 7, 1, 10, 11, 8, 3, 0, 4]` (3/3; two remaining R1 cards drawn together on T9 can appear in either left-to-right screen order). E1a (`T3: 表情の基本`) and E1b (`T4: スポットライト+`, delayed draws yielding 5- and 4-card hands) both matched `p12` 12/12. E3a (`T2: ひと呼吸+` `once`, `n=11`) and E3b (`T2: コール&レスポンス+` `once`, `n=11`) both matched `p11 = [5, 8, 6, 3, 1, 9, 10, 7, 2, 0, 4]` 11/11 verbatim. Decomposing `p12` vs `p11` gives **10/10** overlapping `[j/m, (j+1)/m)` intervals (`p ≈ 10^-7`).
- **Single continuous RNG stream across reshuffles (R1 → R2 → …):** Confirmed on three stages:
  - 氷渡香名江 stage 12: E0 (`R1 n=12`, R2 on T9) and E1b (`R1 n=12`, R2 on T8) both drew discard index 11 (`スリリング+`) as `R2[0]`, whereas E3a/E3b (`R1 n=11`, consuming 1 fewer uniform in R1) drew indices 7 and 2 (`存在感+`, `立ち位置チェック`) on `R2` (`n=12`).
  - 有村麻央 stage 12 (`try[0]` `R1 n=13, R2 n=11` vs `try[1]` `R1 n=12, R2 n=10`): **20/20** overlapping intervals across `u[0..19]`, including `u[11]` crossing the R1→R2 boundary (`try[0]` R1's last step `[1/2, 1)` matching `try[1]` R2's first step `[4/5, 9/10)`) and 8/8 on R2 (vs 2/9 under per-reshuffle reset).
  - 有村麻央 stage 10 (`try[0]` `R1 n=12, R2 n=9` vs `try[2]` `R1 n=13, R2 n=8`): **19/19** overlapping intervals across `u[0..18]`, with 7/7 identical swap indices `(8,6),(7,3),(6,4),(5,1),(4,2),(3,2),(2,0)` on `u[12..18]` (yielding 8/8 exact held-out R2 prediction from `try[0]` → `try[2]`!).
  - Caveat: cards with random effects (`花萌ゆ季節+` / `gen_upgraded_to_hand`, `大胆不敵+` / random `眠気` insertion) draw from the same stream and shift subsequent reshuffles (observed on 有村麻央-12 `try[2]` T8 `花萌ゆ季節+` before R2, while `try[0]` and `try[1]` without it matched 20/20). `infer_reshuffle_u` detects and excludes shifted R2+ blocks automatically.
  - Earlier historical rejections (2026-12-10 initial study) were caused by two bugs now fixed: `_cards(config)` throwing `ConfigError` on uncompiled snapshots (silently zeroing `once`), and `fy_intervals` previously testing draw-from-end rather than draw-from-front.

**Analysis tool** (`tools/exam/reshuffle_study.py`): takes explicit `.jsonl` trace files/directories or `--idol` / `--stage` (under `--data` / `$GK_DATA`, with optional `--deal SUBSTR`, `--reshuffle K`, `--json`). Splits appended multi-battle trace files (`read_trace_segments`), compares exact and same-turn unordered (`turn_set_match`) draws, tests all 6 Fisher–Yates variants (`back_front`/`back_end`/`fwd` × `asc`/`rev`), aligns E0–E3 verdicts by continuous-stream offset, prints inferred `reshuffle_u` intervals, and reports leave-one-out held-out backward-FY prediction accuracy.

**Exploring plays across retries** (`deals.explore`). On a deal that already has tries, after the search picks, the loop takes the plays the search cannot tell from its pick (`deals.equivalent`). That is the race's own test: the mean difference to the pick within `search.RACE_Z` (2.5) standard errors, paired over the common worlds when both played all of them, else Welch. Under the objective `target`, the difference is in reaching the target. From those plays it takes the first, by the search's value, that no earlier try of this deal played after the same plays so far (`played_so_far`, read back from this battle's trace with the same `play_sequence`). When all were tried, it takes the one whose tries went best. The step logs 「T<n> explore: X instead of Y: …」. A first try, or a line no try has followed, plays the search's pick. With the order known, the worlds hardly vary, so fewer plays stay equivalent and exploration happens only where the search really cannot choose.

**Which to use when.** Known-order search is always on once a deal has a try, and it is the big lever: the search plans against the real draws instead of an average over shuffles. Exploring alternative plays is for a deal that was close (its best try reached the set's predicted mean): the same cards with another line can tip it over, at no cost to the predicted value. Rotating the set (Memory sets in road-clear, Retries) is for a deal that is bad whatever is played, or after two misses on one deal: a new deck means a new deal, but only among sets the ranker cannot tell apart, so no expected value is given up.

## gakumas-bench

[gakumas-bench](https://github.com/matto49/gakumas-bench) (gakumas.wiki, by hiro-gakumas-hero's author) is a public set of exam problems with a best-known score per seed. It is the yardstick hiro-gakumas-hero quotes (56.9% on アイドルへの道, 37.1% on H.I.F). We use it for evaluation only. The road agent never reads it.

**What the bench is.** The repo (AGPL-3.0-or-later; read on 2026-12-08 at `7e649cac`, nothing from it run) holds the site, the referee and the client, not the problems. The problems, seeds and runs live on its server:

| Endpoint (public, no token) | Holds |
|---|---|
| `GET https://gakumas.wiki/api/sets` | the sets: `idolroad` (アイドルへの道, 163 problems), `hif` (H.I.F, 505), `nia` (N.I.A, 39), `hajime` (初, 48), plus community sets |
| `GET /api/sets/<set>/problems` | each problem's `archive.loadout` (`gkms.exam_loadout.v1` / `gkms.hif_loadout.v1`): master ids of the deck (`p_card-…+<upgrades>/<customisation>`), P items, drinks, support cards, stamina, the Vo/Da/Vi multipliers in ‰, and for the road the gimmick, rival and battle config ids; `meta.turns`, `meta.stage`, `scene.plan` |
| `GET /api/runs?set=<set>`, `GET /api/runs/<run>` | every run with its episodes: problem `id`, `seed_index` (0–31), `score`, and the `route` (hand positions). The best-known run (`algo: external:best-known`, `privileged`) also gives each slot's turn types (`types`: 1 Vo, 2 Da, 3 Vi) |

Each problem is scored on 32 fixed seeds whose deck orders are private. The metric (the site's 相对上限, `server/leaderboard.go` `ratioStats`) is the geometric mean over (problem, slot) of score ÷ best-known. The best-known score is the highest of many GNRPA searches that see the deck order. hiro's published numbers are its `baseline-livechain-b1` run (1 s a step) on slot 0 only: recomputed from the public episodes, アイドルへの道 0.5686 over 161 games, H.I.F 0.3713 over 239, N.I.A 0.373, 初 0.734.

**Conversion** (`server/gk/exam/gbench.py` `convert(problem, slot, data)`). Cards and P items go master id → master name (the master extract, docs/setup.md, Exam master data) → our rule DB name, so the engine plays our compiled rules, never the bench's or the master's. A master name matches a DB name equal after NFKC (OCR wrote ！ as !, へ as ヘ, a space before +), or else the closest DB name with the same + mark, at ratio ≥ 0.8. The match must be mutual, and the DB name must have no exact master twin of its own (`Pairing`): 41 of the 903 master card names need the fuzzy match (願いの力+ → 願いのカ+, 一発勝負 → 発勝負). The card type must agree. The stage events (the gimmick id names the road schedule and stage) and the tower's own P items (`pitem_tower_001-…`) exist only as master text for stages we never played. They are compiled with our parser, as `with_reference` does for offline studies (Master data above). This is the offline-study use of master data, never a source for the road agent. The slot's turn types come from the best-known run. The multipliers are the ‰ ÷ 1000, `stamina` is the starting 体力 and `max_stamina` the maximum (`stage.build` now passes it to `new_state`), and `rivals` / `target` come from master data. Our deck shuffle is our own (seed = slot), so a game shares the slot's turn types but not its draws.

A problem is `ok` when nothing is lost, `approx` when something the game applies is left out or not simulated (each one is listed in `reasons`), and `no` when a deck card is not in our rule DB or a non-lesson problem has no multipliers (`fatal`). Lesson problems (`scene.kind == "lesson"` / `loadout.round == "lesson"`) default to flat `1.0` multipliers with `is_lesson=True` while still reporting missing turn types and un-simulated lesson score caps as `approx`. What is left out: support cards, memory abilities, customised P item effects, lesson-start effects, research cards, produce-exam gimmicks, a lesson score cap, and produce-phase P items. On 2026-12-10 (0 partial cards, 0 partial drinks, 0 `no` across all 4 sets):

| Set | ok | approx | no | Remaining `approx` reasons |
|---|---|---|---|---|
| アイドルへの道 | 163 | 0 | 0 | none (100% clean) |
| H.I.F | 0 | 505 | 0 | support cards (505), produce-phase / stat-gated P items (19 distinct), customised P item / lesson-start / research effects |
| N.I.A | 0 | 39 | 0 | support cards (39), produce-phase / stat-gated P items (27 distinct), customised P item / lesson-start / research effects |
| 初 | 0 | 48 | 0 | support cards (48), 33 lesson problems missing turn types & score cap, produce-phase P items (10 distinct), exam gimmicks |

On the road, 142 of 163 problems have a customised card, 129 a stage P item and 102 a stage event our parser reads only in part. Those are the tower's late-stage wordings: 「低下状態がN個以上の場合」, 「スキルカード（SSR）をN回使用するごとに」 / 「除外にあるスキルカード（SR）」 rarity filters, 「手札を1枚まで選択し、山札の一番下に複製」, 「レッスン中に消費した体力のN%分」, 「直接効果で体力が減少した時」, 「…になった回数がN回以下の場合」, 「累計全力値がN以下の場合」, 「すべての低下状態回復」, and 「緊張」 / 「体力回復無効」 in the stage-26 / 23 debuff items. So H.I.F, N.I.A and 初 are not comparable today. アイドルへの道 is, with the caveats per problem.

**Results on アイドルへの道 (2026-12-08).** We played the 142 convertible problems at 1 s a decision, `race` (the default) on slots 0–3 and `ucb` on slot 0, 3 games at a time on this box. The game was running, and another bench held the load near 30 on 12 cores, so a "1 s" decision got well under a core. The first 106 `race` slot-0 games ran at normal CPU weight, the rest at `CPUWeight=idle`. All figures are score ÷ best-known as a geometric mean. hiro's run used 1 s on its own machine.

| Games | `race` | `ucb` | hiro (the same games) |
|---|---|---|---|
| hiro's games (slot 0, 140) | 0.284 | 0.230 | 0.555 |
| clean conversion (`gaps: none`, 11 problems, slot 0) | 0.557 | 0.315 | 0.606 |
| customised cards only (27) | 0.262 | 0.164 | 0.659 |
| rules our parser misses only (10) | 0.197 | 0.142 | 0.359 |
| both (94) | 0.279 | 0.258 | 0.548 |
| センス / ロジック / アノマリー (slot 0) | 0.271 / 0.187 / 0.569 | 0.198 / 0.151 / 0.537 | 0.497 / 0.603 / 0.571 |
| stage ≤15 / 16–25 / 26–27 (slot 0) | 0.426 / 0.254 / 0.258 | 0.330 / 0.204 / 0.224 | 0.734 / 0.507 / 0.541 |
| all 568 `race` games (slots 0–3) | 0.287 | | |

Hiro's 0.555 on these 140 games differs from its published 0.569 only by the 21 problems we cannot convert. `race` beats `ucb` by about 23% overall, the same direction as our own bench. A 4 s budget on the 11 clean problems (slots 0–1, 22 games) gave 0.489, no better than 1 s. The same game (same deck shuffle and turn types) varied 2–4× between runs (有村麻央 tower-20 slot 0: 1,088,476 at 1 s, 292,309 at 4 s), so per-problem figures are noisy, and the budget is not what limits us.

Where we fall short, in order of how much it costs:

1. **Conversion: customised cards** (121 of 142 problems). The DB has no customisation text, so 届いて!+, ゆめみごこち+, イメトレ+, きらきら紙吹雪+ and the like play plain. Every 藤田ことね, 姫崎莉波, 倉本千奈 and 花海佑芽 (ロジック/やる気) deck relies on a customised 元気→score finisher. That is most of ロジック's 0.19 against hiro's 0.60 (藤田ことね tower-11: 0.10 against 0.91). It is a gap in what we feed the engine, not in the engine or the solver. The road agent reads customs off the screen (`custom`).
2. **Engine: stage text our parser misses** (129 stage items and 102 events, listed above), mostly stages 16–27. Some gaps take away the counter to a debuff. 有村麻央 tower-16: 「直接効果で体力が減少した時、消費体力減少2ターン」 is unknown, so the T1 気まぐれ runs every turn (0.04 against 0.56). Others drop a debuff and flatter us (the stage-23 and stage-26 items).
3. **Engine rule: what counts as a 直接効果.** Our `gain` triggers fire on any gain, from a P item, a stage event or another trigger too. hiro's engine runs result triggers only when `IsEnchantTriggerActive`: not for P item effects, not for stage gimmicks, and not for non-timer enchants (`exam.py` `EffectContext`, `difftrig.py`). 月村手毬 tower-19: its T1 「直接効果で集中が増加後、スランプ2ターン」 also fires on the T3 event's turn-end 集中+2 and on an item's 集中+1, so we sit in スランプ (0.03 against 0.79). 76 of the 142 problems have a 「直接効果で…増加」 trigger in a card, an item or an event, and the gap cuts both ways.
4. **Solver** (the clean problems, which are all 有村麻央, センス/好調). Over slots 0–3, stages 8–20 give 0.72 / 0.81 / 0.20 / 0.59 / 0.52 / 0.72 / 0.61 / 0.50 / 0.21 / 0.41 / 0.15. hiro's slot 0 gives 0.88 / 0.90 / 0.56 / 0.65 / 0.62 / 0.77 / 0.72 / 0.55 / 0.47 / 0.59 / 0.26. That is close at 11–15 and behind at 8, 10 and 18–20. Slots 1–3 ran at idle CPU weight and score lower than slot 0 (0.43 against 0.56 on these problems), so the budget under load matters somewhat. The predicted final at turn 1 is about half the played one, so the rollouts undervalue a 好調/絶好調 engine. The weights were fitted on 氷渡香名江's 集中 deck, and ロジック and アノマリー use the untuned default. アノマリー still matches hiro (0.57 against 0.57), so the default weights are not the whole story.
5. **Hidden information.** The best-known run sees the deck order. Even with everything right, a non-omniscient solver stays below 1: hiro, at 0.55–0.61, is the practical reference.

Per-problem notes are in `server/gk/exam/gbench_notes.json` and appear in the console as `ProblemRow.note`. We did not run H.I.F, N.I.A or 初: every problem there leaves out drinks, support cards and (in H.I.F) lesson-start effects, so a ratio would measure the conversion, not the solver.

**Rust search & ロジック/センス rollout upgrade on アイドルへの道 (2026-12-10).** After master-rule conversion reached 159/163 `ok` problems and `crates/gk-exam` ported CRN `race` to Rust (`tools/exam/rust_bench.py --parity --idolroad --budget 0.25 --modes rust-race --jobs 8 --workers 1`, slot 0, 159 `ok` problems, 157 shared with `hiro-gakumas-hero`), the untuned `default_plan()` weights left ロジック at `0.3473`–`0.3632` against hiro's `0.5974` (pure greedy `0.1005`): it valued `genki` at `0.35` and `motivation` at `0.6 × min(left, 6)`, causing rollouts to burn `once` finishers (`届いて!+`, `アイコンタクトの基本`) on turns 4–6 or low-multiplier turns, ignore permanent triggers (`至高のエンタメ+`, `ワクワクが止まらない+`, `天真爛漫`, `輝くキミへ+`), ignore `plays_left`/`extra_turn`/`repeat`/`delayed` effects and conditional stage events, suicide stamina under `気まぐれ`, cap `好調` at remaining turns even under `絶好調`, and ignore `no_genki`/`no_mental`/`眠気`. Adding the principled schedule-, finisher-, trigger-, and delayed-event-aware `value_timed` terms to `PlanWeights::logic()` and `PlanWeights::sense()` (in exact Rust/Python parity, `max_abs_diff = 1.137e-13`) pushed `rust-race @ 0.25s` cleanly past `hiro-gakumas-hero`:

| Run (`idolroad` 159 `ok`, slot 0, `0.25s`, 1 worker) | Overall vs-oracle | Shared vs `hiro` (157) | アノマリー (57) | センス (48) | ロジック (54) |
|---|---|---|---|---|---|
| `hiro-gakumas-hero` (`baseline-livechain-b1`, 1 s) | — | 0.5711 | 0.6036 | 0.5076 | 0.5974 |
| `rust-race` before (`a0291d3`, reported / reproduced) | 0.4977 / 0.4823 | 0.4909 / 0.4768 | 0.7669 / 0.7240 | 0.4246 / 0.4307 | 0.3632 / 0.3473 |
| `rust-race` after (schedule/finisher/trigger/event `value_timed`) | **0.6178** | **0.6103** | **0.7591** | **0.5332** | **0.5666** |

Pure greedy playout (0 s) rose from `0.1005 → 0.3025` on ロジック and `0.1202 → 0.2534` on センス; on live saved 好印象 road stages (16 seeds, `race#128`), 葛城リーリヤ-24 rose from `94k → 289k` and 藤田ことね-24 from `202k → 411k` (氷渡香名江-24 集中 greedy `195k → 198k`). On unseen `nia` (`approx`, 39 problems), greedy rose from `0.0886 → 0.1545` (ロジック) and `0.0723 → 0.1087` (センス). Throughput on 1 core (`z=1e9`): `7,174` Rust heuristic rollouts/s (`126.6×` Python) and `298.0` coupled decks/s/core (`16` deals).

**Rust-accelerated multi-plan distillation (`tools/exam/train_distill.py`, `~/.cache/gk-research/q_v2.npz`, 2026-12-10).** To test whether a distilled rollout policy trained from the upgraded Rust `0.6178` search across all three plans and the full 1,045-card master vocabulary beats tuned heuristic `rust-race`, `tools/exam/train_distill.py` drives Rust `PyExam.evaluate` (`max_rollouts=256`, `elim0=12`, `z=2.5`, `workers=1` across 6 threads) to collect unbiased CRN-adjusted action Q-values (`Q_adj[a] = mean(samples[best]) + mean(samples[a][:m] - samples[best][:m])` on shared worlds) and trains a compact MLP matching `crates/gk-exam/src/distill.rs` verbatim (`82` dense features + `3`-zone pre-projected card embeddings, `vocab=1,049`, `emb_dim=32` [zero inference cost vs `d=16` since `distill.rs` folds `emb` into `proj[3*nv, h1]`], `hidden=(128, 64)`, `qmode=True`, uncompressed `319 KB` `.npz`, Rust vs Python parity `max_abs_diff = 5.911e-7` over 96 mid-battle states):

- **Training split & config (strict eval separation):** Balanced across all 6 sub-plans (`アノマリー/{stance,full_power}`, `センス/{lesson_buff,parameter_buff}`, `ロジック/{aggressive,review}`) from `idolroad` non-zero slots `1..31` (never slot 0, `seed >= 10000`), `hif` (`approx`, providing 好印象 `review` and diverse decks), and saved road stages excluding the three held-out stage-24 eval decks (`藤田ことね-24`, `葛城リーリヤ-24`, `氷渡香名江-24`), with 35% master-vocab deck perturbation (`5..28` cards), `sample=0.80`, `explore_eps=0.05`. Two expert-iteration rounds pooled (`d_v2_r1.npz` + `d_v2_r2.npz`): Round 1 (`600` heuristic-race games, `260.5 s`, `15,259` decisions / `62,132` actions → `q_v2_r1.npz`, val top-1 `60.5%`, regret `3.43%`) + Round 2 (`900` games using `q_v2_r1` rollouts with `20%` heuristic mix, `1,385.4 s`, `23,128` decisions / `94,590` actions) = **`38,387` decisions / `156,722` actions** (`アノマリー 55,453`, `センス 52,688`, `ロジック 48,581`). Trained with gap-weighted ListNet KL (`tau=0.025`) + aligned group-centered relative-advantage MSE (`mse_weight=0.15`), AdamW (`lr=2.5e-3 → 1e-4`, `wd=1e-3`, `dropout=0.15`, `batch_groups=128`, early stopping at epoch 5 in `831.5 s` on CPU; final 5% grouped val: top-1 **`64.0%`**, regret **`3.03%`** — アノマリー `59.0% / 4.19%`, センス `67.7% / 2.32%`, ロジック `65.8% / 2.46%`).
- **`gakumas-bench` `idolroad` (`slot 0`, `workers=1`, `jobs=4` under live-game CPU load; `tools/exam/rust_bench.py`, note `ok` rose `159 → 161` with 2 センス problems):**

| Run (`idolroad`, slot 0, 1 worker) | Overall vs-oracle | Shared vs `hiro` | アノマリー (57) | センス (50*) | ロジック (54) | Rollouts/s/thr (mean think) |
|---|---|---|---|---|---|---|
| `hiro-gakumas-hero` (`1.0s`, 159 shared) | — | 0.5664 | 0.6036 | 0.4966 | 0.5974 | — |
| `rust-greedy` (0 s tuned heuristic) | 0.1760 | 0.1721 | 0.0770 | 0.2444 | 0.3108 | — (`1.2s` / 161 games) |
| `rust-distill-greedy` (`q_v2.npz`, 0 s) | **0.4185** | **0.4161** | **0.4559** | **0.3618** | **0.4374** | — (`1.1s` / 161 games) |
| `rust-distill` (old `q12.npz`, `0.25s`, 159 `ok`) | 0.4279 | 0.4217 | 0.5827 | 0.4501 | 0.2953 | 1,230 (`0.168s`) |
| `rust-race` (heuristic `0.25s`, back-to-back) | 0.6152 | 0.6077 | 0.7651 | 0.5106 | **0.5807** | 3,156 (`0.115s`) |
| `rust-distill` (`q_v2_r1.npz`, `0.25s`, 159 `ok`) | 0.6411 | 0.6310 | 0.8799 | 0.5484 | 0.5274 | 1,782 (`0.150s`) |
| `rust-distill` (`q_v2.npz`, `0.25s`) | **0.6490** | **0.6425** | **0.9061** | **0.5496** | 0.5321 | 1,336 (`0.152s`) |
| `rust-hybrid:アノマリー+センス` (`q_v2` + heur ロジック, `0.25s`) | **0.6810** | **0.6729** | **0.9561** | **0.5731** | 0.5584 | 1,623 (`0.145s`) |
| `rust-race` (heuristic, fixed `max_rollouts=256`) | 0.6114 | 0.6030 | 0.7452 | 0.5193 | 0.5771 | 2,179 (`0.067s`) |
| `rust-distill` (`q_v2.npz`, fixed `max_rollouts=256`) | **0.7058** | **0.6969** | **0.9899** | **0.5894** | **0.5835** | 620 (`0.233s`) |

- **Generalization on 100% unseen `nia` (`39` `approx` problems, `slot 0`, `0.25s`, zero `nia` stages in training):** 0 s greedy jumps `0.0861 → 0.1617` (`+88%`, winning all 3 plans: アノマリー `0.0458 → 0.1498`, センス `0.1093 → 0.1308`, ロジック `0.1556 → 0.1802`); `0.25s` race improves `0.2160 → 0.2299` (`+6.4%`; アノマリー `0.2044 → 0.2461` beating `hiro`'s `0.2242`, センス `0.2545 → 0.2737`, ロジック `0.2221 → 0.2085`).
- **Held-out live stage-24 spot-checks (`16` seeds `100..115`, `budget=0.25s`, excluded from training):** `葛城リーリヤ-24` (好印象) greedy `116,726 → 175,533` (`×1.504`), race `399,550 → 496,147` (`×1.242`); `藤田ことね-24` (好印象) greedy `77,876 → 80,704` (`×1.036`), race `165,145 → 161,850` (`×0.980`); `氷渡香名江-24` (集中 + copy item) greedy `214,418 → 165,754` (`×0.773`), race `354,518 → 286,573` (`×0.808`).
- **Takeaway & default wiring:** `q_v2.npz` cleanly outperforms heuristic `rust-race` overall (`0.6490` vs `0.6152` at `0.25s`, **`0.7058`** vs `0.6114` at equal `256` rollouts) and **2.38×** in pure 0 s greedy (`0.4185` vs `0.1760`, plus faster coupled `rollout_deck` at `63.9` vs `56.2` decks/s/core under load). At equal `256` rollouts (`0.233s` mean think), `q_v2.npz` wins **all 3 plans** (including ロジック `0.5835` vs `0.5771` and アノマリー `0.9899`).
- **SIMD + incremental Layer-1 inference optimization (`crates/gk-exam/src/{distill,state,search}.rs`, 2026-12-11):**
  - Interleaved `proj` as `[nv, 3, h1]` (all 3 zones for each deck card adjacent in L1/L2, `f64`-accumulated at load; parity vs Python `learned.Model.raw` improved to `max_abs_diff = 7.562e-7` over 96 mid-battle states, `prepare_base`/`value_from_base` vs `value_single` `max_abs_diff = 2.861e-6` over 162 transitions).
  - Factored parent-sibling Layer-1 updates (`prepare_base` + `value_from_base`) with a **2-slot `turn_over` schedule cache** (`slot 0 = false`, `slot 1 = true`), amortizing `b1_eff + parent zones` once per turn, applying only 1–2 card zone deltas per sibling, and computing the 12-feature turn-schedule shift at most once per turn when `ExtraPlay` and terminal plays mix.
  - Added runtime-dispatched zero-call AVX2+FMA kernels for `(h1=128, h2=64)` (with portable fallback for other dims/CPUs): 2-half register-resident Layer-1 accumulation (`ymm0..ymm7`, zero spills) + fused Layer-2/Layer-3 (`acc0..acc7` kept in 8 YMM registers, `_mm256_movemask_ps` + `tzcnt` skipping the ~65% zeroed ReLU1 units in `q_v2.npz`).
  - Added `State::clone_from_state` and worker-cached `cand`/`best` state buffers on `DistillScratch` so `playout_with_policy` runs with zero per-action `State` heap allocations across rollouts.
  - **Throughput & `idolroad` (`slot 0`, 163 `ok`, `budget=0.25s`, `workers=1`, `jobs=4` under host load):**
    - Pinned 1-core `z=1e9` (`tools/exam/rust_bench.py --parity`): `rust-distill` `2,437–3,672` rollouts/s (81–121% of `rust-race`'s `2,017–4,528` rollouts/s), coupled `rollout_deck` `113.2–139.1` decks/s/core (up from `54.4`, `2.1–2.6×` faster, matching/beating heuristic `96.1–198.1`).

| Run (`idolroad` 163 `ok`, slot 0, `0.25s`, `workers=1`, `jobs=4`) | Overall vs-oracle | Shared vs `hiro` (161) | アノマリー (57) | センス (50) | ロジック (56) | Rollouts/s/thr (mean think) |
|---|---|---|---|---|---|---|
| `hiro-gakumas-hero` (`1.0s`, 161 shared) | — | 0.5686 | 0.6036 | 0.4966 | 0.6029 | — |
| `rust-race` (before / after) | 0.5960 / 0.6064–0.6152 | 0.5883 / 0.5991–0.6076 | 0.7270 / 0.7392–0.7590 | 0.5143 / 0.5081–0.5107 | 0.5554 / 0.5780–0.5893 | 2,306 / 2,336–2,550 (`0.123–0.125s`) |
| `rust-distill` (`q_v2.npz`, before) | 0.6320 | 0.6255 | 0.8886 | 0.5598 | 0.4979 | 1,066 (`0.161s`) |
| `rust-distill` (`q_v2.npz`, **after**, AVX2 + inc L1) | **0.6688–0.6833** | **0.6635–0.6761** | **0.9152–0.9775** | **0.5544–0.5553** | **0.5720–0.5738** | **1,573–1,827** (`0.135–0.141s`, **+48–71%**) |
| `rust-hybrid:アノマリー+センス` (before) | 0.6448 | 0.6380 | 0.8469 | 0.5420 | 0.5706 | 1,219 (`0.154s`) |
| `rust-hybrid:アノマリー+センス` (**after**, AVX2 + inc L1) | **0.6979** | **0.6900** | **0.9974** | **0.5645** | **0.5865** | **2,056** (`0.130s`, **+69%**) |

  - **Default wiring (`server/gk/exam/_rust.py`):** Because pure `rust-distill` jumped `+0.075` on ロジック (`0.4979 → 0.5738`) and reached `0.6833` overall (beating the previous `0.6810` hybrid record) while still trailing `rust-race` by `~0.004–0.017` on ロジック at strict 1-worker `0.25s` where `rust-hybrid:アノマリー+センス` reaches **`0.6979`** (`アノマリー 0.9974`), `_rust.py` (`default_policy_path`, `policy_for_plan`, `resolve_policy_model`) keeps `$GK_DATA/models/q_v2.npz` (fallback `~/.cache/gk-research/q_v2.npz`, or `None` when absent) wired in hybrid mode (`アノマリー,センス`) at `budget < 0.5s`, all 3 plans at `budget >= 0.5s` or fixed `max_rollouts` (respecting explicit `policy_path` / `GK_DISTILL_POLICY` / `GK_DISTILL_PLANS`), and all 3 plans in `produce_pick.py` + `memsets.py`.

**Tool** (`tools/exam/gbench.py`, docs/setup.md §7). `fetch` caches each set as `$GK_DATA/gbench/<set>.json`: `{set, title, server, fetched, problems: [{id, name, family, core, scene, meta, loadout}], best_known: {run, rules, step_seconds, finished, episodes: {id: {slot: [score, types]}}}, hiro: {…the same…}}`. The routes are dropped. `convert` prints the counts and the reasons (`--list`: every `no`). `run` plays each convertible problem per slot and solver with `bench.play` (the solver sees a reshuffled copy of the pile, `--budget` s a decision, one process per game, `--jobs` games at once). It appends each game to `$GK_DATA/gbench/runs/<set>-<solver>-<budget>.jsonl` as `{set, id, slot, solver, budget, score, decisions, think, think_max, wall, status, at}` (or `error`), and a rerun skips the games already there. `report` prints, per solver, the ratio over all games and on the games hiro also played, next to hiro's, broken down by plan, conversion status, stage band, mechanic and `gaps` (custom / rules / both / none), with the worst problems. It also writes `$GK_DATA/gbench/results.json` for the console. Hand-written per-problem miss notes are `server/gk/exam/gbench_notes.json` (`"<set>/<id>": text`, in git).

**Console routes** (gateway; evaluation only). A set that is not cached is fetched once, on the first request that needs it: 4 requests to gakumas.wiki, at most one fetch at a time, User-Agent `gk-exam-bench/1`, nothing about this box. `tools/exam/gbench.py fetch` refreshes it.

| Route | Returns |
|---|---|
| `GET /api/exam/gbench` | `[SetRow]` for `idolroad`, `hif`, `nia`, `hajime`. Never fetches |
| `GET /api/exam/gbench/{set}` | `SetRow` plus `problems: [ProblemRow]`. Unknown set: 404. Fetch failure: 502 `{error}` |
| `GET /api/exam/gbench/{set}/{id}?slot=0` | the converted stage config for that slot's turn types, in the same shape as `GET /api/exam/stages/{key}` (`{mults, turns: [type]}`), plus a `gbench` object. `POST /api/exam/sessions {config}` starts an emulator session from it. Unknown id: 404. Bad slot: 400. Not convertible: 409 `{error: "not convertible", reasons: [str]}` |

```
SetRow = {set: "idolroad", title: "アイドルへの道", cached: bool,
          // the rest only when cached:
          fetched: unix s, problems: int, convertible: {ok, approx, no},
          best_known_run: str, hiro_run: str | null,
          hiro: {games, ratio, step_seconds} | null,                // hiro's run vs best-known over all its games
          solvers: {"race": {games, budget, ratio,                  // ours vs best-known over all our games
                             shared_games, ratio_shared, hiro_shared}}}  // on the (problem, slot)s hiro also played
ProblemRow = {id: "AS-…", name: "yz-20261020-amao-3-000-tower-8", stage: "tower.8" | "hif.main1" | …,
              idol: "有村麻央" | null, idol_card: "i_card-amao-3-000", plan: "センス" | "ロジック" | "アノマリー",
              mechanic: "parameter_buff" | "lesson_buff" | "aggressive" | "stance" | "full_power" | "review" | …,
              turns: int, deck_size: int, core: bool | null,
              convertible: "ok" | "approx" | "no", reasons: [str],  // why approx / no, human-readable, English
              deck: [our card name] | null, items: [our P item name, or "<master name> (stage)"] | null,
              best_known: {mean, slot0, slots},                     // over its 32 slots
              hiro: {slot0, ratio} | null,
              results: {"race": {budget, scores: {"<slot>": score}, ratio, mean, think}, "ucb": {…},
                        "race@4": {…}},                       // key: solver at 1 s, "<solver>@<budget>" otherwise; {} before a run
              miss: [str],                                          // "conversion: …", "engine: …", "solver: …" tags
              note: str | null}                                     // hand-written analysis (gbench_notes.json)
config.gbench = {set, id, name, slot, item_names, status, reasons, best_known: score of this slot | null}
```

The converted config also has `idol`, `stage` (tower layer or null), `stamina`, `max_stamina`, `events` (turn → master text), `items` (each a list of text lines), `deck`, `custom: {}`, `extra_draw: 0`, and for the road `rivals` / `target`. Ratios are 0–1 floats (null when nothing was played). Scores are game points.

## Exam live feed

`server/gk/exam/live.py`: a real battle the agent plays, shown in the console in the emulator's shapes, as an assist (what the solver ranked, what it played, how its predictions went). The player keeps a `LiveFeed(source, config, stage_turns, idol, stage_no, send)` next to its mirror state and calls, each through `await feed.emit(method, …)`, which never raises (a failure to build or send is logged, the battle goes on):

| Call | When | Message |
|---|---|---|
| `start(state)` | the battle was read and the mirror built | `active: true`, `recommend: null` |
| `decide(state, stats, action, took)` | the search ranked the plays (`stats` straight from `search.evaluate` or `evaluate_spread`, on the state before the play) and `action` is about to be tapped | the ranking, `played`, a `pending` history row. A second `decide` with no `played` in between (the tap did not land) replaces that row |
| `synced(state)` | the screen was read and the mirror synced (new hand, statuses), before the search | the view at once, `recommend: null` and no projection until `decide` |
| `played(state, action, before)` | the play landed and the mirror applied it (`state` after, `before` the state before, for the card's name) | the view after the play, at once; the row stops being `pending`. When that play ended the turn (a SKIP or the last play), `view.turn_over` is true: the hand shown is the turn's leftover (each `playable` false), not unplayable cards, until `synced` brings the next hand. An `action` other than the decided one (the fallback SKIP) drops the row's prediction |
| `end(state \| None, result, rank)` | the result screen, or the run stopped mid-battle (`Actions._execute` ends a still-active `r.road_feed` with `result` = the run's state, `failed`/`cancelled`) | `active: false`, `result`, `rank`, `score`; `state` None repeats the last view |

No search runs for the feed: it shows the ranking the player acted on. Sources: `road` (`road.play_battle`) and `produce` (in-produce lessons and exams handed off from `produce._run_battle_handoff` to `road.play_battle`, which emits the same `exam-live` calls with `source: "produce"`). The bus topic is `exam-live` from `gk-actions`; the gateway forwards it to every `/ws/rpc` browser (push, no polling needed), keeps the latest, replays it to a new console, and serves its payload at `GET /api/exam/live`.

## Produce live feed

`server/gk/agent/produce.py` (`build_live_payload`, `_emit_produce_live`): live telemetry for `produce-play` on the `produce` bus topic from `gk-actions`. Emitted at run start, after each step (and before/after `_run_battle_handoff` with `in_battle: true/false`), and on run exit (`active: false`); failures to send are logged and never interrupt the produce loop. The gateway caches the latest envelope in `hub.last_produce`, forwards it to every `/ws/rpc` browser, replays it on new viewer connect, and serves its payload at `GET /api/produce/live` (falling back to `produceweb.idle_live()` before any run).

Payload fields: `active`, `updated`, `run_id`, `status`, `dry_run`, `scenario`, `difficulty`, `idol`, `plan`, `specialty`, `week`, `total_weeks`, `midterm_week`, `weeks_remaining`, `weeks_to_exam`, `stats {vo, da, vi}`, `stat_weights {vo, da, vi}`, `stamina`, `max_stamina`, `p_points`, `deck`, `items`, `drinks`, `guard_blocks`, `guard_block`, `in_battle`, `screen`, `step`, `recommendation` (full current recommendation including `ranked`/`options` and `delta_vs_base`), `planned_tap`, `recent_steps` (compact last 25 steps with nested `ranked`/`options` stripped), `final_rank`, `final_score`.

In the web console (`web/src/components/LiveProduce.tsx`, hosted in `web/src/views/Live.tsx`), the side assist panel beside the game stream auto-switches between **Produce** (weekly vitals, Vo/Da/Vi stats, 3 drink slots, collapsible P-items/deck, scored decisions and recent steps) and **Battle** (`LiveBattle`) whenever an in-produce lesson/exam or Road battle becomes active.

**Payload** (`exam-live` envelope `payload`, and `GET /api/exam/live`):

```
{active: bool,                      // true from start to end; false after end (the last battle stays readable)
 event: "start"|"synced"|"decide"|"played"|"end", // which call sent it (absent in GET's idle answer)
 source: "road" | "produce" | null, // null only before any battle (GET's idle answer)
 idol: str | null, stage: int | null,
 updated: <unix s> | null,
 view: <emulator View> | null,      // the mirror's state as it was when sent (before the play on a decide):
                                    // the emulator's View (Exam emulator → View) with id: null, seed: null, can_undo: false,
                                    // log: [{turn, text, kind: "play"|"rest", name?, icon?}] (plays that landed, no diffs),
                                    // timeline: [{move, turn, type, score, pred: {mean, p10, p50, p90, se, name} | null}]
                                    //   one per landed play + the current position (whose pred is the pending decision's)
                                    // projection: the decided play's per-turn score projection (stage.project of the
                                    //   stats passed to decide), null after end or with stats without traces
 recommend: {ranked: [{action, name, mean, rollouts, p10?, p50?, p90?, sd?, se?}], took: s | null} | null,
                                    // the emulator's recommend; the spread fields are missing on a forced move (no rollouts)
 played: {action: inst | "skip", name, best: bool} | null,   // the decision's play; best: it was the top ranked row
 history: [{move, turn, type, action, name, score, predicted, p10, p90, pending}],
                                    // one per decision: score = our score when decided, predicted = that action's mean
                                    // final score (null when not ranked), p10/p90 its spread (null without one);
                                    // pending: decided, not landed yet (at most the last row)
 result?: str, rank?: int | null, score?: int}   // on the end message only: 合格 / 不合格 / failed / cancelled
```

Example, mid-battle (trimmed):

```json
{"active": true, "source": "road", "idol": "氷渡香名江", "stage": 3, "updated": 1765170123.4,
 "view": {"id": null, "seed": null, "turn": 4, "max_turns": 12, "done": false, "score": 41230, "stamina": 22,
          "max_stamina": 36, "genki": 9, "plays_left": 1, "mults": {"vo": 12.92, "da": 6.68, "vi": 28.52},
          "turns": [{"type": "vi", "mult": 28.52}, "…"], "current_type": "vo", "statuses": {"impression": 14},
          "hand": [{"inst": 7, "name": "手拍子+", "playable": true, "cost": 3, "preview": {"score_gain": 3640, "turn_end_gain": 3640, "stamina": -3, "genki": 0, "statuses": {}}, "icon": "/zukan/icons/card/0123.png", "effects": ["…"], "rules": [], "rule_text": "…", "rule": {}}],
          "deck": ["…"], "discard": [], "removed": [], "held": [], "events_ahead": [], "pass_rank": 3, "unparsed": [],
          "items": [], "log": [{"turn": 3, "text": "本番前夜", "kind": "play", "name": "本番前夜", "icon": "/zukan/icons/card/0042.png"}],
          "can_undo": false,
          "timeline": [{"move": 0, "turn": 1, "type": "vi", "score": 0, "pred": {"mean": 152000.0, "p10": 131000.0, "p50": 151800.0, "p90": 171500.0, "se": 820.0, "name": "本番前夜"}},
                       {"move": 5, "turn": 4, "type": "vo", "score": 41230, "pred": {"mean": 158400.0, "p10": 140100.0, "p50": 158000.0, "p90": 176900.0, "se": 610.0, "name": "手拍子+"}}]},
 "recommend": {"ranked": [{"action": 7, "name": "手拍子+", "mean": 158400.0, "rollouts": 2210, "p10": 140100.0, "p50": 158000.0, "p90": 176900.0, "sd": 14200.0, "se": 610.0},
                          {"action": "skip", "name": "スキップ", "mean": 151200.0, "rollouts": 640, "p10": 133000.0, "p50": 151000.0, "p90": 169800.0, "sd": 14100.0, "se": 1200.0}],
               "took": 2.004},
 "played": {"action": 7, "name": "手拍子+", "best": true},
 "history": [{"move": 0, "turn": 1, "type": "vi", "action": 3, "name": "本番前夜", "score": 0, "predicted": 152000.0, "p10": 131000.0, "p90": 171500.0, "pending": false},
             {"move": 5, "turn": 4, "type": "vo", "action": 7, "name": "手拍子+", "score": 41230, "predicted": 158400.0, "p10": 140100.0, "p90": 176900.0, "pending": true}]}
```

The end message is the same with `active: false`, `recommend`/`played` the last decision's, no pending row, and `result`, `rank`, `score`.

## Produce loadouts

A produce formation is 5 own support cards plus the game's sixth, rental-only support slot (docs/screens.md, プロデュース step 2) and 4 memories (step 3). `gk-produce` models it from masterdata and the scraped inventory and searches it offline (`produce_sim --search-loadout`, docs/setup.md, Loadout search). Code: `crates/gk-produce/src/loadout.rs` (catalogs, inventory, `build_loadout`), `loadout_search.rs` (candidates, racing, report), `sim.rs` (the effects in the produce). Handoff item: docs/handoff.md, user feedback 3 (memories by engine calculation, plan filter).

### Inventory input

Written by the inventory scrape into `$GK_DATA/inventory/` (never committed); every field may be `null`. Fixture: `crates/gk-produce/tests/fixtures/inventory/`.

- `supports.json`: `{scraped_at, supports: [{id, name, rarity, type, plan, level, limit_break, confidence, ocr}]}`.
- `memories.json`: `{scraped_at, memories: [{idx, idol_card_id, idol_name, plan, rank, stats {vo, da, vi}, abilities [{id, text, level, confidence}], cards [{id, name, upgraded, custom, confidence}], items [{id, name, confidence}], locked, confidence, ocr}]}`.
- Read conservatively (`resolve_support`, `resolve_memory`): a support card resolves by `id`, else by exact / folded `name` in `supports.json`; its plan, rarity and type come from the master (a differing scraped plan is a note). `level` null → 1; a level above its limit break's cap (`level_caps[limit_break]`) → the cap. A memory's plan is its `idol_card_id`'s plan from `produce_hajime_legend.json` (master), else the scraped `plan`; a scraped plan that differs from the master's is an OCR slip, kept only as a note (an OCR'd センス on the ロジック 倉本千奈 memory #6 is still rejected); with neither it is rejected. Abilities resolve by master id, else by folded text (`memory_ability` texts); an unresolved one is dropped with a note. Two copies of one support id keep the higher level; memories with the same card (name, upgrade, customisation, phase) and the same ability ids are one candidate.
- **A memory brings one skill card into a produce**: the card with `"produce": true` if the scrape marks one, else the **first** card of `cards`. `upgraded` null → the name's trailing `+`, else not upgraded. `custom`: null / `false` = none; a list of option labels (「集中コスト値-」) or option ids, a picks vector matching `customs.json` (`[1, 0]`), or `{"picks": [...]}`; `true` alone (customised, unknown how) counts as none. The card drops at the start unless the memory has `"phase": "EndAuditionMid"` (then after a passed Midterm). Memory `stats` and `items` are not used: they are contest values, a produce does not take them.

### Plan filter (hard)

`plan_allows(idol_plan, entry_plan)`: the entry's plan equals the idol's or is `フリー`; empty / unknown is refused. `candidates()` drops every support card, memory and memory card that fails it (listed under `rejected` with the reason), and `build_loadout()` returns an error for any wrong-plan support card or memory, so no search, test or caller can build one. The rental (`--rental-support`) is checked the same way.

### What a loadout does in the emulator

`build_loadout(cats, LoadoutSpec {supports, memories}, plan)` → `SupportLoadout`. Support skills are read at the owned level (each skill's highest `levels[]` entry whose `card_level` ≤ the level).

Modeled from masterdata:
- **Start of produce** (`produce_start-*`): initial Vo / Da / Vi (`*Addition`), initial P (`ProducePointAdditionDisableTrigger`), max stamina, parameter bonus % per stat (`*GrowthRateAddition` ‰ / 10, added to the idol's growth on lesson gains), SP lesson rate per stat (`Lesson{Vocal,Dance,Visual}SpChangeRatePermilAddition`, `LessonSpChangeRatePermilAddition` for all), 相談 drink discount, and the per-card modifiers (event parameter / P / stamina +N %, スキルカードサポート発生率).
- **SP lessons**: with a real loadout each stat rolls its own SP lesson (`0.25 + bonus`); the schedule then picks among the three with their SP flags (the old presets keep one shared roll).
- **In-battle card upgrades (スキルカードサポート)**: each equipped support card gives a `BattleUpgradeSpec` with permil = floor(`upgrade_permil` (SupportCard `produceCardUpgradePermil`: SSR 37, SR 28, R 19, assist SSR 20 / SR 15) × (1 + Σ its unlocked 「スキルカードサポート発生率をN%増加」)) and its type. `gk_exam` (`State::set_support_upgrades`, `SupportUpgrade`) rolls, as each card enters the hand, `rng(0..1000) < permil` for every support not yet spent this turn, in support order; a success upgrades that card for the battle and spends the support for the turn. In a lesson only the supports of the lesson's stat (and assists, type Unknown) roll; in an exam each support rolls on turns of its type. The upgrades are set before the opening hand is dealt (it rolls like any other draw), and each support's rolls come from its own keyed stream (`key` = FNV-1a of `support:<id>`), so adding or swapping a support moves neither the shuffles nor the other supports' rolls (until the decks differ). Source: hiro-gakumas-hero's client-checked port (docs/research/hiro-produce.md §4); the master's search filter is `p_card_search-hand` for every support.
- **Produce-map triggers** (`MapTrigger`): レッスン終了時 (per stat, SP / normal, 「所持スキルカードが20枚以上」), Pポイント獲得量増加 (on the lesson's P gain), 授業・営業終了時, おでかけ終了時, 活動支給・差し入れ選択時, 相談選択時, 相談でスキルカード / Pドリンク交換後, 休む選択時, 特別指導開始時, スキルカードカスタマイズ時, 試験・オーディション終了時 (with 「15枚以上」), Pアイテム / Pドリンク獲得時, スキルカード獲得 / 強化 / 削除 / チェンジ時 with their filters (all, アクティブ, メンタル, SSR, トラブル, 「基本」, an effect group, and 「所持している◯◯効果のスキルカードが8枚以上の場合」). Each gives stats, stamina or P, with its rate and プロデュース中N回 count.
- **Support events**: each card's unlocked events (`card_level` ≤ level) with their effects: stat gains × (1 + event parameter up), P, stamina, a given skill card / P-item / P-drink, 強化 (random, or the best by `rank_upgrades` when the text says 選択), 「基本」 card チェンジ, and 削除 by the effect's `search`: `p_card_search-trouble-deck_all` (「ランダムなトラブルカードを削除」) deletes a trouble card (`DeleteTrouble`), `p_card_search-deck_all` (「スキルカードを選択して削除」, `s_card-3-0020` event 3) deletes the card `rank_deletes` values most to lose, no skip (`DeleteSelect`); both fire the 削除時 triggers (e.g. `s_card-3-0064` 「スキルカード削除時、ビジュアル上昇+11」). Until 2026-12-12 every 削除 was read as trouble-only, so the 選択 event deleted nothing. A gained P-item with battle rules joins the battle items; one whose text is a produce-map effect (「活動支給・差し入れ選択時、ボーカルが400以上の場合、ボーカル上昇+20・体力回復3（プロデュース中2回）」) is parsed into a trigger (`parse_map_item_text`).
- **Memories**: the produce card (upgrade, customisation compiled from `customs.json` picks via `CustomCatalog::rule_for_picks`) in the starting deck (or after the Midterm), and each ability that can fire in 初 (no produce-group limit, or `produce_group-001`; NIA / H.I.F-only abilities are skipped): start-of-produce effects as above, 「レッスン終了時、N%の確率で体力回復」 as a trigger, and 「レッスン開始時、N%の確率で…」 / audition-start abilities as `BattleEnchant`s put on the player at the start of the matching lesson (集中, 好調 / 絶好調 turns, 元気, やる気, 好印象, 全力値, 消費体力減少 turns, 温存, all cards' パラメータ値増加).
- **Card acquisition**: random offers follow the offer model in Skill-card offers below: lesson rewards, 活動支給 and 相談 shelves from the whole plan pool, 授業 / おでかけ (and the Challenge `school_end` pick) from the chosen family's pool, and one legend card picked after a passed midterm. Every run records `offers` (card, week, upgraded) and `acquisitions` (card, week, upgraded, source `start` / `memory` / `pick` / `shop` / `change` / `event` / `upgrade`).

Approximated (no masterdata for them; change these first when live data says otherwise):
- Support events: each fires with `SUPPORT_EVENT_FIRE_P` = 0.8, in order (event 2 only after event 1), at a uniform week in its window (event 1 W1–6, event 2 W5–13, event 3 W11–17), never on an exam week, before that week's action. The real triggering and the choice between an event's branches are not in the master.
- Offer rarity mix, upgraded chance and family-pool contents: fitted to live offers, not master data (Skill-card offers below). They drive the acquisition table.
- Effect groups of a card (for 「好調効果のスキルカード獲得時」 etc.) are read off its compiled effects (`card_effect_groups`), not the master's `effectGroupIds`.
- The base SP lesson rate 0.25 is assumed; the producer level is a setting (`producer_level`, default 60); memory ability `level` is ignored (the master has level 1 only).
- Not modeled (listed in the report's `unmodeled`): any support skill / event effect type not named above, P-item texts the map parser does not read, and memory-ability texts that are neither stat / P / growth nor a lesson / audition status.

### Skill-card offers

Code: `sim.rs` (`CardPools`, `OfferSource`, `offer_families`, `OFFER_RARITY_WEIGHTS`, `OFFER_UPGRADED_P`, `legend_pick_after_midterm`). Fit: `tools/agent/offer_fit.py` (docs/setup.md). Up to 2026-12-12 the emulator used guessed weights (R 52 / SR 34 / SSR 14 %), restricted lesson / 活動支給 / 授業 / おでかけ offers to the idol's おすすめ family and gave a legend card with 35 % on lesson rewards from week 12. That made the 好調 cards of a 好調 idol look near-certain (魅惑のパフォーマンス offered by W17 in 80 % of runs, シュプレヒコール 88 %).

**From master data** (gakumasu-diff at the pin; tables read with `tools/exam/masterdata.py`'s download, none committed):

- **Pool**: `ProduceCard` rows of the idol's plan and `ProducePlanType_Common`, `act` / `men` ids, rarity R / SR / SSR (`is_offer_pool_id`). Not offered: N starters (`-0_`), legend cards (`-100_`), support-event cards (`sup`), idol-own cards (`ido`). `isConversion` cards (スリリング, 一発勝負, 大胆不敵, パンプアップ, …) are offered like the rest; the live logs show them.
- **Family pools for 授業 and おでかけ**: each 授業 / おでかけ choice (`ProduceStepEventSuggestion` `p_s_e_s-event-detail-produce_006-{school,activity}-{early,middle,final}-plan1[-<stat>]-get_<family>` / `change_<family>`) names a reward `p_rd-produce-006-event_{school,activity}-{early,final}-exam_<family>-select-01_01`: the player picks 好調 or 集中 (for センス), and the reward is one card of that family. 授業 get costs 5 / 6 / 8 体力 (early / middle / final), 授業 gives +100 / +150 / +200 to its stat, おでかけ get costs 80 P and recovers 40 % of max 体力 (`stamina_recover_multiple-0400`). The `change_<family>` choices turn a card into one of that family (おでかけ change adds `p_card-00-acc-0_002`).
- **No family for lesson rewards, 活動支給, 相談**: nothing in the client master names a pool for them (the lesson reward and the 相談 shelf are server-side `p_rd` sets).
- **Legend cards**: only from the after-midterm event (`ProduceStepEventDetail` `event-detail-002-p_story-001-after-audition-mid-normal-0{1,2,3}`, `ProduceEventCharacterType_AfterAuditionMid1`): Vo / Da / Vi +80 / 40 / 20 by place, a P-item pick (`p_rd-item_set-produce_006-end_mid1_audition`) and `p_rd-card_set-legend-produce_006-all-select`: one of the plan's 5 legend cards (`ProduceLegendProduceCard`, 舞台の支配者 / 最高傑作 / 天下無双 / 完全無欠 / 王者の風格 for センス). `ProduceSetting.maxLegendProduceCardCount` = 1 for `p_setting-6`. The live log shows this pick (5 cards, 「SELECT 獲得」) right after the midterm.
- **PLv gates**: `ProduceCard.unlockProducerLevel` (2–74 on the センス / フリー pool; 0 = always). The pool cards above PLv 51 are エキサイト 56, 覚醒 53, ペース配分 67, 破竹の勢い 69, 天賦の才 70, 精神統一 74. The player's PLv is not recorded anywhere we read; the user's is 60 (2026-12-12), so `ProduceSimConfig.producer_level` defaults to 60 (`--plv`) and `CardPools::build` drops every card whose `unlock_plv` (cards.json, from `unlockProducerLevel`) is above it, legend cards included. At 60 that removes ペース配分 67, 破竹の勢い 69, 天賦の才 70 and 精神統一 74 from the センス / フリー pool (and 13 cards above 60 over all plans). The highest gate seen in a live offer is 立ち位置チェック, 51. An extract without `unlock_plv` offers everything: rerun `tools/exam/masterdata.py`.
- `p_random_pool-*` (`ProduceCardRandomPool` / `ProduceCardPool`) are the pools of produce *effects* (「ランダムな強化済みスキルカード」, H.I.F create sets), not of rewards; `ProduceCard.effectGroupIds` tag only the effect a card grants, so トークタイム (「好調状態の場合、使用可」) and 国民的アイドル (「好調消費1ターン」) have none although live 好調 offers include them.

**Assumed and fitted** (the `p_rd` reward tables are server-side). `tools/agent/offer_fit.py` over the run logs of 2026-12-11 (15 offers of 葛城リーリヤ【Agitato】, 41 non-legend cards after snapping OCR names and dropping a repeat after a resume):

| | R | SR | SSR | upgraded |
|---|---|---|---|---|
| observed | 15 (37 %) | 22 (54 %) | 4 (10 %) | 4 (10 %) |
| pool, uniform per card | 19 (29 %) | 29 (45 %) | 17 (26 %) | |
| old guess | 52 % | 34 % | 14 % | 0 |
| model (`OFFER_RARITY_WEIGHTS`, `OFFER_UPGRADED_P`) | 35 % | 55 % | 10 % | 10 % |

The old R and SR weights are rejected (binomial p 0.034 and 0.008); a uniform draw over the pool would make SSR 26 % (4 of 41 seen, p ≈ 0.01). Family: all 4 live 授業 offers have all three cards in one family (3 × 好調, 1 × 集中, by text mention), which the whole plan pool gives with p ≈ 0.009; the 29 other offers have 19 好調-related cards against a pool share of 57 % (p 0.23), so they are not family-restricted. The model:

- one offer is 3 distinct cards; each draws its rarity from `OFFER_RARITY_WEIGHTS` (a rarity missing from the pool is redrawn), then a card uniformly within it; a `unique` (重複不可) card already held is skipped; each comes upgraded with `OFFER_UPGRADED_P`;
- `OfferSource::Plan` (lesson rewards, 活動支給, 相談 shelf, support-event 「基本」 change) uses the whole pool; `OfferSource::Family(f)` (授業 and おでかけ get / change, Challenge `school_end`) uses the cards of family `f`: a card is in it when its compiled effects give the status (`classify_card_families`) or its master text names it (`offer_families`: 好調 / 絶好調 → 好調, 集中, 好印象, やる気, 強気 / のんびり, 全力 / 温存). The server's pool lists are unknown; this matches every live 授業 offer;
- after a passed midterm the emulator offers the plan's legend cards not held (while under `max_legend_card_count`) and picks one with `rank_cards`; lessons and 相談 never offer legend cards.

Rarity by week, lesson tier, SP or PERFECT and by source, and the size and refresh of the 相談 shelf are not resolved by 41 cards; one mix is used for all. Re-run `offer_fit.py` as runs accumulate and update the constants. hiro-gakumas-hero has no 初 offer model to compare with: it reads `ProduceCardPool` only for the H.I.F `produce_007-create_set-*` pools (docs/research/hiro-produce.md).

### Loadout search

`search_loadout(env, inventory, config, model, (label, preset), SearchOptions)`:
1. `candidates()`: resolve and plan-filter the inventory (above).
2. **Forward selection, supports first**: for each of the 5 own slots, race every remaining candidate added to the current formation against it with **successive halving on common seeds** (rung 1: `first_rung_runs` seeds per candidate, default 6 (4 before 2026-12-12, see CRN noise below); keep the top third; ×3 seeds per rung; `rungs` default 3, so the last rung has 54 seeds and always runs, even for a lone survivor) and take the best. Then the 4 memory slots the same way, in the context of the chosen supports. The race's pick is then **re-raced against the incumbent (the slot left empty) on `confirm_runs` (48) fresh held-out seeds** and taken only if its paired gain there is > `z_take` (0) × SE, i.e. its unbiased estimate is positive; a refused pick hands over to the race's next best, up to `MEMORY_CONFIRM_TRIES` (3) tries, each on its own fresh block; if none passes, the slot and the rest stay empty.
3. **Swap rounds** (`swap_rounds`, default 1): race every single-slot replacement (support ↔ unused support, memory ↔ unused memory) against the incumbent. If the race's best has a positive gain there, it is re-raced against the incumbent on a fresh block of `confirm_runs` held-out seeds and accepted only if its gain there is > `z_accept` (1.645) × SE.
4. **Final**: the winner, the pre-swap formation (when a swap was accepted) and the comparison preset (`--preset`, default `agitato-live`) on `final_runs` (64) **fresh** seeds (after the search's, so the selection's luck does not carry over) at the CLI `--deals`, paired; plus the winner with its memory cards removed (abilities kept) for the acquisition table.

**CRN noise** (`produce_sim --noise-study`, docs/setup.md; base = the 2026-12-12 fixture winner `s_card-3-0093`, `-0020`, `-0041`, `-0087`, `-0100` + memories #9, #2, #0, #4; 64 seeds from 1000, search deals 2, 128 exam rollouts, after merging `293f5f9`). SD of the per-seed 評価値 difference on common seeds (paired) and on independent seeds (unpaired). "Before" is the same tree with produce battles on the plain stream and the upgrades set after the opening deal (the code at `84c989e`):

| variant | paired SD before | paired SD after | unpaired SD (after) |
|---|---|---|---|
| Vi +1 at the start | 669 | 380 | 2462 |
| only `s_card-3-0100`'s in-battle upgrade removed | 1853 | 1995 | 2594 |
| `s_card-3-0100` → `s_card-2-0057` | 2251 | 2299 | 3096 |
| `s_card-3-0100` → `s_card-2-0084` | 2379 | 2157 | 3446 |
| `s_card-3-0100` → `s_card-3-0003` | 2160 | 2215 | 2668 |
| base vs base on other seeds | | | 2900 (before: 2258) |

The keyed streams make the battles themselves pair (tests `coupled_draws_do_not_depend_on_support_upgrades`, `opening_hand_rolls_support_upgrades`), and the small perturbation (Vi +1) pairs better, but a support change still pairs barely better than independent seeds. The row that removes only one support's upgrade rolls shows why: one different upgrade in one lesson changes that lesson's score, so the stats, then the next choices, offers taken and decks, and from there the run is effectively a new draw. The produce is chaotic in the loadout; shared seeds cannot cancel that, only more seeds can. Hence `first_rung_runs` 4 → 6 (rung SEs ≈ 2200 / √6 ≈ 900, then 520 and 300 at 18 and 54 seeds) and the held-out confirmation below.

**Why the held-out confirmation** (review of 2026-12-12): the race's last-rung gain is measured on the seeds the pick was selected on. The best of ~61 swap neighbours beats the incumbent there by more than 1 SE almost always even when no neighbour is better (with true gain 0, the old rule 「best gain > 1 SE」 accepted 98 % of the time), and the old memory rule (mean > −1 SE on the same seeds) took nearly any memory. Each confirmation is one comparison on seeds that played no part in the selection (held-out block `seed0 + 1 000 000 + k · confirm_runs`, a new block each time, disjoint from the race and final seeds), so no multiple-comparison correction is needed: a one-sided z of 1.645 gives a 5 % false-accept rate per swap round, and a swap that is not a clear gain is not worth churning the formation for. A memory is compared with an empty slot, which has no value of its own, so the plain sign of the unbiased gain decides (a memory with true gain 0 is taken half the time, which costs nothing; one that hurts by 1 SE is refused 84 % of the time).

Search runs use `search_deals` (2) pick deals; results are cached per (formation, seed). Evaluation is the full emulator: every support skill, event and memory card is valued by what it does to whole runs' 評価値, never by a heuristic score.

**Report** (JSON, `SearchReport`): `idol`, `idol_id`, `plan`, `preset_slot` (20: the only formation the agent edits), `supports[]` (`OwnedSupport`: `id`, `name`, `rarity`, `type`, `plan`, `level`, `limit_break`, notes), `rental_support`, `memories[]` (`OwnedMemory`: `idx`, `idol_card_id`, `plan`, `rank`, `card {id, name, custom_picks, custom_labels, after_midterm}`, `abilities` (master ids), `ability_texts`), `expected` (`runs`, `mean`, `se`, `p10`, `p50`, `p90`, `midterm_pass`, `final_pass`, `mean_stats`, `mean_stat_sum`, `mean_midterm_score`, `mean_final_score`, `mean_deck_size`), `sanity` (`sp_rate_cards` [Vo, Da, Vi]: winner supports with an SP-rate skill per stat; `sp_rate_pct`; `human_memory_cards`: [card, among candidates, chosen] for 国民的アイドル, 至高のエンタメ, シュプレヒコール, 仕切り直し, the memories humans field; humans also run 2 main-stat + 1 sub-stat SP cards. Reported only, the search does not enforce either), `preset_label`, `preset_expected`, `delta_vs_preset` (`mean`, `se`, `wins`, `ties`, `losses`), `swaps` (accepted swap labels), `pre_swap_expected`, `delta_vs_pre_swap` (winner − pre-swap; zero when no swap), `pre_swap_delta_vs_preset`, `steps[]` (per step the top candidates with paired gain, SE and seeds, the choice, and `confirm`: the held-out `PairedDelta` of the pick against the incumbent for memory takes and swaps), `acquisition_weeks`, `acquisition[]`, `candidates` (with `rejected[]`), `unmodeled`, `search_runs`, `final_runs`, `elapsed_secs`, `options`. The slot-20 writer (below) fills preset 20 from `supports[].id` and `memories[].idx`, joined with the inventory files; nothing else reads the report.

**Acquisition table** (`acquisition[]`, runs with the winner's supports and abilities but **no memory cards**): for every memory candidate's card, every card the winner's support events give, and the 12 most-offered cards: `offer_pool`, `once` (「レッスン中1回」), `rarity`, `p_offered` / `p_acquired` (week → share of runs offered it / holding it by then), `p_acquired_upgraded`, `memory_candidates` (idx), `in_winner_memories`. It is what justifies a memory: a memory card worth a slot is one the produce rarely offers (low `p_offered`) or a version it cannot give (a customisation, an upgrade it rarely reaches).

**Fixture run** (`--search-loadout --inventory crates/gk-produce/tests/fixtures/inventory`, defaults incl. 128 exam rollouts, 12 cores, 2026-12-12, after merging `40a286c`): 14 / 16 supports and 8 / 10 memories are candidates (rejected: the ロジック support `s_card-3-0009`, the ロジック memory #6, the memory with no plan or idol card #7, the lower-level copy of `s_card-3-0064`); 1528 search runs + 192 final runs in 572 s. Winner: `s_card-3-0093` 長旅おつかれさま！ Lv45, `s_card-3-0020` 食欲の秋なんです Lv40, `s_card-3-0041` キラキラして綺麗～っ！ Lv60, `s_card-3-0087` オシャレもメイクも♪ Lv50, `s_card-3-0100` 私たちも成長していくぞ！ Lv60; memories #9 仕切り直し+, #2 国民的アイドル+ (パラメータ追加), #0 魅惑のパフォーマンス, #4 存在感+. On 64 fresh seeds: 評価値 mean 14010 ± 249 (p10 11834 / p50 13529 / p90 16725), Midterm 100 %, **Final 41 %**, final score 154.8k, stats Vo 1235 / Da 1415 / Vi 1605 (sum 4255), deck 21.4; agitato-live 12315 ± 230, Final 25 %, 104.7k, sum 3931, deck 20.2: paired **+1695 ± 343** (W/T/L 46/0/18). Sanity: SP-rate cards Vo/Da/Vi 2/2/3 (+38.5 / 38.5 / 59.5 %); of the human memory cards it took 国民的アイドル and 仕切り直し and left 至高のエンタメ and シュプレヒコール (both candidates). Without memory cards the produce offered 仕切り直し by W17 in 11 % of runs, 国民的アイドル 8 %, 存在感 8 %, 至高のエンタメ 9 %, but シュプレヒコール 88 % and 魅惑のパフォーマンス 80 % (the old family-restricted offers; superseded below). Paired gains between the best two candidates of a step are often within one SE (≈ ±300–450 at 36 seeds), so close calls are noise-limited; raise `--first-rung` / `--rungs` for more seeds.

**Fixture run with the offer model** (Skill-card offers; same command, 2026-12-12, branch `t3/offer-pools`; "before" is `84c989e` on the same box): 1528 search + 192 final runs in 928 s. Winner: `s_card-2-0057` 威風堂々・お昼寝タイム Lv50, `s_card-3-0028` 一時休戦です Lv45, `s_card-3-0041` Lv60, `s_card-3-0093` Lv45, `s_card-3-0100` Lv60; memories #0 魅惑のパフォーマンス, #2 国民的アイドル+, #4 存在感+, #9 仕切り直し+ (before: `s_card-3-0020`, `-0041`, `-0087`, `-0093`, `-0100`; #1 シュプレヒコール+, #2 国民的アイドル+, #3 コール＆レスポンス+, #9 仕切り直し+). 評価値 14205 ± 218, Midterm 100 %, Final 48 %, stats 1258 / 1501 / 1615 (sum 4374), deck 23.6; agitato-live 12831 ± 227, Final 33 %: paired +1374 ± 300 (49/0/15). Acquisition without memory cards, P offered by W9 / W17 and P in the deck by W17 (before → after; the winners' supports differ, which only changes support-event cards):

| card | rarity | offered W9 | offered W17 | in deck W17 |
|---|---|---|---|---|
| 魅惑のパフォーマンス | SSR | 62 → 25 % | 81 → 34 % | 62 → 28 % |
| シュプレヒコール | SR | 70 → 69 % | 88 → 80 % | 41 → 33 % |
| 国民的アイドル | SSR | 3 → 28 % | 8 → 44 % | 0 → 25 % |
| 至高のエンタメ | SSR | 5 → 8 % | 8 → 9 % | 0 → 2 % |
| 仕切り直し | SSR | 8 → 16 % | 12 → 25 % | 3 → 9 % |
| 存在感 | SR | 6 → 66 % | 8 → 80 % | 3 → 44 % |
| コール＆レスポンス | SSR | 5 → 6 % | 8 → 16 % | 0 → 0 % |

The old model hid every card its effect classifier did not call 好調 (国民的アイドル, 存在感, 仕切り直し) and over-offered the ones it did (魅惑のパフォーマンス, エキサイト, ペース配分, 天賦の才 at 91–98 %). Now an SSR is offered by W17 in 9–44 % of runs: 国民的アイドル most (it is in the 好調 授業 / おでかけ pool, where the emulator mostly picks 好調), 至高のエンタメ least (集中 pool only). An SR such as シュプレヒコール or 存在感 is still offered in about 80 % of runs but taken in a third to a half, and its upgraded or customised copy only by memory. The legend cards are offered in 97 % of runs (every passed midterm).

**Fixture run after the review fixes** (2026-12-12, branch `t3/loadout-fixes` on `3c757b1`: offer model, StatPlanner, PLv 60; defaults: first rung 6, rungs 3, 48 held-out seeds per confirmation, 1 swap round, 128 exam rollouts; on the shared 12-core box at load ≈ 25 with `cargo test --workspace` running alongside): 2772 search + 192 final runs in 2671 s (the run before the StatPlanner merge, on an idler box: 2526 + 192 in 1192 s). Winner: `s_card-2-0057` 威風堂々・お昼寝タイム Lv50, `s_card-3-0003` お姉ちゃんに任せなさい！ Lv40, `s_card-3-0041` キラキラして綺麗～っ！ Lv60, `s_card-3-0100` 私たちも成長していくぞ！ Lv60, `s_card-3-0111` 小悪魔になっちゃえ♪ Lv60; memories #1 シュプレヒコール+, #0 魅惑のパフォーマンス, #4 存在感+, #9 仕切り直し+. Held-out confirmations: memory takes +1737 ± 396, +915 ± 394, +10 ± 343 (taken: positive, and an empty slot is worth nothing), +626 ± 376; the swap round's pick (`s_card-3-0003` → `s_card-3-0087`, +619 ± 402 on its race seeds) gave −154 ± 434 on fresh seeds and was refused, so the winner is the forward-selection formation. On 64 fresh seeds:

| formation | 評価値 mean ± s.e. | p10 / p50 / p90 | Midterm | Final | final score | Vo / Da / Vi (sum) | deck |
|---|---|---|---|---|---|---|---|
| winner | 15740 ± 257 | 13114 / 15786 / 18115 | 100 % | 72 % | 200.5k | 991 / 1460 / 2191 (4642) | 22.3 |
| pre-swap (no swap accepted: same) | 15740 ± 257 | | | | | | |
| agitato-live | 13485 ± 275 | 11444 / 13348 / 15883 | | 50 % | 148.9k | 1034 / 1200 / 1880 (4113) | 21.1 |

Paired winner − agitato-live **+2255 ± 328** (W/T/L 52/0/12); winner − pre-swap 0. Sanity: SP-rate cards Vo/Da/Vi 1/1/3 (+28 / 28 / 77 %); of the human memory cards it took シュプレヒコール and 仕切り直し and left 国民的アイドル and 至高のエンタメ. The first version of the confirmation gave up a memory slot after one refusal and left two slots empty (2 memories, +819 ± 312 over the preset before the StatPlanner); the race's next picks are now tried too.

### Slot 20 writer

Code: `server/gk/agent/slot20.py` (pure parsers + `Writer`), run from `produce.produce_play` (`_slot20_hook`). Mapped by hand on the Android host (540×960) on 2026-12-12; the real reads are `server/tests/agent/fixtures/setup/*.json` (and three frames), tests `tests/agent/test_slot20.py`. Python for now (live prototyping); the pure parsers are candidates for `gk-produce`.

**The setup as it really is** (Home → プロデュース → レジェンド; step chips top left):
- **Challenge P-items live on steps 1–3, not on 「4. 開始確認」.** Under the idol's stats a pink panel 「通常・SPレッスン上限 合計 +N」 sits left of three slots 1 2 3 (empty: a + on dark red). On 開始確認 the same slots are read-only (「未設定」, OCR 「未股定」; 合計 reads 「合叶」) and tapping them does nothing. A slot opens the picker: a top row of the three slots, a detail panel, the list 「チャレンジPアイテム選択」 (with 外す), キャンセル / 決定. **List rows carry no names**, only their effect lines (「パラメータ上昇量増加 / ライバルのスコア」 for the textbooks, 「ビジュアル上昇 / ライバルのスコア」 …) and 「通常・SPレッスン上限 +20 / +30」; an item's name shows in the detail panel once its row is tapped, and the tap puts it in the slot being edited (no auto-advance). 決定 saves that slot; キャンセル after a change asks 「キャンセル確認 / …選択状態を保存せずに戻りますか?」 (OK discards). The live account owns six: ボーカル / ダンス / ビジュアルの教科書 (+20) and ボイスレコーダー / ポータブルスピーカー / メイクアップミラー (+30); not はつぼし手鏡（紫） or 初星名刺ケース（橙）, which `recommend_challenge_p_items` assumes and so does the emulator's default `ChallengeLoadout` (optimistic for this account).
- **Step 2** shows preset 「N/20」 (its own counter; step 3 has another), a 3 × 2 grid (5 own + レンタルのみ), リセット / おまかせ under it. Tiles show art, Lv and limit-break marks, **no names**. A slot opens the support picker: the selected card's name is the line above 「獲得」 in the header, its skills/events on header pages 1/2, then a 3-column tile grid (badges 編成中, プラン不一致), プラン適正 ✓ and Lv sort, 編成詳細, キャンセル / 決定. The slot's current card is preselected.
- **Rental** (レンタルのみ): friends' rows (name, PLv, フォロー); the first friend's card is preselected and 決定 is live at once, and on 2026-12-12 it was a プラン不一致 card.
- **Step 3**: 2 × 2 memory grid, 「本日レンタル可能回数3/3」 under it. The memory picker's header shows 「獲得可能スキルカード」, the produce card (「存在感+」), its plan pill (「センスのみ」) and phase (「開始時に獲得」); header page 2 the abilities. Tabs 所持メモリー / レンタル (本日残り3回). 次へ with empty slots asks 「メモリー編成確認」 (完了する / キャンセル); with rentals left it asks 「レンタル可能」 (次へ = without).

**Root cause of "Challenge P-items never equipped"** (every Legend run up to 2026-12-12): the per-scene code looked for them on 開始確認, by the words チャレンジPアイテム / 通常・SPレッスン上限 (absent there) and 合計 (read 合叶), with fixed slot points at x 0.12–0.38 (the real slots are at the right, x ≈ 0.61 / 0.74 / 0.87, on steps 1–3), and it picked items by name from a list that has no names. Seeing none of its cues it tapped プロデュース開始. Its tests were synthetic layouts. The same live reads showed three more setup faults, all fixed in `screen.rs`: step 3 was read as the 「レンタル可能」 modal (its 「本日レンタル可能回数」 line) and 次へ skipped it, so memories were never set; the memory picker was read as the friend rental picker (its レンタル tab) and 決定 kept whatever memory was preselected (the wrong-plan memories of the 2026-12-11 run); the rental picker confirmed the preselected (プラン不一致) friend card.

**Flow** (non-dry runs; dry runs log what they would write):
1. Step 2, Legend, Challenge not done: `equip_challenge`. Slot centres from the panel: the slot buttons OCR found (「2」「3」, 「1」 is often missed) and the panel's right edge give slot width and gap, so a missing slot is derived. Slot 1: open, tap every row (scrolling the list by dragging its last row to its first until no new name) and read each name from the detail panel (snapped to the known Challenge items), choose three (`choose_challenge_items`: the master recommendation in order, then +30 stat items in the idol's `stat_bias` order, other +30, the textbooks): for this account and Agitato メイクアップミラー, ポータブルスピーカー, ボイスレコーダー. Each slot: tap rows until the detail panel names the target, 決定. `ProduceState.setup_challenge_equipped` keeps the names (the rival boost model uses them).
2. Preset navigation to 20/20 as before (swipe across the slot grid found from anchors; slots 1–19 are never edited and the guard blocks edits there).
3. On 20/20, recommendation `write_slot20` (the per-scene code never picks cards itself any more; any support / memory / Challenge picker it meets is left with キャンセル). The hook loads the report (`loadout=auto`: `$GK_DATA/produce/loadout.json`), joins it with `inventory/supports.json` (by id) and `memories.json` (by idx), and applies the **plan guard** (`plan_problems`): every support and memory must be the idol's plan or フリー, at most 5 / 4, no duplicate, the report's plan and idol must match the run; any problem stops the run with the reasons. Then:
   - Supports: open each own slot (grid from the preset counter, リセット and おまかせ), read the header, resolve the name (`resolve("support")`), キャンセル. Keep slots already holding a winner card; for each other slot open the picker, scroll to the top, and tap tiles top to bottom (tiles from the frame: the list band runs from the header's page indicator to the first overlay, the columns are the non-white runs, the rows `inventory.full_tiles`; tiles badged 編成中 / プラン不一致 / レンタル中 are skipped; tiles are keyed by column and content y, the offset from each scroll's measured shift) until the header resolves to the wanted id; re-check its plan; 決定.
   - Memories: the same, identifying a memory by its produce card (resolved under the idol's plan; upgrade from the trailing +; phase; plan pill) against `memories.json`; when several owned memories share that card, header page 2's ability lines decide (best fuzzy match, must beat the runner-up by 0.3). The › / ‹ page arrows are tapped at 1.6 indicator widths from the page indicator.
4. Rental: the per-scene picker takes the first friend row without プラン不一致 (rows are delimited by their フォロー buttons) and confirms only a card it picked itself; no row read → stop (no fixed fallback point).
5. 「メモリー編成確認」: 完了する only after the writer ran on step 3 (a loadout with < 4 memories), else キャンセル. 「キャンセル確認」: OK.
6. 開始確認: a Legend run stops (`stop_challenge_items_missing`) when any Challenge slot reads 未設定 or the panel is not found.

**Safety.** Every tap goes through `ProduceGuard.check_tap` on the scene it was planned from and `slot20.FORBIDDEN_TAPS` (the inventory scrape's list without 決定 / OK / 編成, plus おまかせ, リセット, 編成詳細, 外す, プロデュース開始, 使う, フォロー, レンタル); OK only on the キャンセル確認 dialog that says 保存せず. Reads go through the inventory scrape's `Scraper.read` (danger or an unexpected dialog three reads in a row stops the run). Every target comes from the current frame (OCR text, anchor-derived layout, the frame's tile grid); a missing target raises `slot20.Stop` and the run ends `stopped safely: slot 20 setup: …`.

**Verified** live (Android, 2026-12-12, by hand up to 開始確認 and back, nothing saved): the layouts and reads above. Offline only: the writer flows (a scripted game for the Challenge flow, the support tile search on a real frame). Not yet run live: `equip_challenge`, `write_supports`, `write_memories` end to end; the list scrolls (drags) on the x11 / DMM backend, where wheel notches may be needed instead.

## Produce emulator results

`produce_sim` (docs/setup.md, Produce emulator; code: `gk-produce` `sim.rs`) on 葛城リーリヤ【Agitato】 with the three Challenge P-items, `q_v2.npz`, `--runs 50 --deals 8 --seed 42`. The tables below predate the loadout change (Produce loadouts), which reseeds the streams per week and removes support-event / idol-own cards from the offer pools, so reruns give other absolute numbers.

### Stat planner and lesson HP (2026-12-12, branch `t3/stat-balance`)

The weekly stat choice (which レジェンドレッスン / 授業 / 追い込み stat) is now `StatPlanner` (`pick.rs`; formula in Code layout, `recommend_week_action`). It replaced `stat_marginal_value`'s `0.55 + 0.45·w` weights, deficit factor and lag boost. In short, an option is worth Δ`J`, where `J(stats)` is the expected final 評価値 with the remaining schedule spent as well as possible:

- every stat point is 2.1 評価値 directly (to the 3000 cap);
- plus its effect on each exam score `K · Σ_t mult(type_t)`, with the game's multipliers (curve, the 審査基準 shortfall factor that cuts every type while a stat is under its criterion, ×1.5) and the exam's turn counts;
- through the midterm / final 評価値 curves, the rank (rivals uniform in their master range × the Challenge-item multiplier), the rank stat bonuses, and a failed midterm ending the run;
- with every later lesson and 授業 assignable to any stat (lessons at their expected SP / normal PERFECT, split `equal_all_three`, × growth %).

Fitted constants (emulator dumps on `293f5f9`, both stat rules, 400 runs): `K` = 280 (midterm) / 800 (final), per-preset medians 246–320 / 679–898, the score spread as 32 empirical residual bins per exam (the midterm's bottom 3 % score under 0.28 × the median), rivals × 1.67 / 2.01. The planner never counts on a gain past 3000 overflowing to the other stats (the emulator does that, the game is unconfirmed); no preset run gets near the cap, so this changed no number below.

What it does: for 葛城リーリヤ【Agitato】 (`vida-03`: final criteria Vo 1062 / Da 1360 / Vi 1827, turns 3 / 4 / 5) it trains Vi, the top criterion with the most turns and the highest growth (18 %), and stops balancing Vo / Da: stats go from about 1150 / 1550 / 1370 to 950 / 1220 / 1950. Da and Vo end under their criteria. The planner prices that shortfall, which costs about 15 % on every final multiplier, against the stat points it would take to close it. A gap the remaining lessons cannot close is not worth chasing. A small one is: at W16 with Vo 1100 / Da 1100 / Vi 1200 it sends the lesson to Da, which then crosses 1360, while Vi at 1700 cannot reach 1827 (test `stat_planner_on_real_master_w16`). The human rule (W16 to the top criterion, W14 to the second) comes out where the stats allow it.

Dead ends on the way:
- A log-normal score spread (σ 0.41) underrated the midterm tail. The planner then left Vo and Da under the midterm criteria after W4 and W7, and agitato-live failed 5 of 150 midterms against 0 (−163 ± 199). The fit used the pooled residuals and the old `K` (240 / 610, before the offer model). Per-exam empirical residuals, the refit `K` and the new rival multipliers fixed it (1 of 150).
- The fitted `K` (score per unit of multiplier) does not depend on how the stats are spread. Fits with later turns weighted higher (ramp, last 3 × 3, last × 6) were no better, and neither was a split by the number of stats under criterion. So the score model stays linear in Σ mult.

**Lesson HP.** The agent almost never rests (0.00–0.05 rests per run) because lessons kept HP. `battle_utility_for_week` priced each HP left at the end of a lesson at the lesson week's `marginal_hp_eval` (4–50 評価値). 13–26 of 50 runs missed a PERFECT with HP to spare: W16 misses ended with 12–23 HP, which is worthless above `max − floor(0.7·max)` = 11 because of the +70 % heal before the final, and two W14 misses ended at 34–36 / 36. HP at the end of W16 averaged 12–17 and at W9 12–20, both above the 11 that the pre-exam heal makes free. Three alternatives, 150 CRN runs per preset (seed 1000) against `marginal_hp_eval`, with the planner on:

| lesson `hp_weight` | default Δ評価値 | agitato-live Δ評価値 | rests / run |
|---|---|---|---|
| `marginal_hp_eval` (old) | 0 | 0 | 0.05 / 0.01 |
| the next week's `marginal_hp_eval`, averaged over end HP 0…entry | −93 ± 136 | −31 ± 155 | 0.03 / 0.00 |
| ½ × `marginal_hp_eval` | −42 ± 110 | +108 ± 79 | 0.05 / 0.01 |
| **0 (shipped)** | **+233 ± 155** | **+298 ± 193** | 0.20 / 0.10 |

With 0 the lessons spend HP for score, and the schedule buys it back with 休む / おでかけ, which `marginal_hp_eval` still prices. So the schedule side of `marginal_hp_eval` is kept, and only its use as a lesson's terminal HP price is dropped. Exams already priced HP at 0.

**Results** (`--deals 8`, 128 exam rollouts, `q_v2.npz`). The baseline is `293f5f9` behaviour (`--no-stat-plan`, lesson HP priced); "planner" is the StatPlanner with lesson HP still priced; "shipped" is the planner with lesson `hp_weight` 0. CRN pairs are on the same seeds.

| preset | seeds | arm | Midterm pass | Final pass | 評価値 mean / p10 / p50 / p90 | mean Vo / Da / Vi (sum) | Midterm / Final mean score | paired Δ vs baseline |
|---|---|---|---|---|---|---|---|---|
| default | 42 × 50 | baseline | 100 % | 34 % | 12853 / 11218 / 12828 / 14167 | 1147 / 1577 / 1380 (4104) | 40175 / 118198 | |
| default | 42 × 50 | planner | 100 % | 30 % | 12902 / 10728 / 13068 / 14734 | 939 / 1210 / 1992 (4141) | 37697 / 115194 | +49 ± 296 |
| default | 42 × 50 | **shipped** | 100 % | 32 % | 12827 / 11014 / 12874 / 14811 | 948 / 1241 / 1957 (4146) | 36478 / 112682 | −26 ± 243 |
| default | 1000 × 150 | baseline | 99.3 % | 24.7 % | 12552 / 10681 / 12651 / 14878 | 1132 / 1538 / 1363 (4034) | 39473 / 110927 | |
| default | 1000 × 150 | planner | 99.3 % | 32.7 % | 12745 / 9990 / 12980 / 15018 | 927 / 1185 / 1961 (4073) | 38817 / 116470 | +192 ± 159 |
| default | 1000 × 150 | **shipped** | 99.3 % | 30.0 % | 13008 / 10757 / 12959 / 15181 | 962 / 1218 / 1968 (4148) | 41118 / 118002 | **+455 ± 161** |
| agitato-live | 42 × 50 | baseline | 100 % | 44 % | 13159 / 11571 / 13078 / 14934 | 1161 / 1537 / 1380 (4079) | 43826 / 134979 | |
| agitato-live | 42 × 50 | planner | 100 % | 42 % | 13433 / 11304 / 13252 / 14979 | 963 / 1214 / 1933 (4111) | 49592 / 145542 | +273 ± 272 |
| agitato-live | 42 × 50 | **shipped** | 100 % | 54 % | 13876 / 11543 / 14000 / 16408 | 1021 / 1243 / 1927 (4191) | 47904 / 158252 | **+716 ± 322** |
| agitato-live | 1000 × 150 | baseline | 100 % | 40.0 % | 13230 / 11195 / 13142 / 15146 | 1171 / 1553 / 1366 (4090) | 42834 / 139619 | |
| agitato-live | 1000 × 150 | planner | 99.3 % | 44.7 % | 13437 / 11304 / 13396 / 15580 | 946 / 1239 / 1930 (4115) | 48729 / 145133 | +207 ± 176 |
| agitato-live | 1000 × 150 | **shipped** | 99.3 % | 50.0 % | 13443 / 11122 / 13658 / 15329 | 957 / 1238 / 1924 (4119) | 48464 / 142604 | +213 ± 177 |

The shipped arm is +317 ± 101 評価値 over all 400 paired runs (inverse-variance pooled), with Final pass +5 to +10 points except default seed 42 (−2). The planner alone is +200 ± 118 over the two 150-run sets.

The stat choice is a low-leverage decision. Every allocation gives about the same stat sum: only growth % and SP differ, +30 to +110. At 2.1 per point, the direct term is most of any option's value, and the exam terms move a W16 choice by about 100–300 評価値. The gap to humans (about 4100 against 4600–5000) is the loadout, not the allocation. With the fixture inventory, `--search-loadout` on the shipped build chose 3 Vi SP-rate supports and reached a stat sum of 4926 (Vi 2966, at the cap), Final pass 80 % and 評価値 16731 ± 256, against agitato-live's 13184 (paired +3546 ± 343 over 64 runs, 700 s). It is not comparable with the 2026-12-12 fixture run in Loadout search, which was on the old offer model, and no `--no-stat-plan` search was run.

### Skill-card offer model (2026-12-12, branch `t3/offer-pools`)

The offer model in Skill-card offers (Produce loadouts) replaced the guessed one. `--runs 50 --deals 8 --seed 42`, default 128 exam rollouts, `q_v2.npz`; "before" is `84c989e`. "no legend pick" is the new model with the after-midterm legend pick switched off (an ablation build, not shipped), so the rest of the gain is the legend card.

| preset | build | Midterm pass | Final pass | 評価値 mean / p10 / p50 / p90 | mean Vo / Da / Vi (sum) | Midterm / Final mean score | deck |
|---|---|---|---|---|---|---|---|
| default | before | 100 % | 22 % | 11792 / 9530 / 12110 / 13694 | 1096 / 1445 / 1298 (3839) | 33905 / 89949 | 16.3 |
| default | new offers, no legend pick | 100 % | 12 % | 11594 / 9272 / 12104 / 13120 | 1100 / 1453 / 1324 (3877) | 40175 / 74470 | 17.5 |
| default | **after** | 100 % | **34 %** | **12853** / 11218 / 12828 / 14167 | 1147 / 1577 / 1380 (4104) | 40175 / 118198 | 18.5 |
| agitato-live | before | 100 % | 28 % | 12595 / 10514 / 12516 / 14245 | 1182 / 1423 / 1400 (4004) | 41727 / 109916 | 19.8 |
| agitato-live | new offers, no legend pick | 100 % | 12 % | 12188 / 10924 / 12224 / 13347 | 1167 / 1527 / 1372 (4066) | 43826 / 83180 | 20.3 |
| agitato-live | **after** | 100 % | **44 %** | **13159** / 11571 / 13078 / 14934 | 1161 / 1537 / 1380 (4079) | 43826 / 134979 | 21.7 |

- Before, a legend card reached the deck in 24 / 50 (default) and 28 / 50 (agitato-live) runs, at W12–W16 from a lesson reward. After, every run that passes the midterm picks one at W10 (天下無双 24–27, 最高傑作 10–17, 舞台の支配者 3–13 of 50), as the game gives it. That is the Final pass gain: without the pick the Final pass falls to 12 %.
- Without legend cards the new offers alone score a little lower (fewer guaranteed おすすめ-family cards from lessons and 活動支給), but the midterm rises (+6.3k / +2.1k mean score) because SR-heavy offers come early and 授業 offers are family-restricted.
- Offers per run rose from 54 to 59 (the 5 legend cards); cards picked rose from 466–484 to 543–549 per 50 runs and 相談 purchases from 46–51 to 77–83.

### Exam multiplier formula (2026-12-12, branch `t3/mult-reconcile`)

The 初 Legend exam HUD % for each type is the アイドルへの道 stage % (Memory sets, The stage %) times 1.5, rounded up:

- `base` = the exam's `ProduceExamBattleScoreConfig` ‰ for that type at the stat, interpolated and rounded up
- `factor` = 1000 − Σ, over the types whose stat is under the `ProduceExamBattleConfig` criterion `c`, of floor((250·c − 150·stat) / c)
- `stage %` = ceil((floor(`base` × `factor` / 1000) + 1000) / 10)
- HUD % = ceil(1.5 × `stage %`) (`gk_produce::exam_score_mults`, `PRODUCE_EXAM_MULT_SCALE`). `ExamSpec::score_mults` returns HUD % / 100.

This settles a disagreement. The hiro study (docs/research/hiro-produce.md, §2) said 初 has no ○/△/× factor. It said the raw curve (`curve‰ / 1000`) is right, because "the final HUD read 5.7 / 3.7 / 12.4". Those three numbers are not a HUD read. They are the emulator's own `last_battle_spec.mults` (5.692 / 3.674 / 12.3866), which the old raw-curve code had computed and saved in the run file. The HUD reads are in the battle trace, `<data dir>/road/traces/葛城リーリヤ【Agitato】-produce-lesson-1796990358.jsonl` (`type`, `mult` per row), and in `…-1796976617.jsonl`. The trace holds every 初 exam the agent has played. The stats are the run log's last read before the exam (`<data dir>/produce/runs/20261211-080827-…jsonl` and `20261211-115758-…jsonl`). Criteria are midterm Vo 323 / Da 414 / Vi 556 and final 1062 / 1360 / 1827 (`vida-03`, `p_exam_battle_config-vida-03-produce_006_{mid,final}`).

| Exam (run) | Log stats Vo / Da / Vi | HUD % Vo / Da / Vi |
|---|---|---|
| Midterm (`080827`) | 532 / 372 / 539 | 896 / 863 / 1245 |
| Midterm (`115758`) | 589 / 264 / 631 | 1059 / 734 / 1449 |
| Final (`115758`) | 938 / 532 / 1941 | 750 / 561 / 1448 |

The table gives the residual (HUD − predicted) / HUD at the log stats for each candidate formula:

| Candidate | Mid 080827 Vo / Da / Vi | Mid 115758 Vo / Da / Vi | Final Vo / Da / Vi |
|---|---|---|---|
| Raw curve (hiro; old `score_mults`) | +29 / +30 / +25 % | +35 / +37 / +29 % | +24 / +35 / +14 % |
| Raw curve × 1.5 | −6 / −5 / −12 % | +3 / +6 / −6 % | −14 / +2 / −28 % |
| Stage % (factor, +100 %), no 1.5 | +34 / +34 / +33 % | +36 / +33 / +33 % | +34 / +37 / +34 % |
| Stage % with no factor, × 1.5 | −23 / −22 / −25 % | −11 / −14 / −16 % | −34 / −25 / −39 % |
| **ceil(1.5 × stage %)** | +0.3 / +0.7 / +0.1 % | +3.8 / **0** / **0** | +1.2 / +5.0 / +0.8 % |

Only the last row fits the midterms and the final together. Every residual is ≥ 0, and a stat that lags its true value can only make the prediction low. The run log's stats come from the week screen and lag the exam. For example, the log shows no stat rise from the 115758 midterm itself. Reads like Vi 16 / 17 show that the OCR is noisy. A few points more makes every read exact:

- midterm 080827 at 534 / 375 / 539 (+2 / +3 / 0)
- midterm 115758 at 624 / 264 / 631 (Vo +35)
- final at 943 / 572 / 1941 (+5 / +40 / 0).

No other candidate gets close with any stat offset. The raw curve needs the final's Vo at 1325 and Vi at 2459. Raw × 1.5 needs stats *below* the log at the 080827 midterm.

The 1.5 is not in the master tables checked. These are `ProduceExamBattleConfig`, `ProduceExamBattleScoreConfig`, `ProduceStepAuditionDifficulty`, `Produce` (`produce-006`), `ProduceSetting` (`p_setting-6`) and `ExamSetting`. Their 初 Legend rows hold no 1.5 or 1500 except `ExamSetting.examParameterBuffPermil` 1500, which is the 好調 score buff. It is not that buff, for two reasons. First, the HUD % is the same with no 好調 and with 好調 up to 59 turns. The final's turn-1 read 1448 came before any play, and later reads match it. Second, the emulator applies 好調 on top of the multiplier. In road battles the HUD % equals the stage % with no 1.5. For 藤田ことね stage 26 the battle HUD read 569 / 3766 / 1939 %, and the stage file has 5.69 / 37.66 / 19.39. So the 1.5 is specific to produce exams, and its cause in the game is unknown. hiro's code reads 初 multipliers off the screen. Its bench fallback (`exam_env.from_hif_loadout`) uses the stage formula without the 1.5. It calls the server's figures 「已含各种加成」 (already including all bonuses). A new idol or exam config should be checked against its HUD reads before the 1.5 is trusted.

The test is `sim_exam_fidelity_against_live_reads` in gk-produce's rating_and_sim_tests.rs. It needs `<data dir>/master`. For every read above, it checks three things:

- the formula is within 0 to +5.5 % at the log stats
- the formula is exact at the lagged stats
- the raw curve is under 0.87 × the HUD.

The emulator results are below, with `--runs 50 --deals 8 --seed 42` and the default 128 exam rollouts.

- "before" is `40a286c`, which used `round4(stage % × 1.5 / 100)`.
- "after" is this fix. It only changes the rounding, so 733.5 % is now 734 %, as the HUD shows it.
- "raw curve" is the hiro proposal, measured and rejected.

| preset | formula | Midterm pass | Final pass | 評価値 mean / p10 / p50 / p90 | Midterm / Final mean score |
|---|---|---|---|---|---|
| default | before | 98 % | 10 % | 10988 / 8422 / 11154 / 13630 | 31298 / 71808 |
| default | after | 98 % | 10 % | 10970 / 8422 / 11155 / 13630 | 31246 / 71930 |
| default | raw curve (rejected) | 96 % | 0 % | 9734 / 6570 / 9878 / 12407 | 20539 / 50321 |
| agitato-live | before | 100 % | 20 % | 11686 / 8927 / 11988 / 14257 | 38362 / 92995 |
| agitato-live | after | 100 % | 22 % | 11737 / 8927 / 12006 / 14278 | 39209 / 96124 |
| agitato-live | raw curve (rejected) | 90 % | 10 % | 10514 / 7497 / 10980 / 12467 | 25478 / 68646 |

### Exam fidelity fixes (2026-12-12, branch `t3/midterm-research`)

The user has never failed a Legend midterm by hand, yet the emulator failed 12 % of them. Four modelling errors and one search setting were behind it; each was checked against master data, the saved live stages (`<data dir>/road/stages/葛城リーリヤ【Agitato】-produce-{midterm,final}.json`) and the live run log (`<data dir>/produce/runs/20261211-115758-…json`).

1. **Exam multipliers were 0.63–0.86 × the game's.** `ExamSpec::score_mults` returned `curve‰ / 1000`. The game's % is the アイドルへの道 stage formula (`server/gk/exam/stagepct.py`, exact on 130+ reads): `base` = the curve's ‰ rounded up, `factor` = 1000 − Σ over stats under their 審査基準 criterion of `(250·c − 150·stat) / c` (the ○/△/× check guides describe: one stat short lowers every type's multiplier), `% = ceil((base·factor/1000 + 1000) / 10)`, then × 1.5 (`PRODUCE_EXAM_MULT_SCALE`). No battle config reproduces the reads without it (all 183 produce and road configs tried). The formula, all nine live reads and the rejected alternatives are in Exam multiplier formula above. `exam_score_mults` is shared by the emulator, the live agent's picks (`gk.exam.produce_master.ExamSpec.score_mults`, now passing criteria) and gk-py.
2. **Turn types followed the player's multipliers, not the exam.** The game gives the lowest- and middle-weight 審査基準 types `round(n · weight)` turns and the top one the rest, ending `[lo, mid, hi]` (`pick::exam_turns`): both live exams match (`vida-03`, weights .25/.32/.43: midterm Vo 2 / Da 3 / Vi 5, final Vo 3 / Da 4 / Vi 5, each ending Vo, Da, Vi). `default_turns` (42 / 33 / 25 % by multiplier) is kept for non-exam stages.
3. **Challenge P-item rivals were a flat 1.31×.** Each item's `ライバルのスコアがN%増加` belongs to its triggered effect (`（プロデュース中5回）` / `3回`), so it adds per trigger: 17-card item 8 % × up to 5, `school_end` item 15 % × 3, 3-card item 8 % × 5, 2.25× once all fire, the "+125 %" guides quote for the final. The emulator now scales rivals by the triggers so far (midterm mean 1.63×, final 1.84×): harder than before.
4. **Legend lessons gave the whole score to one stat.** `overflow_split: equal_all_three` means the clear score goes to the chosen stat and the score past clear is split in thirds over Vo/Da/Vi: SP tier 1 PERFECT with the +90 cap is 85 + 165/3 = 140 / 55 / 55, tier 5 is 570 / 115 / 115, the figures human guides quote.
5. **Exam search was 16 rollouts per decision** (`deals · 2` clamped to 16–48). On the same exam states (CRN seeds), 128 rollouts passed 5 of the 6 midterms 16 failed (4128 → 13508, 4417 → 23326, 5196 → 17656, 7409 → 17036, 8805 → 21812). The live agent searches about a second per play, far more than either, so 16 understated the live pass rate. `exam_rollouts` now defaults to 128 (`--exam-rollouts`); `--lesson-rollouts 128` is optional (about 2.5× the run time).

| preset | build / search | Midterm pass | Final pass | 評価値 mean / p10 / p50 / p90 | Midterm / Final mean score | mean Vo / Da / Vi |
|---|---|---|---|---|---|---|
| default | before (`3362daa`) | 88 % | 4 % | 8867 / 4808 / 9420 / 10703 | 12614 / 37922 | 946 / 1070 / 1290 |
| default | fixes, exam 16 | 84 % | 6 % | 9793 / 4634 / 10412 / 12740 | 23622 / 54324 | 954 / 1226 / 1186 |
| default | fixes, exam 128 (new default) | **98 %** | 10 % | 10988 / 8422 / 11154 / 13630 | 31298 / 71808 | 1046 / 1332 / 1267 |
| default | fixes, exam 128, lessons 128 | 96 % | 24 % | 11731 / 9745 / 11764 / 14300 | 32280 / 84924 | 1102 / 1450 / 1305 |
| agitato-live | before | 88 % | 4 % | 9321 / 4546 / 10327 / 11300 | 15537 / 40002 | 1108 / 1029 / 1290 |
| agitato-live | fixes, exam 16 | 90 % | 14 % | 10221 / 8006 / 10630 / 12793 | 28524 / 60637 | 1001 / 1176 / 1268 |
| agitato-live | fixes, exam 128 (new default) | **100 %** | 20 % | 11686 / 8927 / 11988 / 14257 | 38362 / 92995 | 1097 / 1281 / 1368 |
| agitato-live | fixes, exam 128, lessons 128 | 94 % | 24 % | 11858 / 9928 / 12156 / 14440 | 38357 / 96897 | 1120 / 1301 / 1370 |

Ablations (default preset, exam 128, before the lesson split): old multipliers + old turns + flat 1.31× rivals: Midterm 96 % / Final 22 %; only the new turns: 98 / 24; new multipliers and turns with flat 1.31× rivals: 100 / 40 (so the per-trigger rivals cost the final most); old multipliers with the new rivals and turns: 86 / 8. Final pass counts of 50 runs are ±6 points of noise.

Where the midterm stands now: mean 31–38k against a 3rd-place line of 7.1–7.9k (rivals × 1.6–1.8); humans aim for 40k. The 1–3 runs in 50 that still fail have 13–15-card decks with 5–6 basics and 眠気 and score 7–9k, just under the line. One (agitato-live, seed 88) ended at 体力 35/36 with 7613 holding 国民的アイドル+ and コール＆レスポンス+: worth replaying, it looks like a play or engine fault rather than a weak deck. The game allows 3 retries (`continue_count`, shown on the modal as `あと3回`); the emulator models none and the live agent never takes 再挑戦 (see "Live pass line and retries" below).

**Live pass line and retries (2026-12-12).**

- *Rival boost on the live pass line.* `ProduceState.challenge_triggers` counts the Challenge P-item triggers (`cards_acquired`, `slot1`, `school_end`, `every3`) and is saved in the run JSON with `school_weeks` (the 授業 weeks already counted). The game gives no per-trigger signal the agent reads, so they are derived the way the emulator does it, by one shared Rust type, `gk_produce::ChallengeTriggers` (the emulator's own counters moved into it; `gk_py.produce_challenge_triggers(items, counts, event, deck_len)` / `produce_pick.challenge_triggers` expose it). A card joining the deck (`ProduceState.add_card`: a picked or bought card; the `card_popup` reward) fires the 17-card item (deck of 17+ after the add, at most 5) and, on every 3rd card acquired, the 3-card item (at most 5); a confirmed 授業 tile on the week schedule (`note_rest("class")`, once per week) fires the 授業 item (at most 3). The items are `setup_challenge_equipped`, else the recommended three (Legend only; no items means 1.0). `rival_mult()` = `ChallengeLoadout::rival_mult_after`, so each trigger adds 8 % / 15 % / 8 % up to +125 %. `_run_battle_handoff` multiplies the exam's `target_score`, `pass_target_score` and every rival's `min` / `max` by it (rounded half up, as the emulator) before building the `BattleUtility`, so `fail_score` (midterm) and the target the battle loop reads (`road.resolve_battle_target`, including its out-of-band check against the rival band) are the boosted ones. The spec keeps `rival_mult`, `target_base` and `pass_target_base`. Caveats: a card taken in a screen the agent does not parse is not counted (it errs low); a card seen both on a pick and on a reward popup could be counted twice.
- *Retries (再挑戦) are not free, so they stay off.* Masterdata only has `ProduceSetting.continueCount` = 3 (no price anywhere in it). The live modal 「再挑戦確認」 (run logs, 2026-12-11) shows `本日あと1回無料` on the retry button and `あと3回`: a retry is free only while a daily free allowance lasts, and what a retry costs after that is not in masterdata and was never observed. The agent therefore ends a failed midterm/final with `再挑戦確認 -> プロデュース終了` (a failed exam ends the run; `プロデュース終了` is allowed, `再挑戦` is not). `ProduceGuard` blocks `再挑戦` (listed in the destructive and confirm-modal keyword sets in `guard.rs`) as a tap and as a confirm, also on a modal with a cost label (`guard_tests.rs`, `retry_confirm_allows_end_produce_and_blocks_retry_and_mid_run_abandon`). Turning it on needs the cost after the free allowance to be read from a live screen first.

Why the final still fails (exam 128, default, 44 of 49 failed): the score is about half the line (median 0.47 × the 3rd place, 125k at rivals × 1.83), not a near miss (6 within 20 %). Stats at the final average 3666 (Vo 1051 / Da 1344 / Vi 1271), with 1.9 of the 3 stats under the final criteria (1062 / 1360 / 1827), so the shortfall factor also cuts every multiplier; humans reach the final with about 4600–5000. The decks are 17 cards without memories (humans: about 27, with 4 customised memories). Neither is a rule error: the default `SupportLoadout` has no support-card stat events or SP-end bonuses and no memories, and the lessons are not always PERFECT (W16, the largest, PERFECT in 43 % of runs at 14.6 体力 on entry; 16 lesson rollouts). Those are the next levers (the loadout model is being reworked on another branch).

### Earlier: BattleUtility + v_hp (2026-12-12, before the fixes above)

`--compare-hp-opt`, same seeds and model, with the old exam model and 16 exam rollouts.

| preset | arm | 評価値 mean / p10 / p50 / p90 | Midterm pass | Final pass | mean Vo / Da / Vi | Midterm / Final score | rests |
|---|---|---|---|---|---|---|---|
| default | baseline (`--no-hp-opt`) | 7828 / 4115 / 7952 / 10482 | 82 % | 2 % | 246 / 387 / 2284 | 12564 / 27978 | 0.94 |
| default | BattleUtility + v_hp | 8867 / 4808 / 9420 / 10703 | 88 % | 4 % | 946 / 1070 / 1290 | 12614 / 37922 | 0.12 |
| agitato-live | baseline | 8341 / 3901 / 8670 / 11476 | 80 % | 8 % | 183 / 506 / 2333 | 14926 / 35419 | 0.42 |
| agitato-live | BattleUtility + v_hp | 9321 / 4546 / 10327 / 11300 | 88 % | 4 % | 1108 / 1029 / 1290 | 15537 / 40002 | 0.02 |

CRN paired Δ: default **+1039 ± 370** (W/T/L 31/1/18), agitato-live **+980 ± 491** (34/0/16). The gain is all the schedule (`use_hp_opt`: HP-priced rest/outing and the Vo/Da balance); battle utility alone is neutral; the Midterm with `hp_weight = marginal_hp_eval`, `drink_weight = 160` was harmful (+34 ± 500, Midterm pass 72 %), so `battle_utility_for_week` zeroes both for the Midterm. The schedule spends little HP (rests 0.02–0.12); `marginal_hp_eval`'s 20–60 評価値/HP is likely too high after W10.

## アイドルへの道 battles

`server/gk/agent/road.py`, the `road-play` action (params `think`: seconds of search per play; `objective`: what
the search maximises, `mean` (default), `target` (P(final ≥ the stage's `target`); without one yet it falls back to
mean with a warning step), `upside` (p90) or `safe` (p10), see Search, Objectives). Started on a
battle screen (docs/screens.md, アイドルへの道 → Battle), it reads the battle, mirrors it in the exam engine
and plays to the end:

1. **Deck and items**: 所持スキルカード in list mode, scrolled with the wheel; each page's names (matched
   to the P図鑑 catalogue) and section headers are joined where pages overlap. Each card's in-battle
   text is compared with its P図鑑 text and, when `<data dir>/master/customs.json` is there, with every pick of
   the card's master customisation options (`customised` → `customs.detect`; Card customisations): a changed
   number or an added or changed clause gives the card a customisation record, logged as one
   「customisation <card>: … [master <pick>]」 step per card and a 「customised: <card>: <lines>」 step. A battle
   formed by road-clear also writes each record into the idol's memory catalogue, on the one memory of the set
   holding the card (`record_customs`; a card two members hold is logged as not recorded). The Pアイテム tab gives the item texts (names not in the catalogue
   are taken by shape). Names compare with a kanji 一 after katakana read as ー (`name_key`): P図鑑 spells the base
   cards スタンドプレ一 and 虹色ドリーマ一 that way, and the battle's 「スタンドプレー」 matched the + card and was
   then taken as customised. A pile read past its header count drops, from its end, cards another pile already holds:
   on the page where 山札's tail and an empty 除外 header both show, the tail was read again under 除外 (five of the
   twelve 2026-12-09 scouts had 2–3 phantom cards this way).
2. **Schedule**: the dial's popup: the current turn, the pass rank, the Vo/Da/Vi multipliers, each later
   turn's parameter, and the events by absolute turn. The popup scrolls a few rows at a time and a row
   at a page's foot is cut off, so an event keeps its longest reading over the pages; a turn-type word
   the event icon reads as (「ボーカルボーカル集中が…」) is dropped (`event_text`), but not 「ビジュアルターンなら」. The stage is saved as the three type multipliers
   and each turn's type; a turn whose parameter was not read is `?` (the average multiplier), and a type
   the schedule missed takes the HUD's % on a turn of that type.
3. **Setup events, target and master check**: the events the setup's 応援/トラブル icons gave (Setup events below)
   fill the turns the schedule cannot show (turn 1, the current turn) and any it missed; where both read a turn
   the schedule's stands and a disagreement is logged. Then `master_check` (Exam engine, Master data) logs
   how the read compares with master data and saves that under `reference`; when `road.json` is non-stale
   (`master.stale(road) is None`), the stage number matches, and fit ≥ 0.85, `master.apply_stage_events`
   substitutes the clean master `reference["events"]` into `config["events"]` (keeping the OCR read in
   `events_ocr` and logging every diff) so OCR garbles never drop stage events; when stale or low-fit, OCR
   events stand untouched.
   `target` comes last (`stage_target`): the read one, the score that beats the rival at the run's `rank`
   (default 1) in every result of this stage seen so far (`rivals_seen`, kept in the stage file across tries;
   `rivals_target`), is kept only when it agrees with master data, i.e. lies within that place's master range + 1
   (min + 1 ≤ read ≤ max + 1); otherwise, and before the first result, the target is master's for that place
   (its max + 1), logged as 「target N from master data …」. Without master rivals for the place the read stands
   (null before a result). The rank is the run's: the logged 「master target」 is 1st's, so at `rank` 3 the target
   is 3rd's max + 1. Why: on 2026-12-10 a stage-25 result read 491,263 / 350,818 / 550 (the third row cut to its
   last digits) and set the rank-3 target to 551 where master data says 211,544.
4. **Mirror**: the stage config is compiled (`compile_stage`: events, items and customised cards as rules) and
   saved; `sim.new_state(start=False)` with the rule DB's cards (customised ones from the compiled config) and
   the multipliers, `sim.add_stage(compiled events, compiled items, turn types, extra_draw=1 when 応援 is
   active, now=current turn)`.
5. **Each play**: the HUD read in one OCR call (`ocr_regions` pastes the regions onto a blank canvas, one
   row each, so nothing merges): turns left, this turn's type and %, 体力, 元気, our score (our framed
   column), SKIP, and the hand labels (a box with two names run together is split by known names). On a new
   turn, the mirror runs `end_turn` (its random draws are put back) and takes the status list (scrolled until a
   page no longer changes, at most 5 scrolls: a fixed 2 scrolls never read 絶好調 or 消費体力減少 at stage 19's
   turns 19–20, where the score shows they were on, so the mirror zeroed them). The hand is
   synced by name from the deck (or the discard after a reshuffle), `search.evaluate` ranks the plays (sent to the console as `exam-live`, see Exam live feed),
   and the card is tapped twice at its label's x (y 740) or SKIP is: the first tap selects it, its detail box's title
   is read and checked against the card meant before the second tap plays it (`select_card`, Battle timing,
   third pass). A 決定 confirm is accepted. A play counts as
   landed when the hand or turn changes, or SKIP goes, within ~4 s (`landed`); after three tries that did not, the
   mirror does not apply it: the frame is kept as `data/logs/road-noland-<ts>.png`, the hand is re-read and tried
   again, and a second such round ends the turn with SKIP instead. A tap can play the card beside the one
   meant (stage 19: twice, both the turn's last play, so the hand read cannot show it), so on the next read
   `which_landed` plays each playable card of the hand before the play on a copy of the mirror (with the
   turn ends since) and compares score, 体力, 元気, 集中 and 好調 with the read; when another card fits clearly
   better (under half the error; within a turn only a card that left the hand, and none when the card meant left it;
   not asked at all when the selected card's title read as the card meant, Battle timing, third pass), the mirror's play is redone with it (`follow_landed`: its once, delayed
   and trigger effects are not in any status read) and the next trace row carries
   `"misplay": {"meant", "played", "choices"?}`, which `fidelity.py` and `replay.py` follow. The read after that also gives the row `prev_landed` (Trace rows). The popup
   taps (`r.road_tapped`, tile index or None for キャンセル) are read again against the hand left after the card
   that did play (`tile_answers`, the inverse of `choice_tile`): the same tile is another card then. The
   misplay's `choices` are those answers, and the replays force them instead of the row's (`fidelity.answers`). **Choices**: once a play has landed and before the mirror plays it, `decide_choice` checks whether
   it meets a choice point with more than one answer (`search.variants`: the copy item on an active card, a 保留
   card); if so, every answer is raced from the pre-play mirror with `think` seconds each
   (`search.evaluate_choices`, the run's objective and target), logged as 「copy: X (なし=…, X=…, …)」 (「hold:
   …」 for 保留), and forced on the mirror's play. The popups the play opens are answered in order from the
   mirror's log (`r.road_choices`): `pick_choice` taps the chosen card's tile and 決定. For none it taps
   キャンセル: unconfirmed live (TODO; 決定 is inert with nothing picked, so キャンセル is the likely way, and
   the use is spent either way); a はい/OK confirm after it is accepted, and if the popup is still up it takes
   the best card answer instead and redoes the mirror's play with it (logged as a warning). The trace row
   carries `"choices": [[kind, card or なし], …]`, which `fidelity.py` and `replay.py` force. To confirm in
   game: play an active card with the copy item, answer none, and check the popup closes on キャンセル, no copy
   shows at the deck's bottom (山札 list), and the P item's remaining-uses badge on the battle HUD's item column
   still drops by one. The HUD's
   type fills in a `?` turn, and its % replaces that type's multiplier only when within ±20% of the known one
   (`stage.plausible`: OCR turns 670% into 1670%; the game never changes it mid-battle); either change is
   put into the mirror (`stage.restage`) and saved to the stage file.
   Our score's crop runs 3 px past our column's right frame line: a 6-digit score overflows it, and the old
   crop dropped the last digit (188,119 read as 18,811). A status the list read misses — or clips at a scroll boundary
   to an empty line with no parsed number (`{'line': ''}`) — keeps the mirror's own value (集中 98 missing once read as
   0, and a clipped 好印象 once wiped 好印象 to 0 and sank projections from 258k to 88k); `parse_statuses` overwrites an
   unparsed entry if a later scroll page reads a number for it, and `Mirror.sync_status` only overwrites resources,
   `tbuff` and `pct` when a numeric field is actually parsed (an explicit `0` still syncs). Stackable percentage
   statuses (`好印象強化`, `パラメータ上昇量増加`, `パラメータ上昇量減少`) collect all distinct `(pct, turns)` rows across
   scroll pages into `"stacks"` (deduplicating overlapping pages while keeping top-level fields) so multiple stacks
   (e.g. a permanent 25% P-item plus 200% 4ターン from びしっとキメ顔+) all sync into `s.pct`. スランプ is synced. A lone selected card hides
   its label under SELECT: `wait_ready` taps the stage (270, 250) to deselect it. A status-list title with no known name (kana/kanji, no digits) is kept as `?<title>` with its value line and logged as 「unknown status …」, so a new status's name can be learnt from the run log (e.g. stage 20's looped-arrow 「N回」 status from 「次に使用するアクティブスキルカードの効果をもう1回発動」); the mirror ignores it until it is mapped.
   **ターン追加**: a turn can be added mid-battle (stage 20's P item: an active card right after a mental one,
   9 times; 私がスター; a stage event). The game plays it after the last scheduled turn and the dial stays at 1
   (Added turns, under Exam engine). After the mirror's turn was over (`m.s.turn_over`), a held dial at 1 counts as
   an added turn (`held_dial_is_added_turn`) whenever the play actually advanced the turn (hand changed, `SKIP`,
   score increased, or rival scores strictly increased via `rivals_advanced`, excluding `played_nothing` swallows — so
   an added turn that draws the same hand after `SKIP` still advances): the total grows by one, the mirror's turns
   (and multipliers, the last turn's) are extended if its own ExtraTurn did not already, and its turn end runs.
   With the dial above 1 the HUD is read once more (`wait_ready`): a lower dial is an ordinary turn change (the
   first read missed the drop), and so is a held dial under the next turn's scheduled type when it differs from
   this turn's (`held_dial_shows_next_turn`: the 5 → 4 drop can go unread for a whole turn) or when rival scores
   strictly increased (`rivals_advanced`, covering consecutive same-type turns such as `da → da`); otherwise it is the
   same turn (a missed tap, a redraw such as 仕切り直し+, an extra play). Before 2026-12-10 any held dial counted as an added turn, so the mirror's turn (total − dial + 1)
   ran one ahead of the game's from there and fired stage events and took turn types a turn early.
6. **End**: `settled_result` waits (up to 30 s) for the result ranking (`results_ranking`: ログ and ≥3 「…Pt」
   rows) to read the same Pt rows twice running, and reads the result from that; without a steady read it takes
   the last ranking seen, or the screen as it is, with a warning step. A battle ends on a 不合格 / CLEAR title card
   and the rows then slide in one by one, so the first scene after the last play is not the result: on 2026-12-10
   (氷渡香名江 stage 25) one try read only 「491,263Pt / 350,818Pt / 550Pt」 (no ログ, so no rank, and 3rd's
   210,563 cut to 550) and the next read only 「不合格」. Then 次へ to CLEAR.
   `result_scores` splits the 「…Pt」 rows into ours (the row with ログ; without ログ but all six rows, the one
   nearest the mirror's final score) and the others', best first; with at least three others they are appended to
   the stage file's `rivals_seen` as `{t, ours, rivals}`, which sets the next try's `target`.

**体力 (HP) box**: `hp_box` locates the yellow-green heart under the stamina bar by HSV colour (x 390–445, y 155–188) and crops strictly to its right (`heart_right + 2` to `871 − heart_left`, y 156–184, 3× enlarged) using the group's centre-alignment around x ≈ 433.5. A fixed x 425 crop sliced half the heart when HP dropped to 1 digit (reading 0/5 as 20/25), clipped the heart's right edge at 2 digits (reading 35 as 135), and caught both stage spotlights to the right and a card preview's `-N` cost bubble below. `plausible_hp` also rejects extra-digit spikes above `max_stamina` (≥100 or > stamina + 20) in `Mirror.sync_status` and `status_check_due`.

**元気 (genki) box**: `shield_box` locates the cyan shield at the right end of the stamina bar within x 460–540, y 130–160 (width 22–32, top y 131–136, height 4–28 so 2-digit numbers that bisect the cyan fill into a 6–17 px top cap—such as `20` or `32`—still match while cyan stage background is ignored) and always returns a full 28 px tall crop (`x − 3` to `x + w + 3`, `y − 2` to `y + 26`, 3× enlarged), avoiding the bottom-edge clipping that turned `3X` into `35X` and excluding card-preview `+N` bubbles below y 160. `plausible_genki` also rejects extra-digit spikes above `max(s.genki * 3 + 100, s.genki + 2 * s.motivation + 100)` in `Mirror.sync_status`, `status_check_due`, and `turn_change_guess` while preserving legitimate 100–999+ やる気/元気 gains.

**Rival columns**: `rival_columns` finds the other five columns of the ranking row (our column is framed by two white
lines ~90 px apart, and a lone white line divides 1st–3rd from 4th–6th; each stretch between holds as many ~54 px
columns as fit), and `read_hud` reads each column's score (y 96–124) in its own OCR region: `hud["rivals"]`, 1st place
first, logged in every trace row's `hud`. On the saved battle frames it read all five exactly. The rivals' scores
climb turn by turn, so mid-battle they are only a lower bound on their finals; the traces keep them to fit that curve.

**Setup events** (`read_setup_events`, road-clear only, param `setup_events`, default 1): on the stage setup, after
the memories are formed (the main memory's おすすめ効果 decides the events) and before 挑戦する, each 応援/トラブル
icon (`setup_event_icons`: the blue/red diamonds right of the turn count, (306, 57) and (362, 57) on stages 1, 10,
11 and 16; the mask is closed with an 11 px kernel first, since a 「+1」 icon's white cross split it into pieces under
the 18 px floor and stage 16 found 1 icon of 2) is tapped. The probe watches up to 4 s for the frame to change (the
popup can take over a second: on 2026-12-10 a single look after 1 s saw nothing on stage 16, the popup opened
afterwards, covered 挑戦する and ate its tap). What opened is kept as `data/logs/road-setup-<stage>-<i>.png`, its text is
read (scrolled until it stops changing) and logged, and it is closed (応援/トラブル詳細 with its 閉じる, `close_events_popup`;
else the round ×, else 閉じる, else a tap at (30, 560)). After an icon that opened nothing in 4 s, and once more 1 s
after the last icon, a 応援/トラブル詳細 that opened late is closed. If the screen is not the setup afterwards, the
probe gives up with a warning and the run goes on. **Starting the stage** (`start_stage`): 挑戦する, then up to 40 s
for the battle or a story's SKIP. 応援/トラブル詳細 over the setup (before the tap, or eating it) is closed with 閉じる
(by position (270, 845) when unread), logged as a warning, and 挑戦する tapped again, 3 times at most; then the run
fails with 「応援/トラブル詳細 kept the battle from starting」. `on_setup` is false while that popup or the main-only
notice is up.
`parse_setup_events` takes 「Nターン目」 headers (including OCR variants 「2夕-目」 / 「3タ目」 / 「11タ-目」 at x < 160, y < 835) and the text under each, excluding left-column circular icons and clipped next-turn digits (right edge ≤ 120) as well as the bottom 「×閉じる」 button (y ≥ 835). `_legible` counts Japanese characters plus digits (requiring ≥ 2 Japanese chars) so short events like 「元気1.5倍」 or 「集中2倍」 pass the ≥ 4 floor in both `parse_setup_events` and `parse_schedule`. The result is kept for that stage's tries
(`r.road_setup_events`) and saved as `events_setup`.

**`road-clear`** (params `idol`, `upto`, `rank`, `think`, `objective`, `stage`, `memsets`, `script`, `retire_at`, `retire`: give up doomed
tries, default 1, see Early retire; `script` and `retire_at` also on `road-play`, see Fixed deals) clears an idol's stages in order: home →
コンテスト tab → アイドルへの道 → the idol (matched loosely: OCR reads 氷 as 永) → the map, 挑戦する on the current
stage (or, with `stage`, that stage's node first: `select_stage` taps the node's number and scrolls the map until it
shows; the selected node reads STAGE n above its 挑戦する (its big white number can go unread, as on stage 24; then the neighbours above and below give it. On some maps the full-frame read misses every node number: `map_numbers` then reads a crop of the map, once as is and once with white digits inverted, and taps by the crop's positions). A pinned run that lands on another stage's setup (the current one) goes back to the map first, and a stage's results exit (一覧に戻る) lands on that idol's own map, not the アイドルへの道 top; after it reaches `rank` the run selects the stage the map
opened on, `selected_stage`, since the map keeps the picked node selected) → the setup (memories picked by ステージ総合力, slot by slot: each pick waits for the picker to move to the next slot, メイン → サブ1–3; when the button reads plain サブ決定, its number unread, the slot is the count of tiles marked …編成中; the setup shows through behind the picker, so only a setup without メイン/サブ決定 ends the formation, and a setup still showing the empty-state hint gets a second formation; 「メモリー未編成」 (挑戦する with no memories, which would auto-fill defaults) is cancelled. Early stages have fewer Sub slots. Formed on every run's first try, since the game keeps the last formation, which may be an earlier run's rotated set; changed every second miss, except on max-score stages, `MAX_SCORE_STAGES` = {24}, which keep the strongest) → `play_battle`. Below
`rank` it retries through 再挑戦 (tapping 次へ up to 3 times and waiting up to 15 s each for 再挑戦 or 次へ to show) and the 「再挑戦確認」 dialog (編成して on every second miss, else 同じ編成で), up to
8 tries (param `tries`: a per-stage budget; when set, running out of it ends the run cleanly instead of failing, for rotating idols); stops after `upto`. **Fast mode** (`fast=1` on road-play and road-clear, the default since 2026-12-09; `fast=0` reads the status list every turn): the status list (the side panel popup, several scrolls, ~3–5 s) is read at battle start and then only when `status_check_due` says so: on a stage event's turn and the one after, after a misplay, every 4 turns, or when the HUD's 体力 / 元気 / score at a turn change disagree with the mirror's prediction (score by more than 2% or 50). Otherwise the mirror's own statuses stand and its plays-left is kept. Each forced read logs 「fast: statuses read at Tn (why)」 and the battle ends with the read/skip counts. The deck and P items are only read once per battle anyway. Before tapping a card the player clears a leftover selection (a SELECT label on screen, or any retry) with a tap on the stage at (270, 250): a selected card that cannot be played (覚醒 without 好調) kept the taps on other cards from landing and the turn looped. Two HUD score reads in a row below 90% of the mirror's resync the mirror down (one is a short read; two mean the mirror over-scores, e.g. an item read without its use limit). On the P item tab a 「(試験・ステージ内N回)」 read at the head of the next item moves back to the item above (`parse_items`). A HUD score more than 2.5× (+20,000) the mirror's is taken as a misread (an extra digit) and not synced, since a synced score never drops again. `wait_ready` counts the hand as settled only when two reads 0.3 s apart agree on the names and their x positions (to 12 px): a read taken while the drawn cards still slide in put taps on the neighbouring card. A run that starts on another idol's stage setup or map (the last run's) goes home first (`shows_idol`). A run cut off mid-battle (game exit) resumes through 「アイドルへの道再開」 → 再開する. **Battle traces** go to `data/road/traces/<idol>-<stage>-<start>.jsonl`, one row per play (HUD and statuses before, hand, the play, the ranking, the mirror before and after). The first row also writes `<same name>.config.json`, the stage config as that battle read it (`data/road/stages/<idol>-<stage>.json` is overwritten by every battle start, so an old trace needs its own copy to be replayed). At each battle start `data/road/current.json` records `{idol, stage, trace, t}`; a battle that resumes mid-way (from turn 2 on) for the same idol takes its stage number (`r.road_stage`) and trace name from there, so it keeps its stage (road-clear's loop takes the stage back from `r.road_stage` after the battle, `battle_stage`: a run that starts on 再開する sees no setup, and before 2026-12-10 counted and retried the battle as stage None) (traces from before 2026-12-09 are filed as `-x-`) and goes on in the same file. **Resume replay** (since 2026-12-10): the status list cannot show delayed effects, 「以降…」 triggers (輝くキミへ+), once-per-battle uses or the piles, so a mirror built from reads alone loses them. A resumed battle therefore replays the trace's rows into the mirror (`road.resume_mirror` → `traces.resume_state`: `traces.run` with `follow`, i.e. each row's HUD and status list synced before its play as the live mirror did, the card that really left the hand, the popup answers), from the trace's `.config.json` snapshot (else the resume's own read). The trace's rows are read in the game's numbering (`traces.game_turns`, Road trace replays), the same as the resume's turn (the schedule's, N − dial + 1), so the rows up to the resume's turn are replayed and a row past it is dropped (noted in the step; `resume_rows`). Rows after an earlier resume mark need nothing more: the resumed mirror wrote them in the game's numbering too, and `game_turns` places old rows from either side of the mark by the dial. The one exception is a resume at dial 1: the turns a ターン追加 added are played after turn N with the dial held at 1 (Added turns, under Exam engine), so the resume reads turn N while the rows may be in an added turn past it; then every row is replayed, the mirror's turn is the last row's, and play_battle takes it as the battle's turn (`now` and its total). (Before 2026-12-10 the rows were in the agent's own count, ahead of the game's after each false added turn, and `resume_rows` / `shift_turns` / `trace_turns` moved them, the replay's delayed effects and trigger expiries, and the rows after a resume mark between the two counts; one count made all three moot.) It then ends the turns between the last row and the resume, takes the multipliers and types from the resume's schedule read (with the turns the replay's ターン追加 added after them, the last turn's, so a pending added turn is not lost), and syncs the statuses and HUD read at the resume as at any battle start (the score too: the replayed one can be more than 10% off, which the first read would not sync). It logs 「resume: N rows of … replayed into the mirror (… triggers, … delayed effects)」 and writes a resume mark (Trace rows below). With no rows, every row past the resume or a final mark (another battle), or any error in the replay, the mirror stays as read and the step says why; the battle goes on. The last play before the cut is replayed as written; whether it landed is unknown (no read after it). Hand reading and taps (2026-12-09): a crowded hand cuts each label off at the next card (「シプレヒリクションスリリン花萌季…」), so `split_labels` also matches name prefixes (4+ characters) and places cards by the matched lengths; a lone label whose OCR box ran into a neighbour or blank space is placed by its right edge; then `snap_hand` moves each card onto its label strip, found by `card_bands` (columns of the label row y 824–852 that are mostly light with some dark, in runs 60–170 px wide). Up to 3 cards sit 163 px apart around x 270 (1: 270; 2: 188.5, 351.5), so a card with a dark strip (眠気) still gets its place when the strips found agree with that layout. When strips and names have the same count they pair in order, else each name moves to a strip within 80 px. A SELECT in the hand row (a card left selected) makes `wait_ready` deselect first. When the hand reads a different subset each time (overlapping cards), it is taken as settled after three reads in a row agree on the positions of the cards they share. A run that finds another idol's battle on screen (`data/road/current.json` names another idol; e.g. a run stopped mid-battle) retires it before going on. The console's Replays view replays any trace (Road trace replays).
**Memory sets in road-clear** (param `memsets`, default 1; `server/gk/agent/memform.py`). On a stage's first try
the setup is formed with the set the ranker picks (Memory sets, under Exam engine), not by ステージ総合力:

1. The idol's catalogue (`road/memories/<idol>.json`) is scraped first if it is missing (road-memories).
2. `tools/exam/memsets.py --idol --stage --jobs 4 --rollouts 128` runs as a subprocess (nice 10, 3–22 min on the
   loaded box: Race depth; `RANK_TIMEOUT` 90 min). Its result is cached as
   `road/memsets/<idol>-<stage>-<catalogue mtime>.json`, so tries and runs reuse it while its `rollouts` is
   `memsets.ROLLOUTS` (`memform.current`). A cache raced at another depth (the 32-rollout ones before 2026-12-10)
   is ranked again in place, and so is its `…-chosen.json`. The preview reads in `…-reads.json` are kept, because
   they do not depend on the depth.
3. Each `finalists` set and the ステージ総合力 top set (`baseline`) is formed in the picker by key (`form_set`).
   Every tile is found by its catalogue key (group + index under the picker's sort, as road-memories maps it) and
   checked: its power must equal the catalogue's, or its art must match the catalogue's thumb. As the last
   memory is selected, the preview gives the whole set's Vo/Da/Vi %, 体力 and stats. The reads are cached in
   `…-reads.json` as they come.
4. Those sets are played again with the read % (`--rerank` on a copy of the result whose `finalists` include the
   baseline, `--race-seeds 32 --race-z 99 --rollouts 128`, so every set gets 32 race games at the ranker's depth:
   up to about 20 min). `decide` orders them by race mean.
   The baseline stays first unless a set beats it under race: greedy alone misjudged 香名江's stage 24 (the
   baseline raced 390k against the greedy top's 326–344k). The order is cached in `…-chosen.json`.
   **Main-only and Sub-slot detection**: a Main whose plan has no other memory on the stage (月村手毬's アイヴイ, the only 好印象
   memory) makes the picker show 「このステージに編成可能な「…」のメモリーが複数枚ないため、メイン設定のみの編成になります」
   above OK instead of the Sub slot (`road.main_only`). OK (0.5, 0.847; `close_main_only`) closes the picker with the
   Main alone. When `form_set` meets the notice after a Main it raises `MainOnly`; `form_ranked` writes the plan as
   Main-only into the catalogue (`mark_main_only`: `answers.sub_groups[plan] = []` and the key in `main_only`), which
   changes its mtime, so the ranker runs again and enumerates only Main-only sets for that plan, and the run forms
   from the new order (up to 4 times). Likewise, if the picker closes back to `on_setup` after committing fewer Subs
   than the ranked set has (the stage has fewer Sub slots than assumed), `form_set` raises `SubSlots(subs)` and
   `form_ranked` records `subs_by_stage[stage] = subs` (`record_sub_slots`), invalidates the cache via the new mtime,
   and ranks again instead of falling back to ステージ総合力. road-memories records Main-only the same way when its own formations meet the notice
   (`form_top` returns None, and `subs_by_stage` is then left out, since the stage's Sub slot count is unknown).
   `form_deck`, `back_to_setup`, `open_setup` and `home()` all close the notice with OK; `home()` used to tap the
   picker's 「すべて閉じる」 (it collapses the groups, `close_button` now skips it) 24 times and fail.
5. The first set is formed and committed. The setup's memory powers are compared with the set's, and the run
   logs 「memory set #k: <key>: predicted mean …; read …%」. `r.road_memset` (key, rank, race/greedy mean,
   P(target), the % read) goes into the battle trace's first row as `memset`.

First live run (2026-12-09, 藤田ことね stage 24, about 3.5 min from the setup to the formed set with the ranking
cached): the finalists read 542–546% Vo, 2928–3281% Da and 1254–2007% Vi. Re-ranked under race, Main
世界一可愛い私#3 + #0, #4, #6 raced 194k against the ステージ総合力 top set's 115k. The battle scored 219,575 (1st);
the season best before was 196,938.

**Retries** (`next_set`): a set is played twice in a row; the second try explores other plays on the same deal (Fixed deals). After 2 misses on a set, the run moves among the sets the ranker cannot tell from its best (`equivalent_sets`). That is the ranker's own confidence: the mean utility (`memsets.utility`: P(target) first, then the mean) of its race finals, else its greedy ones, within `memsets.RACE_Z` (2.0, the z at which the ranker calls a race resolved) standard errors of the best's. The finals are stored sorted, so the test is Welch, not paired. Among them it orders by the stage's deal file (`deal_class`): first a known-good deal, where a try reached the set's predicted mean (best try first); then untried sets in the ranker's order; then a known-bad deal, where every try fell below. It takes the first set with fewer than 2 misses this run, and when all are spent they start again. On a max-score stage it does the same, since equivalent sets give up nothing. Only on a change does it take 編成して at the 「再挑戦確認」 dialog, else 同じ編成で. The ranker keeps every game's final score with each set (`finals` in its `greedy` and `race` stats, from
2026-12-10); a `-chosen.json` cached without them is re-ranked once from the cached reads (no taps, a few minutes),
so the doomed-stage check (Early retire) has them. Anything that fails
(the ranker, a key the picker does not show, a read) logs 「memory sets: …; forming by ステージ総合力 instead」,
empties the setup and falls back to `form_deck` and its rotation for the rest of the run on that stage.

A stage's 3 stars on the map are its best rank (3 = 1st). Errors inside a battle resume from whatever is on screen,
up to 6 times. Note a 3rd place is a pass (most stages need 3位以上) and unlocks the next stage, so a restarted run
goes on from there; use `stage` to go back.

**`road-scout`** (params `idols`: comma separated, blank for every unlocked one; `stage`: open that stage instead of
the current one; `master_check`) reads each idol's deck without playing: `read_road_list` scrolls the アイドルへの道
top to its head, reads every idol card (`road_cards`: name by `idol_name`, which takes OCR fragments such as 「麻央」;
the header's STAGE N is the highest stage cleared; 「N/81」 stars; 「STAGE -」 locked) and saves it as
`$GK_DATA/road/scout/list.json` (`{read, idols: {name: {cleared, stars, locked}}}`). Then for each unlocked idol:
`road_top` (the map's back chevron at (224,910), else home → コンテスト → アイドルへの道; a cut-off battle's
「再開」 dialog is answered リタイア) → `open_idol` → 挑戦する on the stage the map selected (the current one, cleared + 1)
→ the setup: memories formed by `form_deck` only when the slots are empty (as road-clear), `setup_numbers` reads the
multipliers, turn count, memory powers and おすすめ効果, and the frame is kept as `road/scout/<idol>-setup.png` → 挑戦する
→ `scout_battle` (what `play_battle` reads before its first play: `read_piles` with in-battle texts and customised cards,
`complete_items`, `read_schedule` for the multipliers, every turn's type and the events, `master_check` for the schedule
key) → `retire_battle` (menu (489,900) → リタイア → OK; free, lands on the map). One idol failing is logged and skipped.
Each idol's read is `road/scout/<idol>.json`: the stage config fields (`idol`, `stage`, `stamina`, `pass_rank`, `mults`,
`turns`, `events`, `items`, `item_names`, `deck`, `custom`, `rules`, `reference`) plus `piles`, `counts` (the pile header
counts: a deck shorter than their sum lost cards to the read), `texts` (each card's in-battle text), `progress` (its
list entry) and `setup` (`setup_numbers`, with the raw `texts`). `tools/exam/road_estimate.py` builds stage configs
for every stage from these (docs/research/road-idol-estimates.md).

**`road-memories`** (param `idol`, `subs`: also read each memory as a Sub, default 1; `server/gk/agent/memories.py`)
reads every memory the idol has off the stage setup's memory picker into `<data dir>/road/memories/<idol>.json`, the
memory catalogue that the offline set ranker reads (format and findings: docs/research/memory-catalogue.md). It opens
the idol's current stage setup (`open_idol` → 挑戦する; a picker left open is backed out of with «), empties it
(リセット → 「リセット確認」 決定), opens the picker on Main (編成 at (270, 655)) and taps すべて開く. Then:

1. **Map** (no taps): the list is walked from its top (wheel −40) down, 4 notches (160 px, 40 px a notch) at a time.
   Only the clear band y 432–695 is used (above it the 審査基準 bar, below it the すべて開く / メモリー検索 / sort pills).
   Each move is measured (`list_shift`: the vertical shift with the least mean difference between the two frames'
   bands), so every tile and header has a content y; the walk ends when a scroll no longer moves. Tiles are found
   by their power bar (`find_bars`: a 3–6 px strip of saturated pink/blue/orange 82 px under the tile top, darker
   rows right above and below; columns x 103/271/439, tile 160×92), group headers by their ∨/∧ pill
   (`find_headers`: flat grey 20–34 rows at x 475 and 505 on the dark background at x 525). One `ocr_regions` call
   per stop reads each header's title (205, y−34) and plan word (395, y−4), and each tile's ステージ総合力 from a tight
   crop of its number (x+82, top+52, 74×28, ×3; a wider crop took art in as digits). A tile belongs to the header
   above it and is keyed `<group>#<index>` in list order. A power above its predecessor's in a group is a misread:
   one digit too many drops the first (15604 → 5604), else null (`fix_powers`). The tile crops are the thumbs.
2. **As Main**: each tile in the band is tapped at (column, top + 30). The read waits until the upper panel
   (20, 24, 500×320) changes and holds still, and the orange selection bracket must be on that tile's corners. The
   panel: title (88, 25), the Vo/Da/Vi rows at y 57/101/146 (the value and its signed delta left of the % pill,
   which `pill_span` finds as the longest run of pale tinted columns; the pill is read on its own), 体力 at y 190,
   the 固定 items (y 163) and the other items (y 221) at x 49 + 53k, and the 6 cards at (53 + 68k, 300), size 63.
   Cards are named by `match_icon`: the P図鑑 catalogue's coarse + fine match restricted to cards of the memory's
   plan type (好調/集中 センス, 好印象/やる気 ロジック, 全力/強気/温存 アノマリー) plus フリー, and to the upgrade
   state the icon shows (`has_plus`: the red-orange + at the icon's right edge, mid height; P図鑑's own check
   looks at the top right, where memory icons carry other badges). Items use P図鑑's top-right + check. A 制限 or
   重複 tag is read per card in its own OCR region (one strip runs them together: 「重複重複重複」). The group
   names are then taken from the preview titles (larger type) by majority and the keys renamed. The panel of
   each read is kept as `road/memories/<idol>/preview/<key>.png`.
3. **As Sub** (per plan, in list order): リセット, commit the plan's first memory as Main (メイン決定), map the Sub 1
   list again (it holds only that plan's groups) and tap every other memory of the plan: the deltas, the set's %,
   体力's delta, the 重複/制限 tags on the Sub card row (148 + 68k, label at y 340) and whether the item row changed.
   The reference itself is read as a Sub under the plan's second memory.
4. **Leave**: リセット, then the setup is formed as `form_deck` would (`form_top`: the list's first memory as Main,
   then the first uncommitted memories of the Sub list until the picker closes, which counts the Sub slots).

About 1.5 s a memory as Main (0.5–0.8 s of it reading), 3–4.5 min an idol with the Sub passes.

**`road-memories-check`** (params `idol`, `keys`: memory keys, comma separated) checks the catalogue against the
battle: for each key it forms that memory alone as Main, starts the stage, reads the deck with road-scout's
`scout_battle` (所持スキルカード with in-battle texts and customised cards), retires (free) and compares. The deck
less the memory's cards is the idol's basic cards for that plan (`basics`); customised cards' records go into the
memory's `cards[].custom` (`customs.record_in_catalogue`); each check is kept in `checks` (deck, texts, `not_in_deck`, `left_over`). It forms the
setup again with `form_top` at the end.

Popups close with the round × found by its shape (`find_round_x`: a white disc with dark diagonals).
Offline tests: `server/tests/agent/test_road.py`.

### Battle timing

**Measuring.** [timing.py](../server/gk/agent/timing.py) keeps a clock on each run, `clock(r)`. The clock counts exclusive seconds per kind of wait:

- `ocr`: an `ocr_regions` call, or the read of a popup page.
- `scene`: waiting for perception's full-frame read (`Run.scene`).
- `sleep`: a fixed sleep. road.py sleeps only through `nap(r, s)`.
- `think`: search.
- `tap`: the 0.3 s ring delay in `Run.tap`.
- `other`: frame grabs, image work, the mirror and logging.

It also adds up inclusive phases: `settle` (`wait_ready`), `landed`, `statuses` and `choice`. `play_battle` logs one gk.road line per play, such as `timing T5 成長痛: total 7.12 think 2.01/1 ocr 1.20/6 … | settle 1.9 landed 1.1`. It logs one more line for the time before the battle and one for the battle setup.

[stage_time.py](../tools/agent/stage_time.py) reads the gk-actions journal (`tools/agent/stage_time.py --since -6h [--plays]`). For each battle it prints the phases and the seconds per play. It splits turn changes into those with a status read and those without. When a run has timing lines, it also prints their means.

**Before (2026-12-10).** These are 藤田ことね's stages 24 and 26, with remote OCR on the Mac helper. A stage took about 13–15 min.

| Phase | Seconds | What is in it |
|---|---|---|
| Navigation | 20–60 | Home → コンテスト → アイドルへの道 → idol → 挑戦する, or from the result back to the setup |
| Memory forming | 55 with a cached set, 290 on a stage's first try (each finalist is formed and read) | 10–18 s per slot: すべて開く, a walk over the whole picker list, a second walk from the top to the tile, 決定. Each screen of a walk is a scroll, a settle and one OCR, about 0.8 s |
| Setup events | 8–9 | 2 icons. Each is opened, read and closed |
| Battle setup | 70–82 | Loading, 所持スキルカード (9 pages), Pアイテム (up to 5 pages), the schedule (about 9 pages), the first status list |
| Play within a turn | 7–9 each, about 30 per battle | Settle (2 or more HUD reads 0.3 s apart, about 1 s), think 2 s, a full scene read for SELECT (about 0.5 s), two taps 0.7 s apart, `landed` (0.8 s and a HUD read, once or twice), then 1.2 s |
| Turn change with a status read | 19–20 each, 13–15 per battle | The game's turn-end and draw animations (about 5–7 s), `wait_ready` rounds (a HUD read, a scene read, 0.6 s), the status list (about 6.5 s), a second `wait_ready`, think |
| Turn change without a status read | 10.5–11 | The same without the list |

A HUD read is two `ocr_regions` calls in parallel. It takes 0.15–0.27 s. A full-frame read takes 0.35–0.6 s. The Mac's OCR is 0.17–0.38 s of that. The rest is PNG encoding and the tailnet.

The status list took 0.8 s to open. Then came six pages, each a read (about 0.45 s), a scroll and 0.5 s. Then it closed. The `to_end` stop almost never fired. The full-frame text around the popup (the HUD behind it) changes between pages, even at the foot of the list.

**Changes (2026-12-10).** Each change keeps the same reads and the same decisions.

1. **Popup pages are pipelined** (`read_popup_texts`). The OCR of a page runs while the list scrolls to the next page and settles. Each page is still grabbed 0.5 s after its scroll, as before, so the frames are the same. A page now costs the longer of the two, not their sum. With `to_end`, one extra scroll happens at the foot of the list, where it moves nothing. This saves about 0.45 s per page. That is about 2.2 s per status list, or about 30 s per battle with 13–15 reads. It also saves about 10 s of battle setup and about 1 s of setup events.
2. **The SELECT check reads the scene during the search.** Before it taps a card, `play_battle` takes a full read to find a card left selected. This read now starts with the search. The game waits for a play in the meantime, so the screen is the same. The search runs in helper processes, and the read runs in gk-perception and on the Mac, so the search keeps its CPU. This saves about 0.5 s per card play, or 8–15 s per battle.
3. **Choice races start with the tap** (`start_choice`). The race in `decide_choice` (the copy item, 保留) starts from the mirror before the play. The mirror does not change until the play has landed, so the race and its budget are the same. It now runs while the taps land (about 1.5–2.5 s). If the play does not land, the race is awaited and dropped before the next search. A search that finds the helpers busy runs alone and is weaker. This saves about 2 s per choice, or 5–10 s per battle on decks with the copy item.
4. **`wait_ready` polls an animation every 0.2 s.** This applies only when the round tapped nothing. After a tap it still waits 0.6 s. The settle rule still decides: two agreeing reads 0.3 s apart, or three loose ones. So the hand is seen sooner, but only once it has settled. This saves about 0.2 s per animation wait, or about 6 s per battle.
5. **The memory picker map stops at the wanted tile** (`map_list(until=…)`, `memform.keyed`). A tile's key (group and index) depends only on the headers above it and the tiles before it in its group. A walk from the top has mapped all of those by the screen that first shows the tile whole. So the map stops there, not at the foot of the list. The test walks synthetic lists and checks every key against a whole walk. This saves 3–5 s per slot, because the ranked sets mostly sit in the first group. That is about 15 s per formed set, and about 1 min on a stage's first try.

The expected total is 60–90 s off a 13–15 min stage. Of that, status lists give about 30 s, card plays 10–15 s, the battle setup about 10 s, animation polling about 6 s and choices 5–10 s. Memory forming gives about 15 s per formed set.

The offline checks are in [test_speed.py](../server/tests/agent/test_speed.py):

- Pipelined pages equal serial ones, and each is grabbed after the settle wait.
- The keys of an early-stopped map equal those of a whole walk.
- `decide_choice` uses the race started before the tap.
- The clock counts exclusive time.

**Not done, and why.**

- *Ending waits on a still frame.* This would replace the 1.2 s after a play, the 0.8 s in `landed` and the 0.8 s before the status popup. The battle screen is never still, so it cannot work. See docs/display.md, Battle frames never hold still.
- *Stopping the status list at its foot by comparing frames.* It would read fewer pages. A later page can add a status that the earlier pages misread, because `parse_statuses` keeps the first reading of each status and adds new ones. So the read could change.
- *OCR of the popup's crop instead of the full frame.* The recogniser detects differently on another canvas, so the read could change. This is not measured.
- *Skipping the second `wait_ready` at a turn change with no status read.* It would save about 1 s per turn. But its read comes about 1 s later. It can see a score or 元気 that the first read caught mid-animation, and the mirror syncs to it.
- *Less think time.* The run's `think` is unchanged.

**Second pass (2026-12-10).** Measured on 氷渡香名江's stage 25 with `stage_time.py --since -1h` (one battle, remote OCR). A play within a turn took 6.8 s median and a turn change 17 s with the status list or 11.7 s without. The timing lines split a play within a turn (`T18 シュプレヒコール+: total 4.24 sleep 3.00/4 ocr 1.20/6 think 0.03/2 | settle 1.07 landed 1.22`) into 3.0 s of fixed sleeps (0.7 between the two taps, 0.8 in `landed`, 1.2 after the play, 0.3 between settle reads), 1.2 s of OCR (three HUD reads), the search (2 s, or near 0 with one legal move) and the settle. A turn change adds the turn-end animation (5–10 s of `wait_ready` rounds), the status list (about 5 s) and a second settle.

*Change: search ahead* ([ahead.py](../server/gk/agent/ahead.py)). A search used to start only after the read that follows a play had settled. `Ahead` starts it earlier on a guess of that state, and the loop keeps the answer only when the state it then really builds is the same.

- After a play that leaves the turn open and drew nothing (`after_play_guess`), the guess is the mirror after the play: what the loop builds when the next read shows the mirror's own score, 体力, 元気 and the cards left, in their order (`ready_guess`: the score, the turn, `sync_hand`, a play asked for). The search then runs during the 1.2 s sleep and the next settle, about 2 s, so a hit leaves no think time. Only with `think` ≤ 3 s (`AHEAD_AFTER_PLAY`): a miss makes the loop wait for the rest of the search ahead, since it holds the search helpers.
- At a turn change on which fast mode reads the status list (`turn_change_guess`), the guess is the mirror after its turn end with the first read's 体力, 元気, score and hand: what the loop builds when the list shows only what the mirror holds and the second read equals the first. The search runs during the list (about 5 s). At a turn change without the list the second read comes about 1 s later, so a miss would make the loop wait; there it only logs whether the guess held (`ahead: T… the guess held/missed`), to decide later.
- *Why decisions do not change.* `ahead.search_key` is `speculate.decision_key` (every State slot the search reads, cards by identity) plus each pile in its order. An answer is used only when the key of the real state and the budget, target and objective equal those of the guess; otherwise it is dropped and the loop searches as before. So a used answer is a search of the very same input with the same settings, with its own fresh rng, as before. The guess is a copy whose multiplier lists are copied too: `stage.restage` changes them in place, and `State.copy` shares them. `take` waits for the search ahead to end before the loop's own search, so that search always has the helper pool (`search._HELPERS_LOCK`: a concurrent caller runs alone and weaker). The search ahead shares the CPU with the settle's HUD reads and the status list, as the loop's search shares it with the SELECT scene read; on remote OCR both are light. With local OCR the HUD and status reads run the recogniser inside gk-actions, beside the search ahead but not beside the loop's search, so a used answer would have had fewer rollouts than the loop's own: a different search. So no search ahead starts while gk-actions' reader is local (`road.ocr_remote`: no `GK_OCR_URL`, or within 60 s of a remote failure); the battle's end line then adds 「, N not started on local OCR」. Each search logs its rollouts (`ahead: T… searched now, N rollouts` / `searched ahead, used, N rollouts`), so used and fresh searches can be compared.
- *Expected.* In the last 30 traces, 38% of the plays within a turn were followed by a read equal to the mirror in score, 体力, 元気 and hand (118 of 311); in 237 the hand was as predicted (no draw), and the rest differed by the score (the mirror's score is off by 1–500 on about 4 plays in 10). So about 0.75 s per play within a turn, roughly 15 s a battle, plus 2 s on each status-list turn where the list changed nothing. The battle ends with 「searched ahead: N used, M dropped」, and stage_time prints it.
- The tests are in [test_ahead.py](../server/tests/agent/test_ahead.py): the guess equals the state the loop builds from an agreeing read (two cards of one name in the hand included); a read one point off misses; no guess after a draw or at the turn's end; an answer only for the same key and settings; `take` waits for a running search on a miss; and the guess does not share the multipliers.

*Change: the status list logs what it changed.* After each list the loop logs 「statuses T…: as the mirror」 or the fields it changed (`集中 12 → 14`). stage_time counts both. This is the data a rule for skipping more lists needs (below).

*Rejected, with the measurements.*

- *Event detection instead of fixed sleeps, and settling on a cheap crop.* Frames from `/api/frame.jpg` at 10 Hz through a stage 26 battle (2026-12-10) gave a new image every 0.5 s. The test took 21 windows where the game waited for a play (the 1.5 s before each 「T… hp」 step, while the search ran), 60 pairs of consecutive distinct images in all ([hud_still.py](../tools/agent/hud_still.py)). The largest grey-level change per pair was at least 11 (median 35) in the turn dial, 31 (74) in the multiplier, 64 (145) in the score row, 26 (92) in the 体力 digits, 155 (204) in the hand's label strip and 6 (22) on the SKIP button. Only the SKIP button stayed within JPEG noise (≤ 8), in 2 pairs of 60. (docs/display.md, Battle frames never hold still). No region ever repeats, so a crop cannot show that the game is ready, and two crops are never equal, so a crop cannot stand in for the second OCR read. The settle's two reads 0.3 s apart stay. Grabbing the second read's frame while the first is in OCR would space the reads closer and weaken the check.
- *Skipping the status list when the mirror is certain.* No rule can prove that the list would agree with the mirror. The list is the check on the engine's rules (a card or event the compiler read wrong), and on what a rule can't know: a random effect, an unparsed (未対応) event or item, a misplay. Each of these is already a reason to read in `status_check_due`, except the rule check, which is the every-4-turns read. Dropping a read the mirror would have failed changes the decision. The new log lines say how often a list changed the mirror and in which fields. With that, the periodic read can later be narrowed to the turns where an effect the list would correct actually fired.
- *Battle setup (49 s).* Its sleeps are the popups' 0.5 s after each scroll (about 26 pages: 所持スキルカード 9, Pアイテム up to 5, the schedule about 9, the first status list). The OCR of each page already runs during the next scroll. The sheets show the animated stage through their gaps, so no frame stands still to end a wait sooner. The CPU work in setup is small: `load_cards` 0.49 s, `compile_stage` 0.23 s cold and 0.06 s warm, `stage_rules` under 1 ms.
- *Before the battle (83 s).* Memory forming (32 s with a cached set) and setup events (14 s) were cut in the first pass. What is left is navigation taps and their scene reads.

**What to watch live.** 「searched ahead: N used, M dropped」 at each battle's end, and stage_time's per-play `think` (it should drop by about 0.75 s on average). There should be no new 「wait_ready gave up」 or 「never landed」 lines. On a miss, `think` should stay within about 0.3 s of the budget. The 「statuses T…」 lines show how often each kind of status read changed the mirror. The rollouts of used searches ahead should match those of `searched now` at the same budget; fewer would mean the search ahead lost CPU to the settle.

**Third pass (2026-12-10).** An ideas agent's report (PoC scripts, read-only) was checked against the code, against
the traces and against frames captured at 10 Hz from `/api/frame.jpg` through 葛城リーリヤ's stage 25 (2,247 distinct
frames; `tools/agent/live_signals.py` reruns the checks on any capture). The endpoint gives a new image every 0.5 s, so
it can show what a frame looks like but not how fast it changes.

*Change: select, check, play* (`select_card`, `lift_verdict`, `probe_xs`, `tooltip_box`). The first tap on a card only
selects it: the card lifts, SELECT shows under it and a white detail box opens above the hand (x 68–470, bottom at
y ≈ 607, its height following the card's text; the title is its first line). The second tap plays it. The live run
showed why the check pays: at T1 the tap meant for アイドル宣言+ (x ≈ 433) lifted ノートの端の決意 at x ≈ 107, the
second tap played it, and `which_landed` only noticed afterwards. Now the loop polls the frame (a few ms a grab)
after the first tap until `tooltip_box` finds the box, reads the title strip (80, top + 4, 345×40) in one OCR call and
compares it with the card meant (`lift_verdict`: the catalogue name it matches best; `wrong` only for a clear other
card, `unknown` for no read, no name, or a name only a + apart). On `ok` or `unknown` the second tap comes as
before; on `wrong` the stage tap deselects, and the other positions are tried, first where the hand read put the card
that lifted (the read swapped the two), then the other read positions and label strips by distance; the first that
reads as the card meant is played. If none does, nothing is played and the loop reads the hand again (twice in a
row at most; then it plays blind as before). The second tap still comes `TAP_GAP` = 0.7 s after the first, the old
wait, and the title read must land within `LIFT_WAIT` = 1.2 s or it is ignored, so the happy path is as fast as
before (the box shows and the remote read takes about 0.2–0.3 s). Each select tap is in the trace row's `lifts`, and
the 「the tap at x … lifted …」 steps are counted by stage_time. On the capture, `tooltip_box` found a box on 326
frames, every one a card's detail box (tops 362–444; 499–507 where the 「体力が不足しています」 toast crossed the box
and cut it short, which only costs that title read), and none on the other frames: the pile sheet's rows are white
but under 90 px tall. The title reads of the first 62 (the local recogniser on JPEG,
worse than live) all named the right card (「ノトの端の決意」 → ノートの端の決意, 「虹ドリマ」 → 虹色ドリーマ一). A
retry after a play that did not land also does both taps now: it starts by deselecting, so its single tap only
selected the card again (the 「did not land; again (1) (2) (3)」 runs in the journal).

*Change: the hand says which card played* (`which_landed(…, gone)`). Of the 25 in-turn misplays the traces logged
before this pass, 21 named a card that was still in the next hand while the card meant had left it, and only 2 agreed
with the hand: the score, 体力 and 元気 alone pick the wrong card when the mirror is a little off. Within a turn the
names that left the hand now decide: the card meant left, so it was played; otherwise only a card that left can be
the one played. At a turn change (63 of the logged misplays) the hand is new, and the old rule stands, unless the
title check confirmed the card, which skips `which_landed` altogether.

*Change: a tap that played nothing is taken back* (`played_nothing`). At T19 of the same run, その本、おもしろい？+
could not be played (the game showed 「体力が不足しています」; the HUD read 体力 20 where the game had 0). The tap only
selected it, the SELECT label changed the hand read, so `landed` took the play as landed, and `which_landed` put
叶えたい夢+ on the mirror 14 times in 2.5 min. Now `landed` does not count a read with SELECT in the hand row, and a
read in the same turn with the hand whole and unchanged and score, 体力 and 元気 as before the play takes the play
back off the mirror. A card that will not play then ends in 「never landed」 and SKIP, as designed.

*Change: a card the game refuses leaves the decision.* The code is `refused`, `drop_refused`, `refusal_reason`,
`read_refusal` and `MAX_REFUSED`. The case was 姫崎莉波 stage 16 T7 on 2026-12-10. The stage event was 「体力が20%以下の
場合、メンタルスキルカード使用不可(2ターン)」. OCR read it as 「…、M)メンタルスキルカード使用不可(2ター)」. `normalise` kept the
「M)」 icon read, so the rule was 未対応 and the mirror never banned mental cards. The status list showed
「スキルカード使用不可 2ターン」 as an unknown status. The search picked 私がスター (Mental), and the tap played nothing.
The mirror took the play back, and the same search picked the card again. This went on for 6 minutes, with one play
taking 61 s. The fixes:
- `normalise` drops 「M)」 and 「A)」 before メンタル and アクティブ, as it did 「(M)」 and 「(A)」. The event now parses
  as `If(stamina_pct <= 20, no_mental 2)`.
- The status list knows 「メンタルスキルカード使用不可」 and 「アクティブスキルカード使用不可」. They set the turns of
  `no_mental` and `no_active`. The game also shows a bare 「スキルカード使用不可」 without the kind. It only re-syncs
  the length of a ban the mirror already has.
- The loop keeps `refused`, a map from card to reason, for one decision. The decision key is the turn and the hand
  read. A tap that played nothing adds its card, and so does a play that never landed. On a retry tap, the loop
  reads the middle of the screen once. A game notice there refuses the card at once and becomes the reason.
  `refusal_reason` knows 「体力が不足しています」, 「使用できません」 and 条件 texts.
- Before the pick, `drop_refused` removes the refused cards from the search's root actions, `value` and `samples`.
  The rollouts below the root still model them. The log says 「refused by the game, searched without」 with each
  card and its reason. After 3 refusals in one decision (`MAX_REFUSED`), or 5 misses, the turn ends with SKIP.

*Change: the SKIP button's pixels say when to read* (`skip_shown`, `skip_changes`). While the button shows, its text
row (x 476–523, y 592–611, inside the white button) is the same in every frame: 75% white, 9% dark on every one of
55 frames where the OCR read SKIP, against at most 58% white (and the wrong dark share) on the 73 where it did not:
128 of 128 agree. The earlier stillness check (second pass) measured the HUD's SKIP read region, which takes in the
stage left of the button and the 体力 badge above it, hence its changes. The PoC's check (green pixels in the button)
fails on the plain button: that green is the 体力 badge SKIP shows only sometimes. The signal only decides when to
read, never what: `landed` reads as soon as the button goes (instead of after a fixed 0.8 s; once a read disagrees
with the pixels it goes back to 0.8 s), the 1.2 s after a play ends when the button is back, and in `wait_ready`,
when a read finds no SKIP, the full scene read waits until the button has stayed away 1 s (`SKIP_BACK`; 3 s,
`SKIP_ANIMATION`, after a scene read found nothing to answer), so most of an animation costs no reads. Three quick
reads in a row at most before a scene read. A popup (a confirm, a choice) is answered up to 1 s later than before;
those come on about 7% of plays each.

*Measured, kept: the second read at a turn change without the status list.* The settle rule compares the dial, the
hand and 体力, not the score or 元気, so the first settled read can still show them mid-count, and the mirror takes
the score, hand and turn type from the second. It stays; each turn change now logs 「second read T…: score a → b; …」
or 「as the first」 (gk.road), and stage_time counts them, which says how often it matters.

*Early retire* (`gk/agent/doom.py`). Retiring a road stage is free; a try that cannot reach its target only costs
time (up to 15 min). The estimate is the simulator's own: the ranker's games of the set before a try, the search's
rollouts during one. The engine under-predicts: over the traces with a read final, the real final was up to 1.60× the
search's p90 for the best play (香名江 stage 25, 619,709 against p90 388k at T14 of 18), and the ranker's mean up to
1.7× under. So a sample reaches the target when `FIDELITY` (1.75) times it does, P(reach) is the share that do, and
a try is doomed when P(reach) = 0: the best sample × 1.75 is still short, with at least 32 samples. Without the
allowance the rule would have retired that winning try at T14 (no rollout near 492k).

- Before a stage (road-clear with memory sets on and `retire` not 0; not on `MAX_SCORE_STAGES`): the target for the run's `rank` (`rank_target`: the stage file's
  results and master reference when there is one, else master data's rivals for the set's schedule) against every
  ranked set's race and greedy games. The step 「stage N: rank R needs T; #1: P(reach) … over n games, best …」 shows
  each set; when every set is doomed the run ends there (「…; not playing it」), as a spent try budget does. 香名江's
  stage 26 at rank 3 (target 211,544; the sets raced 71k mean, p90 98.7k; the two tries scored 127,958 and 125,015)
  would not have been played.
- During a battle (road-clear, param `retire`, default 1; never on `MAX_SCORE_STAGES`, where every point counts):
  after each search, when no rollout of any play reaches the target × 1/1.75, the step 「retire: T… no rollout of N
  reaches …」, a final mark with `result: "retire"`, then `retire_battle`. The try counts against the stage's budget,
  and a retire counts as a miss for the memory-set rotation; the run starts the next try from the map.

Not done: the linear rival-score predictor (the ideas agent's PoC 3a) for a missing target. Road stages always have
master data or a result read; without either there is no target and nothing is retired, since a wrong predicted
target would give up winnable tries.

*Rejected.*

- *The tooltip in place of the SELECT scene read before a tap.* That read already runs during the search, so a faster
  check saves nothing.
- *An earlier second tap once the title reads right.* The game may ignore a tap during the lift; a lost tap costs a
  4 s `landed` round. TAP_GAP stays 0.7 s until a live check shows the game takes an earlier one.
- *Dropping the second read at a turn change* (the ideas agent's fix 3): above.

**What to watch live (third pass).** stage_time's 「checks」 line: wrong lifts found and re-read, misplays followed
(should fall to the turn-change ones), retires. 「the tap played nothing」 steps (each is a card the mirror thought
playable and the game did not). Per-play `landed` should drop from about 1.2 s to about 0.5 s and `scene` per play
should fall. Retires: the 「retire: …」 step's turn and best final against the try's eventual result on later tries.

## Streaming

ffmpeg `x11grab` feeds the VAAPI encoder (`h264_vaapi` High, `hevc_vaapi` or `vp9_vaapi`; no B-frames, GOP = 4 s).

### One stream per viewer

Every `/ws/media` socket gets its own encoder, so a slow viewer never lowers anyone else's picture. One encode costs a few percent of a CPU core.

- The gateway numbers each socket and sends the game host `stream-open` with that id and the settings from `?s=`.
- A `{"settings"}` message becomes `stream-settings`. Closing the socket sends `stream-close`.
- Settings are `codec` (`h264`/`hevc`/`vp9`/`jpeg`), `fps`, `scale`, `bitrateKbps`, `jpegQuality` and `auto`, plus `audio` (bool, default false; see Audio below).
- Each browser keeps its own settings in localStorage under `gk.stream`. The Stream panel edits only this browser's stream.
- The game host closes every stream when the bus connects. The gateway then reopens one for each connected viewer.
- Stream id 0 is the game host's own snapshot stream behind `/api/frame.jpg`.
- `status.capture.streams` lists every open stream with its settings, effective settings, size, fps and kbps, and `audio` (on or off) and `audioKbps`. `status.capture.audio` is `{source, error}`: the pulse source and why the last audio encoder failed (null once packets flow). The Inspector shows the viewer count and its own stream.

Idle viewers are disconnected. The gateway closes a socket with code 4000 after 20 s without acks. The browser pauses itself after 60 s hidden or 15 min without input. A paused view shows a Reconnect button.

### Congestion

**Congestion comes from acks, not socket backpressure.** `tailscale serve` (the HTTPS URL) accepts data at loopback speed and buffers it. So the gateway never sees a slow link through it. Before acks, a 500 kbps viewer of a 1 Mbps stream fell behind by about 0.5 s every second.

The browser acks every frame. The gateway tracks the lag, which is how long the oldest unacked frame has been in flight.

- Over 0.5 s, it drops delta frames and waits for a keyframe.
- Keyframes are held back until the lag is under 1.5 s.

Every second the gateway sends the game host a `congestion` report per stream. It carries `id`, `drops`, `lagMs` (the worst lag in that second) and `goodputKbps` (bytes acked in that second).

### Adaptation

With `auto` on, each stream adapts to its own reports. It keeps frame rate and latency first and gives up picture quality to do it.

- New streams start at 1000 kbps or the setting, whichever is lower. They probe upward ×1.5 every 8 s until the link first pushes back.
- Only lag counts as pressure. Lag over 300 ms steps down, at most every 3 s.
- A step down sets the bitrate to 80% of the measured goodput, and never above 90% of the current bitrate. Without a goodput figure it takes ×0.7.
- At the 150 kbps floor, the picture shrinks to 75%, then 50% of the set size. Then the bitrate may fall to 80 kbps.
- After 10 s without pressure, it steps back up in reverse order. Bitrate rises ×1.3 per step up to the setting.
- JPEG steps its quality instead of the bitrate, then shrinks the picture the same way.
- Every change restarts the encoder, so the viewer gets a keyframe straight away.

Drops do not count as pressure. The gateway drops frames only once lag is high. The frames it skips while waiting for a keyframe are a consequence. Counting them made the bitrate fall step after step with no lag at all.

Measured with `slow_viewer.py` behind the HTTPS proxy, on the home screen:

| Link | Result |
|---|---|
| 400 kbps | settles near 200–240 kbps at full size. 30 fps, frame age mostly under 350 ms |
| 150 kbps | settles at 80–104 kbps and 50% size. 30 fps, frame age under 400 ms after the first 15 s |
| unthrottled, next to the 150 kbps viewer | 30 fps, 1–10 ms frame age. Probes up to the 2500 kbps setting in 16 s |

A link slower than the 1000 kbps start buffers a few seconds during the first 10–15 s. The Inspector's Adapted row shows the effective bitrate and any shrunk size.

### Audio

Viewers can hear the game. Sound is off by default, because browsers only start audio after a click; the speaker button in the stage's bottom-right corner turns it on for this viewer (tooltip "Sound"/"Mute"). A volume slider slides out to the button's left on hover, keyboard focus (Tab from the button, then arrows/Home/End) or a tap; on touch the first tap on a playing speaker only reveals it, and it hides 3 s after the last touch. Volume is applied in the browser only, through the player's GainNode (gain = slider², each change glides with a 15 ms time constant so dragging doesn't click); the server stream and bitrate never change, and 0 keeps the stream running silently. Moving the slider above 0 while muted turns sound on. The level is remembered per browser as `gk.sound.volume` (0–100, default 70). In the Inspector, Advanced → Sound shows received kbps and queued time including output latency. Audio buffer reports the target, refills and decoded chunks discarded to bound the queue, counted per player instance.

How the sound gets out ([display.md](display.md), Sound, has the findings):

```
gakumas.exe → winepipewire (DW-Proton's native PipeWire driver) → 2 Stream/Output/Audio nodes
  → WirePlumber links them to the default sink: gk-game (null sink, priority 2000)
  → per viewer with sound on: ffmpeg -f pulse -i gk-game.monitor → libopus 64 kbps, 20 ms, lowdelay → Ogg, one packet per page
  → game host → bus (kind 5, same stream id) → gateway → that viewer's /ws/media
  → browser: WebCodecs AudioDecoder → AudioBufferSourceNodes scheduled back to back
```

- The game host creates `gk-game` itself (`pw-cli create-node adapter … object.linger=true`) whenever an audio encoder starts and the sink is missing, so it survives game-host restarts and comes back after a PipeWire restart. It is the only sink on the reference box (the user has no access to `/dev/snd`), and its `priority.session` of 2000 beats any ALSA sink, so WirePlumber makes it the default.
- **One encoder per viewer, like the video.** Each stream with `audio` on runs its own ffmpeg (a pulse record stream on the monitor plus Opus). Audio has its own task, so turning sound on or off never restarts the video encoder. Nothing records while every viewer is muted. One encoder costs a few percent of a core (5.5% for a 64 kbps stereo encode of a noise source, generating the noise included).
- If the source is missing (no pipewire-pulse, no sink) the encoder exits, `capture.audio.error` says why, and it retries every 5 s while sound is on.
- **Same socket as the video.** Audio shares the viewer's acks and lag. The gateway sends Opus packets straight through while lag is under 0.5 s and drops them above it (late sound is worse than a gap); they never touch the video's keyframe wait. Acks for audio packets keep lag measured even if video stalls.
- **Linux scheduling.** The [optional dedicated-box rule](setup.md#proton-audio-under-load) matches the active `gk-game` node and requests a graph quantum of 1024 frames (21.3 ms at 48 kHz). A browser buffer cannot repair audio already lost upstream.
- **Playback.** [AudioPlayout](../web/src/lib/audioPlayout.ts) schedules decoded samples on the AudioContext clock, independent of capture timestamps and video. It starts 280 ms ahead. Below 12 ms of lead, it widens the target by 40 ms up to 400 ms, reserving room for late bursts by subtracting the previous average lead from the refill delay (minimum 160 ms). After 20 s of calm, the target falls 10 ms every 5 s down to 260 ms. A smoothed queue error outside ±30 ms adjusts speed by at most about 0.5%, rounded to whole output frames. Video still renders on decode.
- **Recovery.** A 4 ms fade protects the start and end of each continuous run. A contiguous successor cancels the pending end fade. A queue that would exceed 600 ms discards incoming chunks until it drains to target. The decoder separately resets at 30 pending packets, and a suspended context discards decoded output. Neither case adds to the decoded queue drop count.
- **Why this design.** Opus over the existing socket reuses the per-viewer stream, acks and close handling, needs no second connection, and costs ~64 kbps. WebCodecs' AudioDecoder handles Opus in Chromium browsers and Firefox; a browser without AudioDecoder gets a greyed-out speaker. MSE would add a media element buffer of hundreds of ms; raw PCM would be 1.5 Mbps. ffmpeg's pulse input was the only PipeWire capture available with the installed tools (no `pw-record`, no PipeWire input in ffmpeg).
- AudioDecoder exists only in secure contexts, like the WebCodecs video path: on plain `http://<ip>:7000` the speaker is greyed out ("Sound needs HTTPS"). Use the HTTPS URL.

On 2026-12-12 a loaded local viewer received 853 packets over 17.3 s (49.3/s, 73 kbps), p90 age 57 ms, maximum age 238.7 ms, maximum gap 241.5 ms and peak below −8 dB. A later 55 s trace contained 2,701 packets and a 351.7 ms maximum gap. Replaying the same trace with the final refill logic produced two refills and zero dropped chunks, with a 564 ms maximum queue. Replay models packet arrival only. See [setup](setup.md#proton-audio-under-load) for commands.

Before adaptive buffering, measured on 2026-12-09 with a 440 Hz test tone (`GK_AUDIO_SOURCE=lavfi:sine=…`) through a second gateway on :7010 and `tools/latency/audio.py host`: capture→arrival at a local viewer median 1.3 ms, p90 2.7 ms; packet gaps median 21 ms; the decoded file's level matched the source (−24.1 dB). In headless Chromium (`tools/web/audio-check.cjs`) the page scheduled 48 chunks/s at the source level and none after Mute; its queue sat at 110–150 ms ahead because headless Chromium's fake audio clock moves in ~70 ms steps, which reads as underruns. A real browser's clock advances every 2.7 ms.

Checks:

- `server/.venv/bin/python tools/latency/audio.py viewer ws://127.0.0.1:7000/ws/media 10 /tmp/game.opus` joins as a viewer with sound on, prints packet rate, age and gaps, and writes what it heard. `ffmpeg -i /tmp/game.opus -af volumedetect -f null -` tells sound from silence.
- `node tools/web/audio-check.cjs [url] [seconds]` clicks Sound in headless Chromium and prints chunks per second, level and how far ahead they are scheduled, then that Mute stops them.
- `tools/latency/audio.py host` is a capture-only game host for a test gateway (`GK_PORT=7010`), so the pipeline can be tried without restarting `gk-gamehost`.

### Decoding

In the browser, the WebCodecs renderer counts frames inside the decoder. Over 6 frames, it drops the decoder and restarts from the next keyframe. VP9 asks for software decoding (`hardwareAcceleration: "prefer-software"`). The Advanced panel shows the backlog and reset count. The HUD's ms figure is capture to drawn on screen (arrival time on the MSE path).

Browsers decode with WebCodecs in a secure context (https or localhost). Otherwise they use MSE through jmuxer. jmuxer only creates its SourceBuffer if the MediaSource is already open at the first frame. So the client holds frames from the last keyframe until `onReady`.

On screens below 1024 px wide, the Inspector moves into a sheet opened from the panel button in the bottom panel's tab strip.

## Latency

Each choice below removes a measured delay. Keep them when changing the pipeline.

| Stage | Choice | Measured effect |
|---|---|---|
| Encoder | `-async_depth 1 -low_power 1` (VDENC) | capture→packet 46 ms → 3–13 ms median |
| Framing | ffmpeg writes FLV for H.264 and HEVC (enhanced FLV `hvc1` tags), and IVF for VP9. The game host reads each length-prefixed frame. H.264/HEVC are rewritten to Annex B, with parameter sets on every keyframe | Each frame leaves as soon as it is encoded. Raw Annex B split at AUD held every frame until the next one began (+1 frame) |
| Websockets | `compression=None` on the bus and `ws_per_message_deflate=False` in uvicorn | No CPU spent deflating H.264 that cannot shrink |
| Input | The bus loop puts input on a queue drained by one `xtest` thread. Control messages run as their own tasks | rpc→X pointer moved: median 5.3 → 0.8 ms, p90 16.8 → 1.1 ms |
| MSE | jmuxer `flushingTime: 0`. A 100 ms loop sets `playbackRate` to 1.15 or 1.5 when behind, and jumps when over 0.5 s behind | Playback sits about one frame (30–55 ms) behind the newest data |
| Browser | Use the HTTPS URL (`tailscale serve`, see [setup.md](setup.md) §6) so WebCodecs is used | Frames are drawn on decode, without a video element buffer |

Hardware codecs on the Iris Xe (RPL-U, iHD driver, from `vainfo`):

- Encode: H.264, HEVC (8/10-bit, also 4:4:4 and screen-content coding), VP9 (low-power mode only) and MPEG-2.
- Decode only: AV1. `av1_vaapi` exists in ffmpeg but produces no packets.
- No hardware JPEG encode. JPEG mode uses ffmpeg's CPU `mjpeg`.
- Capture→packet median with `-async_depth 1 -low_power 1` on the game window: H.264 6.7 ms, HEVC 7.5 ms, VP9 10.6 ms.

Picture quality at 1 Mbps on an animated screen (the gacha page), full 540×960, scored against a lossless capture. Run `tools/latency/quality.sh [kbps] [seconds]` to repeat it:

| Codec | VMAF | SSIM |
|---|---|---|
| H.264 Constrained Baseline (the old setting) | 56.2 | 0.855 |
| H.264 High, no B-frames (the H.264 setting now) | 63.9 | 0.873 |
| HEVC Main | 67.3 | 0.885 |
| VP9 profile 0 | 75.0 | 0.882 |

Encoding at 75% or 50% size and upscaling scored lower than full size for every codec at 1 Mbps.

Codec choice is per viewer, in the Stream panel:

- **H.264** is the default. Every browser decodes it, over WebCodecs or, on plain http, MSE through jmuxer.
- **VP9** gives the best picture on a slow link (tailnet over Wi-Fi manages about 1 Mbps). It needs WebCodecs, so open the HTTPS URL.
- **HEVC** needs WebCodecs and a browser with HEVC decoding: Safari, or Chrome/Edge on a device with hardware HEVC decode. Linux Chromium without it reports "HEVC unsupported here".
- The Stream panel greys out codecs this browser cannot decode (`VideoDecoder.isConfigSupported`). A stored setting the browser cannot decode shows "VP9 needs HTTPS" or "HEVC unsupported here" over the live view.
- The client derives the WebCodecs codec string from the stream: `avc1.PPCCLL` from the H.264 SPS, `hev1.…` from the HEVC SPS profile_tier_level, and a fixed `vp09.00.31.08`.

Capture runs at 30 fps by default. At 60 fps a new game frame waits half as long to be grabbed (about 8 ms instead of 16 ms on average). That costs about 0.3 instead of 0.2 CPU cores and twice the bytes. Change it in the Stream panel.

The measurement scripts are in `tools/latency/`. `slow_viewer.py <kbps> <seconds> ack|noack <tailscale-ip>` plays a viewer on a slow link behind the HTTPS proxy and prints frame age. `encoder.py` reports capture→packet latency. `input.py` reports rpc→X pointer latency. `distinct.sh [seconds]` counts distinct game frames straight from the display. Extra encoder flags go after `encoder.py`, e.g. `encoder.py -async_depth 1 -low_power 1`.
