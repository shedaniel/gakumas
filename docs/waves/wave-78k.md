# Wave 78K — Multi-Idol 64-Seed Loadout & Rental CRN Study

## 1. Goal

Run a rigorous two-stage Common Random Numbers (CRN) loadout and rental study across the four non-Hakusen live produce loadouts (`loadout_kotone_garakuta.json`, `loadout_kotone_sekaiichi.json`, `loadout_agitato.json`, `loadout_metamorphose.json`) following the Research 78K-Prep audit spec, evaluating every candidate strictly against the Wave 78K promotion gate on 64 fresh held-out seeds at advisor budget without modifying `/media/gakumas/data/produce/loadout_*.json` directly.

## 2. Commit SHA

Report commit (`tools/loadout_crn_study.py`, `docs/waves/wave-78k.md`, `docs/waves/README.md`, `docs/setup.md`, `docs/architecture.md`; live `/media/gakumas/data/produce/loadout_*.json` untouched).

## 3. Protocol, Inputs & Promotion Gate

- **Driver:** `tools/loadout_crn_study.py` (resumable two-stage CRN harness with `loadout.rs`-parity support/memory plan inference).
- **Simulator binary:** `/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim` (mtime `2026-12-30 17:56:35 +0900`), invoked with `nice -n 10 --workers 4`.
- **Inventory snapshot:** `memories.json` SHA-256 `c4501a68ae750118`, `supports.json` SHA-256 `19a5f9d4cd1e52b3`, masterdata `/media/gakumas/data/master`, rules `server/gk/exam/rules`.
- **Stage 1 (Fast Screen, 55 arms):** `--seed 78100000 --runs 16 --deals 2 --exam-rollouts 24 --lesson-rollouts 8`. Independent single-factor screens for supports, memories (including synthetic `2027-01-01 私がスター` `idx=9901`), and LB4 rentals (`:60:4`).
- **Stage 1 → Stage 2 advancement rule:** Advance the top arm per factor (`sup`, `mem`, `rent`) with Stage 1 paired `Δ Eval >= +150.0` (matching the promotion gate threshold), plus `*_COMBO_LIVE` (verified live rentals `0079`/`0100` for Logic, `0093`/`0113` for Sense + scraped `memories.json`) and `*_COMBO` (unrestricted masterdata LB4 rental) whenever distinct from single-factor arms (`20` total Stage 2 arms).
- **Stage 2 (Held-Out Advisor Confirmation, 20 arms):** `--seed 78110000 --runs 64 --deals 4 --exam-rollouts 64 --lesson-rollouts 16` (strictly disjoint seeds `78110000..78110063`).
- **Wave 78K Promotion Gate (all 5 checks required on Stage 2):**
  1. Paired `Δ Eval >= +150.0`
  2. One-sided 95% lower bound `LCB95 = Δ - 1.645 * SE > 0`
  3. Win rate `>= 55.0%` (ties excluded)
  4. Final pass count regression `<= 2/64` (`Δ Final >= -2`)
  5. `p10` Eval regression `<= 300` (`Δ p10 >= -300`)

## 4. Executive Summary & Verdicts (Stage 2, 64 Held-Out Seeds)

| Priority | Idol (`loadout_*.json`) | Baseline Mean (Final / SS+ / SSS / p10) | Best Stage 2 Arm | Paired `Δ ± SE` (`t`, `LCB95`) | WR (W–L–T) | Final / SS+ / SSS / p10 | Gate | Live Verdict |
|---|---|---|---|---|---|---|---|---|
| 1 | `藤田ことね【ガラクタロード】` (`loadout_kotone_garakuta.json`) | `14,676.8 ± 291.1` (`56.2%` / `7.8%` / `1.6%` / `11,990`) | **`G_SUP3`** (`0092→0017`, `0025→0110`) | **`+808.0 ± 364.0`** (`t=+2.22`, `+209.2`) | **`62.5%`** (`40-24-0`) | `56.2%` / **`20.3%`** / **`9.4%`** / `11,709` | **PASS (5/5)** | **PROMOTE `G_SUP3`** (immediately live-deployable) |
| 2 | `藤田ことね【世界一可愛い私】` (`loadout_kotone_sekaiichi.json`) | **`16,531.4 ± 244.0`** (`90.6%` / `20.3%` / `0.0%` / `14,926`) | `S_MEM4B` (best challenger) | `-231.6 ± 210.3` (`t=-1.10`, `-577.6`) | `37.5%` (`24-40-0`) | `75.0%` / `21.9%` / `3.1%` / `14,072` | **FAIL (0/5)** | **KEEP BASELINE `S0`** |
| 3 | `葛城リーリヤ【Agitato】` (`loadout_agitato.json`) | **`17,859.9 ± 323.2`** (`93.8%` / `46.9%` / `18.8%` / `15,082`) | `A_MEM4` (best challenger) | `+87.1 ± 377.3` (`t=+0.23`, `-533.5`) | `46.9%` (`30-34-0`) | `89.1%` / `46.9%` / `26.6%` / `14,707` | **FAIL (0/5)** | **KEEP BASELINE `A0`** |
| 4 | `氷渡香名江【メタモルフォーゼ】` (`loadout_metamorphose.json`) | `17,278.2 ± 233.8` (`87.5%` / `35.9%` / `6.2%` / `14,733`) | **`M_MEM4`** (`148→180` `ファンサ` Start) | **`+482.8 ± 246.8`** (`t=+1.96`, `+76.8`) | **`56.2%`** (`36-28-0`) | **`93.8%`** / **`46.9%`** / **`12.5%`** / **`15,593`** | **PASS (5/5)** | **PROMOTE `M_MEM4`** (immediately live-deployable) |

