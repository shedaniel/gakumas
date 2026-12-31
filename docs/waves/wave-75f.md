# Wave 75F — Fast memory farm mode

## Goal and commit

Opt into memory-targeted decisions without changing normal play or authorizing
additional spending. The implementation and report share a commit. Find the SHA
with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75f.md`.

## Key changes

- Rust validates a versioned policy and chooses among verified reward, activity and shop options. The controller checks for a conflicting resume before recovery.
- Weekly forecasts gate shortcuts on exam survival. Deferred comparisons use a task-local turbofast budget capped at the requested deals, including the final visit.
- Acquisitions survive changes and deletion. Farm keeps Memory A, records its produce card when readable and permits only verified free final retries.

## Offline verification

[Reproduction commands](../setup.md#offline-memory-farm-checks) and [policy limits](../decision-policy.md#opt-in-memory-farming-wave-75f).

The [Rust probe](../../crates/gk-produce/examples/farm_bench.rs) presents four
independent synthetic W17 menus per fixture, two containing 情熱ターン.
Both arms start each menu with the same deck and a passing midterm. A shared
turbofast pilot uses seeds 0–7. Normal uses lossless decisions and farm uses the
table or turbofast fallback with a 0.75 floor. Simulated decisions use seeds 8–15.
Both picks are rescored with lossless seeds 16–31 and 16 exam rollouts. The same
16 seeds recur across menus. The 64 outcomes per arm are paired observations,
not 64 independent campaigns. Timing sums the four decision calls, excluding
initialization, the shared pilot and held-out scoring. Pool share averages the
indicator for acquiring the target divided by the post-choice non-basic pool size.

The first optimized test-profile run used the following fixtures. The stronger
fixture includes three items and three drinks. Its pilot passed 8/8 and enabled
the table. The weaker fixture passed 0/8 and deferred every choice. Times reflect
a shared host under compilation load.

| Fixture | Mode | Exam clears | Target picks / menus | Mean pool | Mean uniform share | Four decisions |
|---|---|---:|---:|---:|---:|---:|
| Stronger | normal | 61/64 | 0/4 | 12.25 | 0% | 26.110723467 s |
| Stronger | farm | 58/64 | 2/4 | 12.50 | 3.846% | 18.503 µs |
| Weaker | normal | 0/64 | 2/4 | 5 | 10% | 3.209594969 s |
| Weaker | farm | 0/64 | 1/4 | 5 | 5% | 159.515356 ms |

A second run reproduced every choice and outcome. The four decisions took
26.196222179 s and 15.764 µs on the stronger fixture, then 3.051867877 s
and 210.89103 ms on the weaker one (normal and farm respectively).

The stronger farm arm took both offered targets but lost three paired clears and
slightly increased pool size. On the weaker fixture the faster fallback missed
one target and neither arm rescued the run. These menu probes do not establish
a campaign-wide advantage. The shared pilot and held-out outcomes can disagree.

An additional controller replay caught the effect-word filter dropping a
detected 情熱ターン tile. Exact card tiles and exact Memory A titles now survive
that filter. See [the replay finding](../display.md#wave-75f--effect-keywords-inside-card-names).

### Test results

- The worktree's release extension built successfully. Farm and Memory A checks passed 63/63. An additional 53 tests passed across the handler and card-change suites, free and ticket retry authorization, and adaptive terminal budgets. The Rust screen parser passed 85/85. All 86 policy tags matched.
- A plain Rust run lacked the required masterdata. With `GK_DATA` set, the unoptimized library passed 163 tests with three ignored. The optimized test profile completed the suite, with the remaining targets run separately after Cargo stopped on Wave 10C. Across all targets 240 passed, four failed and eight were ignored.
- Wave 10C failed the saved drink estimate, the W8 winner index (3 vs 1) and the FastInner rollout limit (534 vs 835 full rows, above 60%). Wave 10D also failed on the W8 winner. All four failures reproduced at the same assertions with identical values in a clean source archive of the starting commit `b2267a46`, compiled with the same optimized test settings and masterdata. The existing tests and thresholds are unchanged.

## Next steps

Check recorded Memory A outcomes against the pool proxy before drawing conclusions
about game odds. No live run, spending or wall-clock savings were measured.
