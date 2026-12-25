# Wave 44A: `初` Legend Midterm Score Gap Investigation

## 1. Goal

Determine why our **定期公演『初』 レジェンド** Midterm Exam scores sit around `29k–53k` on `白線` (`ロジック 好印象`), `28k–77k` on `Agitato` (`センス`), and `~23k` in `produce_sim` on `Ume` (`ロジック やる気`) compared to human Legend runs hitting `80k–90k+`; verify the exact Midterm score → reward / `評価値` mechanics; audit `sim.rs` / `pick.rs` / `gk-exam` for mispricing; and rank concrete, CRN-testable hypotheses for Wave 44B+.

## 2. Commit SHA

Docs-only investigation report (local commit in worktree).

## 3. Key Findings

### 3.1 Exact `初` Legend Midterm Score → Stat / `評価値` Mechanics

Verified from [rating.rs](../../crates/gk-produce/src/rating.rs), [state.rs](../../crates/gk-exam/src/state.rs), [sim.rs](../../crates/gk-produce/src/sim.rs), and `/media/gakumas/data/master/produce_hajime_legend.json`:

1. **Post-Midterm Stat Bonus is Rank-Only (NOT Score-Scaled):**
   - `midterm_rank_stat_bonus`: **1st `+80`**, **2nd `+40`**, **3rd `+20`** to each of Vo/Da/Vi (`+240 / +120 / +60` base stats = **`+504 / +252 / +126 評価値`** at `×2.1`, plus growth-rate & `AuditionEnd` triggers). 4th+ fails the run (`0.22 × score`).
   - Unlike NIA auditions, there is **no** score-scaled stat or P-point conversion in `初` Legend Midterm.
2. **Direct Midterm Score → `評価値` Curve (`midterm_eval_legend`) Has a Sharp Knee at `30,000 Pt`:**

| Score Band | Slope (`評価値 / Pt`) | `midterm_eval` at Upper Bound | Marginal Gain vs `30,000 Pt` |
|---|---|---|---|
| `0 – 10,000` | `0.11` | `1,100` | `-1,300` |
| `10,000 – 20,000` | `0.08` | `1,900` | `-500` |
| `20,000 – 30,000` | `0.05` | `2,400` | `0` |
| `30,000 – 40,000` | `0.008` | `2,480` | **`+80`** |
| `40,000 – 50,000` | `0.003` | `2,510` | **`+110`** |
| `50,000 – 60,000` | `0.002` | `2,530` | **`+130`** |
| `60,000 – 200,000` | `0.001` | `2,670` | **`+150` @ 80k / `+160` @ 90k / `+190` @ 120k** |
| `> 200,000` | `0.0` | `2,670` (cap) | `+270` |