### Key Cross-Idol Findings

1. **Two immediate, zero-prerequisite live promotions:** Both `G_SUP3` (`+808.0` Eval, `2.6×` SS+, `6.0×` SSS on Garakuta) and `M_MEM4` (`+482.8` Eval, `+4/64` Final pass, `+860` p10, `2.0×` SSS on Metamorphose) pass all 5 Stage 2 gate criteria using only already-owned supports (`supports.json`), already-scraped memories (`memories.json`), and currently verified live rentals (`0079:60:4` and `0093:60:4`). Neither requires `scrape-inventory` or `follow-friends`.
2. **Factor isolation prevented combo regressions on all four idols:** In every idol, at least one Stage 1 16-seed positive arm (`G_MEM2`, `G_RENT_0105`, `S_SUP3`, `S_MEM4B`, `A_MEM4`, `A_RENT_0113`, `M_SUP3`, `M_RENT_0031`) failed 64-seed advisor-budget confirmation. Running single-factor Stage 2 arms alongside `*_COMBO_LIVE` and `*_COMBO` isolated the true winners (`G_SUP3` and `M_MEM4`) instead of letting false-positive factors drag down the combos (`G_COMBO_LIVE` `+291.9` FAIL, `M_COMBO_LIVE` `-206.0` FAIL).
3. **Why `0017` + `0110` succeeded on Garakuta (`+808.0`) while `0017` + `0003` failed on Sekaiichi (`-244.2`):** On Garakuta (`やる気`), `s_card-3-0092` (`好印象` item) was off-archetype and replacing `0092→0017` (LB2 Lv50, `Da+7.5%`, `P+40`, `+1 play` on Da turn) + `0025→0110` (LB4 Lv45, `Vi+55`, `Vi SP+14%`, `75%` event bonus) preserved SP lesson access while fixing the `4 Vi / 1 Da` imbalance (`→ 3 Vi / 3 Da`). On Sekaiichi (`好印象`), replacing both `0026` (`SP+21%`) and `0025` (`SP+21%`) with `0017` (`0%` SP) and `0003` (`0%` SP) stripped `42%` SP rate and degraded `Final pass` (`58/64 → 53/64`).
4. **Why `M_MEM4` (`148→180`) dominated Metamorphose (`+482.8`, `+4/64` Final, `+860` p10):** `M0` had `0/4` `ProduceStart` memories (`14.7%` total growth). Replacing the weakest `EndAuditionMid` slot (`idx=148` `アイドル宣言`, `3.5%` growth) with `idx=180` (`ファンサ`, `ProduceStart`, `7.7%` growth `Vo 2.1/Da 2.8/Vi 2.8` + `Vo SP stam-2 70%`) gave Metamorphose a W1 active card and raised total memory growth to `18.9%` without losing any support SP rate (`M_SUP3` swapped `0111`/`0007` and lost `-655.0`, `t=-2.26`).
5. **Post-`12-30` synthetic memory (`2027-01-01 私がスター`) lost in Stage 1:** On Garakuta (`G_MEM3` `-158.4`, `G_MEM3_80` `+275.4`) and Sekaiichi (`S_MEM3` `+16.1`), the synthetic memory trailed existing `memories.json` arms (`G_MEM2` `+932.3`, `S_MEM4B` `+772.6`), so no inventory re-scrape is needed to deploy Wave 78K winners.
6. **Verified live rentals held across all four idols:** Neither `0105` (`-673.6`, `t=-1.93` on Garakuta) nor `0031` (`-292.9`, `t=-0.98` on Metamorphose) beat live `0079` / `0093` on 64 held-out seeds; on Agitato, live `0113` (`+74.7 ± 449.6`, `WR 46.9%`, `Final 55/64` vs `60/64`) raised SSS ceiling (`26.6%` vs `18.8%`) at the cost of `-5/64` Final pass and `-789` p10, failing the gate.

