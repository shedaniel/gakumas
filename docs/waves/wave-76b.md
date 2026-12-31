# Wave 76B — Memory targets and a matched Kotone comparison

## Goal and commit

Compare 藤田ことね【世界一可愛い私】 with 【ガラクタロード】 on fresh worlds,
then test whether searching the inventory improves on borrowing 白線's loadout.
Make normal memory comparisons aware of account targets and let farm runs
ask for an upgraded card.

The implementation and report share a commit. Find its SHA with
`git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76b.md`.

## Changes

- [Normal comparisons](../architecture.md#normal-memory-target-bonuses) take an
  optional exact-name bonus map. The controller removes marked Produce cards
  already in the inventory. Both candidates use the same adjusted paired deals.
  No bonus file was installed.
- [Farm targets](../architecture.md#memory-farm-mode) accept either version for
  a plain name. For a `+` request the first base is a prerequisite. Free picks
  and verified, affordable shop services can finish the upgrade. Updating the
  recorded grant in place preserves pool size even after deletion.
- The [offline replay](../setup.md#optional-memory-targets-and-kotone-replay)
  uses Rust `produce_sim`. All loadout recommendations stay in this report.

## Inputs and method

The December 27 support and December 30 memory snapshots under
`/media/gakumas/data/inventory` have SHA-256 prefixes `19a5f9d4cd1e52b3` and
`c4501a68ae750118`. The memory scrape is incomplete. No marked Produce
entry matched any of the three proposed upgraded targets. Absence from the
snapshot cannot establish ownership with certainty. The Legend master extract
has prefix `d04216b53e5758e7`.

The comparison uses saved loadout records for 白線 (`f87490261736231d`)
and ガラクタロード (`bd0ec36179ba5180`). The simulator reads card and ability
records directly. Matching those records to the current inventory gives
白線 rows 61, 64, 139 and 147 (formerly 50, 53, 128 and 136) and ガラクタロード
rows 21, 64, 132 and 147. Both use own supports 0007, 0025, 0026, 0038
and 0092. The respective rentals are 0100 and 0079. All support numbers
here have the `s_card-3-` prefix. A separate arm tests the Wave 76A change
to ガラクタロード, replacing row 21 止められない想い with row 94 届いて！+.
The replay rebuilds both from the stored search report's candidate records.
The simulator inputs match the corresponding saved cards and ability IDs.

The simulator ran 初 Legend with default account bonuses, recommended
Challenge items and heuristic battles. Screening used 24 exam rollouts and
8 lesson rollouts.
The first stage held the borrowed supports and memories constant and changed
only the level 60, limit-break 4 rental. It used one deal per pick on seeds
76,060,000 through 76,060,007. These estimates select a rental for search
and have high sampling error. Rental availability was not checked in game.

| Rental | Mean evaluation ± SE | Final |
|---|---:|---:|
| 0079 やっと見つけたぞ！ | 16,172.875 ± 497.901 | 7/8 |
| 0105 | 15,696.750 ± 584.668 | 6/8 |
| 0100 私たちも成長していくぞ！ | 15,558.625 ± 269.464 | 6/8 |
| 0074 | 15,499.750 ± 513.778 | 5/8 |
| 0112 | 15,322.625 ± 381.872 | 6/8 |
| 0094 | 14,946.500 ± 600.359 | 4/8 |
| 0118 | 14,920.500 ± 339.935 | 5/8 |
| 0119 | 14,722.375 ± 502.894 | 4/8 |

The production `--search-loadout` search with 0079 fixed uses the entire
inventory as input, plan filtering, a bounded formation race and coordinate
refinement of all four memory slots. It uses one deal per pick with four
then twelve seeds starting at 76,061,000. It does not enumerate every
combination or test all rentals with every support set. The two built-in
preset checks are discarded. The winner receives a separate 64-run test.
The search retained 68 support and 118 memory candidates. In 216 simulated
search runs it compared two formations then nine alternatives per memory slot
(including keeping the incumbent). It kept supports 0007, 0025, 0026, 0038
and 0092, with rows 15 オトメゴコロ+, 61 輝くキミへ+, 64 私がスター and
142 虹色ドリーマー. Each row matched exactly one inventory entry by Produce
card and ability IDs. A separate arm swaps only 白線's rental to 0079.

## Held-out results

SE is sample standard deviation divided by eight, computed on per-seed
differences for contrasts. Final means no failed week and rank 1–3.
The two idol arms also differ in loadout. This estimates the change of setup
as a whole.

### Screening budget

Each arm uses two deals per pick and the same seeds from 76,062,000 to 76,062,063.

| Setup | Mean evaluation ± SE | Final |
|---|---:|---:|
| ガラクタロード original | 12,630.546875 ± 329.636529 | 18/64 (28.125%) |
| ガラクタロード Wave 76A | 12,829.078125 ± 357.104695 | 23/64 (35.9375%) |
| 世界一可愛い私 borrowing 白線 | 14,964.937500 ± 238.369515 | 38/64 (59.375%) |
| 世界一可愛い私 changing only rental to 0079 | 15,498.500000 ± 274.090148 | 44/64 (68.75%) |
| 世界一可愛い私 search winner | 15,194.500000 ± 254.925795 | 40/64 (62.5%) |

Borrowing 白線 beat the original ガラクタロード by 2,334.390625 ± 386.478796
(51 wins). Relative to borrowing 白線, the rental alone gained
533.562500 ± 216.431974 (40 wins), while the search winner gained
229.562500 ± 249.501468 (33 wins). The searched memories lost
304.000000 ± 300.898890 against the same rental with 白線's memories.

### Advisor budget

An independent re-check matches the advisor's four deals per pick, 64 exam
rollouts and 16 lesson rollouts, with seeds 76,063,000 through 76,063,063.
The previous 32-run study used seeds 9,000 through 9,031. Compare arms within
each budget. Differences across tables also include a seed change.

| Setup | Mean evaluation ± SE | Final |
|---|---:|---:|
| ガラクタロード original | 13,953.546875 ± 276.877987 | 34/64 (53.125%) |
| ガラクタロード Wave 76A | 14,796.421875 ± 314.943783 | 40/64 (62.5%) |
| 世界一可愛い私 borrowing 白線 | 15,923.859375 ± 175.671666 | 48/64 (75%) |
| **世界一可愛い私 changing only rental to 0079** | **16,249.046875 ± 192.850444** | **54/64 (84.375%)** |
| 世界一可愛い私 search winner | 15,998.562500 ± 223.662578 | 47/64 (73.4375%) |

| Paired contrast | Mean difference ± SE | Wins / 64 |
|---|---:|---:|
| Borrowed 白線 minus original ガラクタロード | +1,970.312500 ± 333.094092 | 48 |
| Borrowed 白線 minus Wave 76A ガラクタロード | +1,127.437500 ± 361.478335 | 39 |
| Wave 76A minus original ガラクタロード | +842.875000 ± 340.211943 | 38 |
| Rental alone minus borrowed 白線 | +325.187500 ± 178.466603 | 39 |
| Rental alone minus Wave 76A ガラクタロード | +1,452.625000 ± 344.804000 | 44 |
| Search winner minus borrowed 白線 | +74.703125 ± 207.859399 | 31 |
| Search winner minus rental alone | −250.484375 ± 208.524374 | 28 |

## Recommendation and next steps

Keep 白線's four memories and try rental 0079 やっと見つけたぞ！ for 世界一可愛い私.
This combination led both tables and passed six more Finals than borrowing
白線 unchanged at the advisor budget. The rental's advantage is still uncertain
(1.82 paired SE at that budget). The search winner did not establish a gain
from replacing the memories. Treat this as a simulated recommendation and
validate against live results after setup identity checks. For ガラクタロード
the Wave 76A swap also led the original in both tables.

The following slot 20 JSON includes the Wave 76A identity fields. Recheck
against the current inventory before applying. No saved loadout was written.

```json
{
  "idol": "藤田ことね【世界一可愛い私】",
  "idol_id": "i_card-fktn-3-000",
  "plan": "ロジック",
  "supports": [
    {
      "id": "s_card-3-0007",
      "name": "まるで王子様みたいな",
      "rarity": "SSR",
      "type": "vi",
      "plan": "フリー",
      "level": 40,
      "limit_break": 0
    },
    {
      "id": "s_card-3-0025",
      "name": "新たな挑戦の成功ですわ！",
      "rarity": "SSR",
      "type": "vi",
      "plan": "フリー",
      "level": 40,
      "limit_break": 0
    },
    {
      "id": "s_card-3-0026",
      "name": "もうっ！　冷たいよ！",
      "rarity": "SSR",
      "type": "da",
      "plan": "ロジック",
      "level": 40,
      "limit_break": 0
    },
    {
      "id": "s_card-3-0038",
      "name": "会長、準備は万端です",
      "rarity": "SSR",
      "type": "vi",
      "plan": "ロジック",
      "level": 40,
      "limit_break": 0
    },
    {
      "id": "s_card-3-0092",
      "name": "進化したお弁当、気になる",
      "rarity": "SSR",
      "type": "vi",
      "plan": "ロジック",
      "level": 40,
      "limit_break": 0
    }
  ],
  "rental_support": {
    "id": "s_card-3-0079",
    "name": "やっと見つけたぞ！",
    "rarity": "SSR",
    "type": "da",
    "plan": "ロジック",
    "level": 60,
    "limit_break": 4
  },
  "memories": [
    {
      "idx": 61,
      "idol_card_id": "i_card-fktn-3-000",
      "idol_name": "藤田ことね【世界一可愛い私】",
      "plan": "ロジック",
      "card": {
        "id": "p_card-02-act-3_050",
        "name": "輝くキミへ+",
        "after_midterm": true
      },
      "abilities": [
        "ability-p_cd_memoty-produce_group-002-plan2-001-p_memory_skill-plan2-p_trigger-start_audition_mid1-exam_status_enchant-exam_turn_timer-exam_card_play_aggressive-03-001",
        "ability-p_cd-memory-visual-1000-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-03-001",
        "ability-p_cd-memory-dance-450-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-02-001",
        "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-vocal_addition-01-001"
      ],
      "phase": "EndAuditionMid"
    },
    {
      "idx": 64,
      "idol_card_id": "i_card-fktn-3-000",
      "idol_name": "藤田ことね【世界一可愛い私】",
      "plan": "ロジック",
      "card": {
        "id": "p_card-02-men-3_002",
        "name": "私がスター",
        "after_midterm": true
      },
      "abilities": [
        "ability-p_cd_memoty-produce_group-002-plan2-001-p_memory_skill-plan2-p_trigger-start_audition_final-exam_status_enchant-exam_turn_timer-exam_card_play_aggressive-03-001",
        "ability-p_cd-memory-visual-1000-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-03-001",
        "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-produce_point_addition_disable_trigger-03-001",
        "ability-p_cd_memoty-produce_group-002-plan2-001-p_memory_skill-plan2-p_trigger-start_audition_mid1-exam_status_enchant-exam_turn_timer-exam_card_play_aggressive-02-001",
        "ability-001-p_memory_skill-common-p_trigger-produce_start-no_description-dance_growth_rate_addition-01-001"
      ],
      "phase": "EndAuditionMid"
    },
    {
      "idx": 139,
      "idol_card_id": "i_card-fktn-1-000",
      "idol_name": "藤田ことね【学園生活】",
      "plan": "ロジック",
      "card": {
        "id": "p_card-02-men-2_060",
        "name": "オトメゴコロ+",
        "after_midterm": false
      },
      "abilities": [
        "ability-p_cd-memory-vocal-450-001-p_memory_skill-common-p_trigger-produce_start-initial-vocal_addition-02-001",
        "ability-p_cd-memory-dance-450-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-02-001",
        "ability-p_cd-memory-visual-450-001-p_memory_skill-common-p_trigger-produce_start-initial-visual_addition-02-001"
      ],
      "phase": "ProduceStart"
    },
    {
      "idx": 147,
      "idol_card_id": "i_card-hume-2-000",
      "idol_name": "花海佑芽【アイドル、はじめっ！】",
      "plan": "ロジック",
      "card": {
        "id": "p_card-00-men-3_005",
        "name": "仕切り直し+",
        "after_midterm": true
      },
      "abilities": [
        "ability-p_cd-memory-dance-1000-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-03-001",
        "ability-001-p_memory_skill-common-p_trigger-end_lesson-lesson_vocal-stamina_recover_fix-02-001",
        "ability-p_cd_memoty-produce_group-002-plan2-001-p_memory_skill-plan2-p_trigger-start_audition_mid1-exam_status_enchant-exam_turn_timer-exam_card_play_aggressive-01-001",
        "ability-p_cd_memoty-produce_group-002-plan2-001-p_memory_skill-plan2-p_trigger-start_audition_mid2-exam_status_enchant-exam_turn_timer-exam_card_play_aggressive-01-001",
        "ability-001-p_memory_skill-common-p_trigger-produce_start-no_description-vocal_growth_rate_addition-01-001"
      ],
      "phase": "EndAuditionMid"
    }
  ],
  "preset_slot": 20
}
```

## Verification

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce -- memory_eval farm`
  passed nine tests. Cargo accepts the two filters after the separator.
- `cargo build --release -p gk-py` succeeded in this checkout. The two requested
  pytest files passed 68 tests using this worktree's `GK_PY_SO`. Another 14
  handler, upgrade-card and picker checks passed. A 20 P-point advantage for
  the base candidate led by 40 without targets. With the configured 993 bonus,
  the upgraded candidate led by 953.
- All 89 policy IDs matched. The staged diff passed whitespace checks.
- The rental screen and formation race used a local copy of the existing
  release simulator while this checkout built. All 640 held-out observations
  used this checkout's release build. A second replay reproduced all 64
  rental scores and Final ranks before the repeat search was interrupted.
  Two trace labels changed from memory 136 to 147 after the Wave 76A reindex.
  Independent calculations from the saved traces verified both tables.
  Reading the JSON above back into the simulator reproduced the first two
  advisor-budget rental-only traces byte for byte.