- **Strategic takeaway:** Pushing a 1st-place Midterm from **`30k → 90k`** is worth **only `+160 評価値`** (`35.7k → 90k` is `+115`; `76.8k → 90k` is `+14`). By contrast, slipping from **1st (`30k`) to 2nd (`20k–25k`)** loses **`-502 to -752 評価値`** (`-252` rank stat bonus + `-250` to `-500` on the steep `<30k` curve).
- **Simulator / Picker Modeling Audit:**
  - `ScoreCurve::legend_midterm_for_rivals` ([state.rs](../../crates/gk-exam/src/state.rs)) accurately models the piecewise curve, pass continuation (`+4,000`), and 1st/2nd/3rd stat-bonus cliffs (`+504 / +252 / +126`).
  - **Opposite Drink-Pricing Bug Found:** `battle_utility_for_exam` ([pick.rs:3223-3228](../../crates/gk-produce/src/pick.rs#L3223-L3228)) hardcodes **`drink_weight: 0.0`** and **`hp_weight: 0.0`** for Midterm. We are **not** hoarding drinks in Midterm — we are **burning 100% of our drinks** (`3/3` in every live trace, `0.00` left in all 60 `produce_sim` runs) even when 1st place is already guaranteed without them, starving W18 Final (where `300k–600k` slope is `0.015–0.008`, `8×–15×` steeper than Midterm above `60k`) and ignoring zero-recovery stamina carry into W11 ([sim.rs:4537](../../crates/gk-produce/src/sim.rs#L4537)).

### 3.2 Live Trace & `produce_sim` Breakdown

#### Live Midterm Traces (12-deal searched `gk-exam` A/B, `r=16`, `workers=4`)

All three live traces entered W10 with `drink_weight=0.0`, `hp_weight=0.0`, and spent **3/3 drinks** (mostly on Turn 1):

| Live Trace | Live Pt (Rank) | W10 `Σ mult` / Deck (`基本`) / W9 Custom | `live_util (dw=0)` | `pure_max (dw=0)` | `no_drinks (pure_max)` | `live_util (dw=200)` |
|---|---|---|---|---|---|---|
| **Run #10 Agitato** (`1798076865`) | `76,761` (#1) | `155.6` / 19 (`4 基本`) / `エキサイト+`, `シュプレヒコール+` | `76,788` (`100%` #1, `0.00` left, `3040.2` Ev) | **`89,007`** (`100%` #1, **`+12,219 Pt`**, `3061.4` Ev) | `55,910` (`100%` #1, `3005.9` Ev, `-34.3`) | `48,923` (`100%` #1, **`2.00` drk saved**, `2994.1` Ev, `-46.1`) |
| **Run #11 白線** (`1798093110`) | `28,997` (#1) | `143.0` / 18 (`6 基本`) / `オトメゴコロ+`, `止められない想い+` | `30,131` (`91.7%` #1, `0.00` left, `2838.2` Ev) | `29,732` (`91.7%` #1, `2813.9` Ev) | `25,149` (`66.7%` #1, `2546.3` Ev, `-291.9`) | `27,470` (**`100%` #1**, **`2.58` drk saved**, `2752.2` Ev, `-86.0`) |
| **Run #12 白線** (`1798185865`) | `35,704` (#1) | `139.9` / 18 (`5 基本`) / `オトメゴコロ+`, `本番前夜+` | `33,098` (`91.7%` #1, `0.00` left, `2892.2` Ev) | `33,293` (`91.7%` #1, `2900.2` Ev) | `27,083` (`75.0%` #1, `2672.2` Ev, `-220.0`) | `32,905` (`91.7%` #1, **`1.83` drk saved**, `2871.1` Ev, `-21.1`) |

- **Two distinct regimes revealed:**
  1. **On strong `Agitato` decks (Run #10):** The deck already has an `89k` mean (`124k` max) ceiling! `live_util` lost **`-12,219 Pt`** and **`-21.2` Mid Eval** vs `pure_max` because the flat `0.001/Pt` slope above `60k` collapses `r=16` search signal; meanwhile `dw=200` kept `100%` 1st place while saving **2.00 Final-grade drinks** (`初星ホエイプロテイン` / `厳選初星マキアート`) for only `-46.1` Mid Eval.
  2. **On `白線` (Runs #11 & #12):** `pure_max` (`29.7k` / `33.3k`) matches `live_util` (`30.1k` / `33.1k`) — the score is **strictly deck-capped**, not search-capped. Across the last 9 live `白線` Midterms, **5/9 (`56%`) placed 2nd** (`19.6k–25.7k`). Both Run #11 and Run #12 hit `好印象=136–154` by T5–T8 but had **5–6 `基本` cards** and **zero** top conversion/extra-turn cards (`輝くキミへ+`, `200%スマイル+`, `トキメキ+`, `私がスター`).

#### `produce_sim` 20-Seed Midterm Diagnostics (`deals=4`, `exam_rollouts=16`, no rental, `seed=42`)

| Idol / Loadout | Mid Mean / Med / p90 / Max | Mid Ranks (#1 / #2 / #3 / Fail) | W10 Stats / `Σ mult` | W10 Deck (`基本`) | Mid Drinks (`start → left`) | W18 Final Drinks Start |
|---|---|---|---|---|---|---|
| `Agitato` (`loadout_agitato.json`) | `44,477` / `45,965` / `77,869` / `78,394` | `85%` / `0%` / `10%` / `5%` | `[285, 641, 971]` / `149.6` | `19.2` (`5.4`) | `2.30 → 0.00` | `2.21` |
| `白線` (`loadout_hakusen.json`) | `42,520` / `39,956` / `78,192` / `81,019` | `80%` / `20%` / `0%` / `0%` | `[297, 544, 1004]` / `151.5` | `19.0` (`5.7`) | `2.55 → 0.00` | `2.70` |
| `Ume` (`loadout_ume_riceball.json`) | `23,021` / `19,644` / `49,616` / `50,352` | **`35%`** / `40%` / `25%` / `0%` | `[456, 811, 405]` / `140.5` | `19.6` (`5.8`) | `2.40 → 0.00` | **`1.85`** |

- Top `produce_sim` `白線` Midterms (`78,192` and `81,019`) succeeded because they drafted `輝くキミへ+`/`200%スマイル+`/`トキメキ+`/`みんな大好き+` + `私がスター` before W10.
- `Ume` (`ロジック やる気`) misses 1st place in **65%** of runs (`23.0k` mean) AND enters W18 Final with only **`1.85` drinks** because Midterm empties the bag (`0.00` left).

### 3.3 Why Human `初` Legend Runs Hit `80k–90k` (Counterfactual Decomposition)

Memory inventory audit (`/media/gakumas/data/inventory/memories.json`, 187 memories: `55` `ProduceStart`, `132` `EndAuditionMid`) confirms SSR memories are **always** `EndAuditionMid` in 学マス; all three loadouts carry 3 post-midterm SSRs + 1 `ProduceStart` SR. Humans reach `80k–90k` through multiplicative stacking of pre-Midterm finisher density, thinner decks, and higher W10 stats.

8-deal `gk-exam` counterfactual decomposition on Run #12 `白線` (pure max score, `r=16`, without Challenge `%` boost):

| Counterfactual Variant on Run #12 `白線` | Mean Pt | Median Pt | Max Pt | Multiplier vs Baseline |
|---|---|---|---|---|
| Baseline (`18` cards, `5 基本`, `1` pre-mid SR) | `28,397` | `28,200` | `31,279` | `1.00×` |
| Thin 4 `基本` (`18 → 14` cards) | `34,151` | `34,676` | `36,875` | `1.20×` (`+20.3%`) |
| Higher W10 stats (`×1.35` mults, e.g. 2× SP + high-LB supports) | `38,509` | `38,093` | `41,134` | `1.36×` (`+35.6%`) |
| `+2` pre-midterm finishers (`輝くキミへ+`, `みんな大好き+`) | `43,352` | `43,857` | `52,626` | `1.53×` (`+52.7%`) |
| `+4` pre-midterm SSR/SRs (`輝くキミへ+`, `みんな大好き+`, `200%スマイル+`, `私がスター`) | `58,452` | `55,514` | `65,020` | `2.06×` (`+105.8%`) |
| **Combined (`+4` pre-mid + thin + `×1.35` stats)** | **`87,502`** | **`87,706`** | **`99,113`** | **`3.08×`** |

## 4. Verification

- Verified `python3 tools/check_policy_tags.py` (`79 policy IDs match the decision policy`).
- Verified `git diff --check` clean; zero `:7000` contact, zero game input, zero writes to `/media/gakumas/data/`.

## 5. Ranked Hypotheses for Wave 44B+ CRN Experiments

Ranked by expected **full-run `評価値` ROI** (not vanity Midterm Pt):

1. **H1 — Final-Aware Midterm Drink Reserve (`drink_reserve` in W10 Midterm instead of `drink_weight = 0.0`)**
   - *Expected ROI:* **`+100 to +250 評価値`** (highest ROI across all 3 idols).
   - *Mechanism:* Price W10 held drinks by their W18 Final carry value (`drink_reserve` with `exam_kind="final"`, `offer_weeks=[12, 14, 16]`). Midterm only drinks when needed to secure 1st place / clear the steep `<30k` knee, carrying `1.8–2.5` Final-grade drinks into W11–W18 (where `dw=200` already proved `100%` #1 on Agitato & Run #11 `白線` for only `-21` to `-86` Mid Eval).
2. **H2 — Eliminate `<30k` / 2nd-Place Midterm Tail on `Ume` (`65%` miss) and `白線` (`20%` sim / `56%` live miss)**
   - *Expected ROI:* **`+150 to +300 評価値` on `Ume`**, **`+80 to +150 評価値` on `白線`**.
   - *Mechanism:* Audit W1–W8 card/consult/delete picks and W9 `特別指導` on Logic (`やる気` & `好印象`) so W10 reliably brings conversion finishers and fewer `基本` cards (`5.7–5.8 → <=4`), capturing the `+500–830` Eval cliff from 2nd → 1st (`>=30k`) while also strengthening W18 Final.
3. **H3 — Non-Zero Midterm `hp_weight` (`marginal_hp_eval(w=11)`)**
   - *Expected ROI:* **`+30 to +80 評価値`**.
   - *Mechanism:* Because W10→W11 has zero HP recovery, pricing surviving HP in Midterm avoids gratuitous Turn 8–10 stamina burn once 1st place is locked, reducing W11–W12 `休む` turns.
4. **H4 — Fix `r=16` Flat-Curve Signal Collapse Above `30k` in Midterm `ScoreCurve`**
   - *Expected ROI:* **`+15 to +40 評価値`** (`+10k–12k` Midterm Pt on strong Sense decks).
   - *Mechanism:* Pair H1 with a tiny score tie-breaker or higher-precision rollout tie-breaking above `30k` so strong decks (`Agitato`) recover the `-12.2k Pt` / `-21.2` Eval gap vs `pure_max` without wasting drinks.
5. **H5 — Pre-Midterm (`ProduceStart`) Memory vs `EndAuditionMid` SSR Slot Tradeoff (Logic Only)**
   - *Expected ROI:* **`+0 to +60 評価値`** (lower priority; high risk of W18 Final regression).
   - *Mechanism:* Only worth testing on `Ume` / `白線` where 2nd-place Midterm rate is high; trading an `EndAuditionMid` SSR for a 2nd `ProduceStart` SR is net-negative whenever 1st place is already secure.