---

## 5. Detailed Paired CRN Tables

### Priority 1 — `藤田ことね【ガラクタロード】` (`i_card-fktn-3-018`)

#### Stage 1 (16 seeds `78100000..78100015`, `deals=2, exam=24, lesson=8`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `G0` | Baseline (`0007,0025,0026,0038,0092` \| R:`0079` \| M:`64,94,132,147`) | `12499.8 ± 914.0` | BASE | — | — | `5/16 (31.2%)` | `0.0%` | `0.0%` | `9,688` |
| `G_SUP1` | Swap `0092→0017` | `12371.8 ± 732.5` | `-127.9 ± 848.7` | `-0.15` | `62.5% (10-6-0)` | `6/16 (37.5%)` | `0.0%` | `0.0%` | `9,482` |
| `G_SUP2` | Swap `0092→0017, 0025→0003` | `11609.4 ± 638.0` | `-890.3 ± 1120.2` | `-0.79` | `43.8% (7-9-0)` | `2/16 (12.5%)` | `0.0%` | `0.0%` | `9,504` |
| `G_SUP3` | Swap `0092→0017, 0025→0110` *(adv. Stage 2)* | `12877.1 ± 416.8` | `+377.4 ± 770.3` | `+0.49` | `50.0% (8-8-0)` | `4/16 (25.0%)` | `0.0%` | `0.0%` | `10,850` |
| `G_MEM1` | Mems `126,78,132,57` | `12207.4 ± 679.2` | `-292.4 ± 1232.5` | `-0.24` | `43.8% (7-9-0)` | `5/16 (31.2%)` | `0.0%` | `0.0%` | `10,162` |
| `G_MEM2` | Mems `126,78,133,129` *(adv. Stage 2)* | `13432.1 ± 547.5` | `+932.3 ± 803.7` | `+1.16` | `62.5% (10-6-0)` | `8/16 (50.0%)` | `0.0%` | `0.0%` | `11,072` |
| `G_MEM2_80` | Mems `126,78,80,129` | `13237.6 ± 570.0` | `+737.8 ± 1154.8` | `+0.64` | `50.0% (8-8-0)` | `5/16 (31.2%)` | `6.2%` | `0.0%` | `10,510` |
| `G_MEM3` | Mems `NEW_STAR,78,133,129` (synthetic) | `12341.3 ± 763.2` | `-158.4 ± 714.4` | `-0.22` | `62.5% (10-6-0)` | `3/16 (18.8%)` | `6.2%` | `0.0%` | `9,531` |
| `G_MEM3_80` | Mems `NEW_STAR,78,80,129` (synthetic) | `12775.1 ± 525.9` | `+275.4 ± 1116.2` | `+0.25` | `46.7% (7-8-1)` | `5/16 (31.2%)` | `0.0%` | `0.0%` | `10,181` |
| `G_RENT_0119` | Rental `0119:60:4` | `11531.2 ± 630.2` | `-968.5 ± 871.4` | `-1.11` | `37.5% (6-10-0)` | `4/16 (25.0%)` | `0.0%` | `0.0%` | `9,628` |
| `G_RENT_0105` | Rental `0105:60:4` *(adv. Stage 2)* | `12830.9 ± 1013.5` | `+331.1 ± 1066.0` | `+0.31` | `62.5% (10-6-0)` | `7/16 (43.8%)` | `12.5%` | `0.0%` | `6,720` |
| `G_RENT_0112` | Rental `0112:60:4` | `11709.3 ± 444.7` | `-790.4 ± 943.3` | `-0.84` | `50.0% (8-8-0)` | `3/16 (18.8%)` | `0.0%` | `0.0%` | `9,278` |
| `G_RENT_0089` | Rental `0089:60:4` | `11239.6 ± 801.4` | `-1260.1 ± 1388.7` | `-0.91` | `37.5% (6-10-0)` | `3/16 (18.8%)` | `0.0%` | `0.0%` | `6,118` |
| `G_RENT_0094` | Rental `0094:60:4` | `10918.3 ± 709.6` | `-1581.4 ± 750.6` | `-2.11` | `37.5% (6-10-0)` | `2/16 (12.5%)` | `0.0%` | `0.0%` | `7,369` |
| `G_RENT_0100` | Rental `0100:60:4` [LIVE] | `11744.4 ± 803.4` | `-755.4 ± 1511.5` | `-0.50` | `56.2% (9-7-0)` | `4/16 (25.0%)` | `0.0%` | `0.0%` | `8,102` |

#### Stage 2 (64 held-out seeds `78110000..78110063`, `deals=4, exam=64, lesson=16`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | `LCB95` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `G0` | Baseline | `14676.8 ± 291.1` | BASE | — | — | — | `36/64 (56.2%)` | `7.8%` | `1.6%` | `11,990` | BASE |
| **`G_SUP3`** | **`0092→0017, 0025→0110` (R:`0079`, base mems)** | **`15484.7 ± 370.8`** | **`+808.0 ± 364.0`** | **`+2.22`** | **`+209.2`** | **`62.5% (40-24-0)`** | **`36/64 (56.2%)`** | **`20.3%`** | **`9.4%`** | **`11,709`** | **PASS** |
| `G_MEM2` | Mems `126,78,133,129` | `14282.2 ± 277.2` | `-394.6 ± 337.4` | `-1.17` | `-949.5` | `42.2% (27-37-0)` | `33/64 (51.6%)` | `4.7%` | `1.6%` | `11,103` | FAIL |
| `G_RENT_0105` | Rental `0105:60:4` | `14003.2 ± 354.5` | `-673.6 ± 349.0` | `-1.93` | `-1247.7` | `34.4% (22-42-0)` | `31/64 (48.4%)` | `10.9%` | `0.0%` | `11,125` | FAIL |
| `G_COMBO_LIVE` | `G_SUP3 + G_MEM2 + R:0079` | `14968.7 ± 299.4` | `+291.9 ± 364.1` | `+0.80` | `-307.0` | `54.7% (35-29-0)` | `38/64 (59.4%)` | `14.1%` | `3.1%` | `12,017` | FAIL |
| `G_COMBO` | `G_SUP3 + G_MEM2 + R:0105` | `14751.6 ± 317.9` | `+74.8 ± 405.2` | `+0.18` | `-591.8` | `56.2% (36-28-0)` | `33/64 (51.6%)` | `9.4%` | `3.1%` | `12,362` | FAIL |

---

### Priority 2 — `藤田ことね【世界一可愛い私】` (`i_card-fktn-3-000`)

#### Stage 1 (16 seeds `78100000..78100015`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `S0` | Baseline (`0007,0025,0026,0038,0092` \| R:`0079` \| M:`61,64,139,147`) | `16198.7 ± 498.4` | BASE | — | — | `10/16 (62.5%)` | `25.0%` | `6.2%` | `14,202` |
| `S_SUP1` | Swap `0026→0017` | `16331.2 ± 479.0` | `+132.5 ± 468.5` | `+0.28` | `50.0% (8-8-0)` | `12/16 (75.0%)` | `18.8%` | `6.2%` | `14,440` |
| `S_SUP2` | Swap `0026→0017, 0025→0110` | `16470.1 ± 582.5` | `+271.4 ± 438.8` | `+0.62` | `50.0% (8-8-0)` | `12/16 (75.0%)` | `25.0%` | `12.5%` | `13,950` |
| `S_SUP3` | Swap `0026→0017, 0025→0003` *(adv. Stage 2)* | `16641.7 ± 409.8` | `+443.0 ± 445.5` | `+0.99` | `50.0% (8-8-0)` | `15/16 (93.8%)` | `18.8%` | `6.2%` | `15,124` |
| `S_MEM1` | Mems `61,126,65,15` | `15963.6 ± 328.8` | `-235.1 ± 395.4` | `-0.59` | `50.0% (8-8-0)` | `13/16 (81.2%)` | `12.5%` | `0.0%` | `14,042` |
| `S_MEM2` | Mems `61,64,104,15` | `16449.1 ± 581.1` | `+250.4 ± 347.7` | `+0.72` | `56.2% (9-7-0)` | `10/16 (62.5%)` | `31.2%` | `12.5%` | `13,996` |
| `S_MEM3` | Mems `61,NEW_STAR,111,15` (synthetic) | `16214.8 ± 391.0` | `+16.1 ± 405.5` | `+0.04` | `50.0% (8-8-0)` | `14/16 (87.5%)` | `6.2%` | `6.2%` | `14,452` |
| `S_MEM4` | Mems `61,126,139,57` | `16273.6 ± 287.0` | `+74.9 ± 489.5` | `+0.15` | `43.8% (7-9-0)` | `15/16 (93.8%)` | `12.5%` | `0.0%` | `15,178` |
| `S_MEM4B` | Mems `61,126,139,164` *(adv. Stage 2)* | `16971.2 ± 511.4` | `+772.6 ± 421.1` | `+1.83` | `62.5% (10-6-0)` | `14/16 (87.5%)` | `25.0%` | `12.5%` | `14,621` |
| `S_RENT_0063` | Rental `0063:60:4` | `15470.4 ± 347.7` | `-728.2 ± 353.0` | `-2.06` | `25.0% (4-12-0)` | `10/16 (62.5%)` | `6.2%` | `0.0%` | `13,820` |
| `S_RENT_0050` | Rental `0050:60:4` | `15780.8 ± 247.4` | `-417.9 ± 492.5` | `-0.85` | `37.5% (6-10-0)` | `14/16 (87.5%)` | `0.0%` | `0.0%` | `14,826` |
| `S_RENT_0029` | Rental `0029:60:4` | `16202.4 ± 401.7` | `+3.8 ± 395.4` | `+0.01` | `43.8% (7-9-0)` | `12/16 (75.0%)` | `25.0%` | `0.0%` | `14,383` |
| `S_RENT_0036` | Rental `0036:60:4` | `15845.1 ± 520.2` | `-353.6 ± 700.3` | `-0.50` | `43.8% (7-9-0)` | `13/16 (81.2%)` | `12.5%` | `6.2%` | `14,024` |
| `S_RENT_0100` | Rental `0100:60:4` [LIVE] | `15602.5 ± 300.9` | `-596.2 ± 529.1` | `-1.13` | `50.0% (8-8-0)` | `11/16 (68.8%)` | `6.2%` | `0.0%` | `14,132` |
| `S_RENT_0074` | Rental `0074:60:4` | `15361.8 ± 373.9` | `-836.9 ± 453.8` | `-1.84` | `31.2% (5-11-0)` | `10/16 (62.5%)` | `6.2%` | `0.0%` | `13,175` |

#### Stage 2 (64 held-out seeds `78110000..78110063`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | `LCB95` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **`S0`** | **Baseline (KEEP)** | **`16531.4 ± 244.0`** | **BASE** | — | — | — | **`58/64 (90.6%)`** | `20.3%` | `0.0%` | **`14,926`** | **BASE** |
| `S_SUP3` | Swap `0026→0017, 0025→0003` | `16287.2 ± 215.8` | `-244.2 ± 233.5` | `-1.05` | `-628.3` | `42.2% (27-37-0)` | `53/64 (82.8%)` | `14.1%` | `4.7%` | `14,404` | FAIL |
| `S_MEM4B` | Mems `61,126,139,164` | `16299.8 ± 227.1` | `-231.6 ± 210.3` | `-1.10` | `-577.6` | `37.5% (24-40-0)` | `48/64 (75.0%)` | `21.9%` | `3.1%` | `14,072` | FAIL |
| `S_COMBO_LIVE` | `S_SUP3 + S_MEM4B + R:0079` (= `S_COMBO`) | `15928.8 ± 257.3` | `-602.6 ± 166.0` | `-3.63` | `-875.6` | `29.7% (19-45-0)` | `51/64 (79.7%)` | `10.9%` | `3.1%` | `14,244` | FAIL |

---

### Priority 3 — `葛城リーリヤ【Agitato】` (`i_card-kllj-3-022`)

#### Stage 1 (16 seeds `78100000..78100015`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `A0` | Baseline (`0017,0030,0064,0070,0111` \| R:`0093` \| M:`35,36,141,47`) | `15607.0 ± 693.7` | BASE | — | — | `8/16 (50.0%)` | `25.0%` | `6.2%` | `12,548` |
| `A_MEM1` | Mems `35,16,5,47` | `15175.8 ± 849.5` | `-431.2 ± 884.1` | `-0.49` | `43.8% (7-9-0)` | `10/16 (62.5%)` | `12.5%` | `6.2%` | `12,717` |
| `A_MEM2` | Mems `35,16,12,47` | `15397.6 ± 577.5` | `-209.4 ± 780.4` | `-0.27` | `31.2% (5-11-0)` | `10/16 (62.5%)` | `18.8%` | `0.0%` | `12,712` |
| `A_MEM3` | Mems `35,16,180,47` | `15766.4 ± 620.6` | `+159.4 ± 1010.5` | `+0.16` | `43.8% (7-9-0)` | `9/16 (56.2%)` | `18.8%` | `6.2%` | `13,190` |
| `A_MEM4` | Mems `35,5,141,47` *(adv. Stage 2)* | `15800.8 ± 748.4` | `+193.8 ± 799.2` | `+0.24` | `50.0% (8-8-0)` | `9/16 (56.2%)` | `31.2%` | `12.5%` | `12,716` |
| `A_SUP1` | Swap `0070→0002` | `14777.1 ± 720.1` | `-829.9 ± 825.8` | `-1.00` | `50.0% (8-8-0)` | `11/16 (68.8%)` | `0.0%` | `0.0%` | `13,294` |
| `A_SUP2` | Swap `0070→0003` | `15232.0 ± 638.8` | `-375.0 ± 595.3` | `-0.63` | `50.0% (8-8-0)` | `8/16 (50.0%)` | `12.5%` | `6.2%` | `12,778` |
| `A_RENT_0097` | Rental `0097:60:4` | `15308.4 ± 637.2` | `-298.6 ± 1046.9` | `-0.29` | `56.2% (9-7-0)` | `10/16 (62.5%)` | `12.5%` | `6.2%` | `12,446` |
| `A_RENT_0085` | Rental `0085:60:4` | `15592.7 ± 730.8` | `-14.3 ± 1022.9` | `-0.01` | `43.8% (7-9-0)` | `11/16 (68.8%)` | `18.8%` | `6.2%` | `11,582` |
| `A_RENT_0113` | Rental `0113:60:4` [LIVE] *(adv. Stage 2)* | `15861.2 ± 831.2` | `+254.2 ± 867.0` | `+0.29` | `56.2% (9-7-0)` | `11/16 (68.8%)` | `25.0%` | `6.2%` | `13,912` |

#### Stage 2 (64 held-out seeds `78110000..78110063`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | `LCB95` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **`A0`** | **Baseline (KEEP)** | **`17859.9 ± 323.2`** | **BASE** | — | — | — | **`60/64 (93.8%)`** | `46.9%` | `18.8%` | **`15,082`** | **BASE** |
| `A_MEM4` | Mems `35,5,141,47` (`36→5`) | `17947.0 ± 346.7` | `+87.1 ± 377.3` | `+0.23` | `-533.5` | `46.9% (30-34-0)` | `57/64 (89.1%)` | `46.9%` | `26.6%` | `14,707` | FAIL |
| `A_RENT_0113` | Rental `0113:60:4` [LIVE] | `17934.6 ± 347.5` | `+74.7 ± 449.6` | `+0.17` | `-664.9` | `46.9% (30-34-0)` | `55/64 (85.9%)` | `45.3%` | `26.6%` | `14,293` | FAIL |
| `A_COMBO_LIVE` | `A_MEM4 + A_RENT_0113` (= `A_COMBO`) | `17604.2 ± 283.7` | `-255.7 ± 366.8` | `-0.70` | `-859.1` | `42.2% (27-37-0)` | `56/64 (87.5%)` | `42.2%` | `15.6%` | `14,487` | FAIL |

---

### Priority 4 — `氷渡香名江【メタモルフォーゼ】` (`i_card-hkne-3-000`)

#### Stage 1 (16 seeds `78100000..78100015`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `M0` | Baseline (`0007,0064,0111,0115,0078` \| R:`0093` \| M:`16,45,47,148`) | `16010.8 ± 536.0` | BASE | — | — | `11/16 (68.8%)` | `18.8%` | `0.0%` | `13,237` |
| `M_SUP1` | Swap `0111→0002` | `15585.1 ± 481.6` | `-425.6 ± 692.1` | `-0.61` | `50.0% (8-8-0)` | `12/16 (75.0%)` | `18.8%` | `0.0%` | `13,366` |
| `M_SUP2` | Swap `0007→0002` | `16216.5 ± 517.5` | `+205.8 ± 601.5` | `+0.34` | `50.0% (8-8-0)` | `13/16 (81.2%)` | `18.8%` | `6.2%` | `13,936` |
| `M_SUP3` | Swap `0111→0002, 0007→0003` *(adv. Stage 2)* | `16519.9 ± 404.2` | `+509.1 ± 687.4` | `+0.74` | `50.0% (8-8-0)` | `14/16 (87.5%)` | `25.0%` | `0.0%` | `14,541` |
| `M_SUP3B` | Swap `0111→0002, 0007→0000` | `15001.2 ± 474.1` | `-1009.6 ± 742.0` | `-1.36` | `31.2% (5-11-0)` | `10/16 (62.5%)` | `6.2%` | `0.0%` | `13,090` |
| `M_SUP4` | Swap `0111→0017` | `16116.1 ± 433.6` | `+105.3 ± 536.9` | `+0.20` | `56.2% (9-7-0)` | `13/16 (81.2%)` | `18.8%` | `0.0%` | `13,831` |
| `M_MEM1` | Swap `148→35` (`至高のエンタメ+`) | `16131.4 ± 507.5` | `+120.7 ± 648.7` | `+0.19` | `50.0% (8-8-0)` | `12/16 (75.0%)` | `12.5%` | `6.2%` | `14,037` |
| `M_MEM2` | Swap `148→5` (`大胆不敵+`) | `15268.7 ± 501.9` | `-742.1 ± 527.6` | `-1.41` | `37.5% (6-10-0)` | `8/16 (50.0%)` | `6.2%` | `6.2%` | `13,394` |
| `M_MEM3` | Swap `148→12` (`存在感` Start) | `15868.4 ± 604.3` | `-142.4 ± 619.5` | `-0.23` | `37.5% (6-10-0)` | `10/16 (62.5%)` | `25.0%` | `6.2%` | `13,303` |
| `M_MEM4` | Swap `148→180` (`ファンサ` Start 7.7%) *(adv. Stage 2)* | `16630.0 ± 638.0` | `+619.2 ± 729.7` | `+0.85` | `43.8% (7-9-0)` | `14/16 (87.5%)` | `18.8%` | `12.5%` | `14,370` |
| `M_RENT_0113` | Rental `0113:60:4` [LIVE] | `16089.0 ± 586.4` | `+78.2 ± 655.5` | `+0.12` | `56.2% (9-7-0)` | `12/16 (75.0%)` | `18.8%` | `0.0%` | `12,716` |
| `M_RENT_0107` | Rental `0107:60:4` | `16055.1 ± 488.5` | `+44.4 ± 666.7` | `+0.07` | `37.5% (6-10-0)` | `13/16 (81.2%)` | `12.5%` | `6.2%` | `14,081` |
| `M_RENT_0097` | Rental `0097:60:4` | `15017.9 ± 466.9` | `-992.8 ± 572.8` | `-1.73` | `43.8% (7-9-0)` | `7/16 (43.8%)` | `12.5%` | `0.0%` | `12,946` |
| `M_RENT_0031` | Rental `0031:60:4` *(adv. Stage 2)* | `16563.9 ± 465.8` | `+553.1 ± 536.6` | `+1.03` | `56.2% (9-7-0)` | `13/16 (81.2%)` | `25.0%` | `0.0%` | `13,880` |
| `M_RENT_0117` | Rental `0117:60:4` | `15719.5 ± 635.4` | `-291.2 ± 741.6` | `-0.39` | `50.0% (8-8-0)` | `8/16 (50.0%)` | `18.8%` | `6.2%` | `12,621` |

#### Stage 2 (64 held-out seeds `78110000..78110063`)

| Arm | Description | Mean ± SE | `Δ ± SE` | `t` | `LCB95` | WR (W–L–T) | Final Pass | `>=SS+` | `>=SSS` | `p10` | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `M0` | Baseline | `17278.2 ± 233.8` | BASE | — | — | — | `56/64 (87.5%)` | `35.9%` | `6.2%` | `14,733` | BASE |
| `M_SUP3` | Swap `0111→0002, 0007→0003` | `16623.2 ± 224.7` | `-655.0 ± 289.7` | `-2.26` | `-1131.7` | `31.7% (20-43-1)` | `55/64 (85.9%)` | `25.0%` | `4.7%` | `14,349` | FAIL |
| **`M_MEM4`** | **Swap `148→180` (`ファンサ` Start 7.7%, base sups, R:`0093`)** | **`17761.0 ± 246.3`** | **`+482.8 ± 246.8`** | **`+1.96`** | **`+76.8`** | **`56.2% (36-28-0)`** | **`60/64 (93.8%)`** | **`46.9%`** | **`12.5%`** | **`15,593`** | **PASS** |
| `M_RENT_0031` | Rental `0031:60:4` | `16985.3 ± 256.1` | `-292.9 ± 300.2` | `-0.98` | `-786.8` | `45.3% (29-35-0)` | `52/64 (81.2%)` | `32.8%` | `6.2%` | `14,368` | FAIL |
| `M_COMBO_LIVE` | `M_SUP3 + M_MEM4 + R:0093` | `17072.2 ± 276.7` | `-206.0 ± 301.7` | `-0.68` | `-702.3` | `48.4% (31-33-0)` | `54/64 (84.4%)` | `34.4%` | `10.9%` | `14,481` | FAIL |
| `M_COMBO` | `M_SUP3 + M_MEM4 + R:0031` | `16373.0 ± 273.3` | `-905.2 ± 316.9` | `-2.86` | `-1426.5` | `35.9% (23-41-0)` | `48/64 (75.0%)` | `21.9%` | `7.8%` | `13,541` | FAIL |

---

## 6. Live-Deployable Candidate Diffs (Ready for Promotion)

Full generated candidate JSONs are saved locally in `target/wave-78k/candidates/` (untracked; `/media/gakumas/data/produce/loadout_*.json` untouched).

### Candidate 1: `loadout_kotone_garakuta.json` ← `G_SUP3`

Swap two owned supports in `supports[]` (keep `rental_support` `s_card-3-0079:60:4`, `memories` `[64, 94, 132, 147]`, and `preset_slot: 20` unchanged):

- Replace `s_card-3-0025` (`新たな挑戦の成功ですわ！`, Free Vi, LB0 Lv40) → **`s_card-3-0110`** (`イクラ～♪　ウニ～♪`, Logic Vi, **LB4 Lv45**).
- Replace `s_card-3-0092` (`進化したお弁当、気になる`, Logic Vi, LB0 Lv40) → **`s_card-3-0017`** (`ほら、一緒に持と♪`, Free Da, **LB2 Lv50**).

```json
"supports": [
  {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "rarity": "SSR", "type": "vi", "plan": "フリー", "level": 40, "limit_break": 0, "confidence": 1.0},
  {"id": "s_card-3-0110", "name": "イクラ～♪　ウニ～♪", "rarity": "SSR", "type": "vi", "plan": "ロジック", "level": 45, "limit_break": 4, "confidence": 0.698},
  {"id": "s_card-3-0026", "name": "もうっ！　冷たいよ！", "rarity": "SSR", "type": "da", "plan": "ロジック", "level": 40, "limit_break": 0, "confidence": 0.806},
  {"id": "s_card-3-0038", "name": "会長、準備は万端です", "rarity": "SSR", "type": "vi", "plan": "ロジック", "level": 40, "limit_break": 0, "confidence": 0.906},
  {"id": "s_card-3-0017", "name": "ほら、一緒に持と♪", "rarity": "SSR", "type": "da", "plan": "フリー", "level": 50, "limit_break": 2, "confidence": 1.0}
]
```

### Candidate 2: `loadout_metamorphose.json` ← `M_MEM4`

Swap slot 4 of `memories[]` (keep all 5 baseline `supports`, `rental_support` `s_card-3-0093:60:4`, `rental_support_fallbacks`, and `preset_slot: 20` unchanged):

- Replace `idx=148` (`アイドル宣言`, `EndAuditionMid`, `3.5%` growth) → **`idx=180`** (`ファンサ`, `ProduceStart`, `7.7%` growth `Vo 2.1% / Da 2.8% / Vi 2.8%` + `Vo SP stam-2 70%`; unique OCR fingerprint in `memories.json`).

```json
{
  "idx": 180,
  "idol_card_id": "i_card-fktn-1-001",
  "idol_name": "藤田ことね【初声】",
  "plan": "センス",
  "card": {
    "id": "p_card-01-act-1_001",
    "name": "ファンサ",
    "after_midterm": false
  },
  "abilities": [
    "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal_sp-exam_status_enchant-exam_turn_timer-exam_stamina_consumption_down-03-001",
    "ability-p_cd-memory-dance-1000-001-p_memory_skill-common-p_trigger-produce_start-no_description-dance_growth_rate_addition-03-001",
    "ability-p_cd-memory-visual-1000-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-03-001",
    "ability-p_cd-memory-vocal-450-001-p_memory_skill-common-p_trigger-produce_start-no_description-vocal_growth_rate_addition-02-001"
  ],
  "ability_texts": [
    "ボーカルSPレッスン開始時、70%の確率で消費体力減少2ターン",
    "ダンスパラメータボーナス+2.8%",
    "ビジュアルパラメータボーナス+2.8%",
    "ボーカルパラメータボーナス+2.1%"
  ],
  "notes": [],
  "phase": "ProduceStart"
}
```

### No-Change Idols

- **`loadout_kotone_sekaiichi.json`:** Keep baseline `S0` unchanged (`16,531.4 ± 244.0`, `Final 58/64`).
- **`loadout_agitato.json`:** Keep baseline `A0` unchanged (`17,859.9 ± 323.2`, `Final 60/64`).

## 7. Next Steps

1. After live-ops sign-off (and confirming `s_card-3-0110` / `s_card-3-0017` current levels if leveled past Dec 27), apply the two single-factor diffs above to `/media/gakumas/data/produce/loadout_kotone_garakuta.json` (preserving `candidates` if desired) and `/media/gakumas/data/produce/loadout_metamorphose.json` (updating `expected` to the Stage 2 metrics).
2. Re-run `python3 tools/loadout_crn_study.py target/wave-78k-refresh --skip-sha-check` after the next `scrape-inventory` if new high-growth `ProduceStart` or zero-dead-NIA Logic memories are acquired.
