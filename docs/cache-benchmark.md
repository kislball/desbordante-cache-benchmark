# Desbordante Release CI cache benchmark

This standalone repository tests the HUE-Span patch from [upstream PR #860](https://github.com/Desbordante/desbordante-core/pull/860) (`725e3454`, diff relative to `c6a5898a`). The [upstream core run](https://github.com/Desbordante/desbordante-core/actions/runs/40401382314) passed all 12 jobs. Its timings are context only.

| Configuration | Pre-PR base | Timed PR replay | Cache policy |
| --- | --- | --- | --- |
| Original | `02cda7fe` | `95a14f9c` | Restore Boost and CPM sources; rebuild Boost and project |
| Integration, off | `e734452f` | `df642847` | Disable vcpkg binary caching and compiler caching |
| Integration, warm | `e734452f` | `df642847` | Restore vcpkg binaries and ccache objects seeded on the pre-PR base |

The integrated replay uses the vcpkg target `GTest::gmock` for the HUE-Span unit test; the PR used the original CPM target `gmock`. The algorithm and test sources are unchanged.

Run `benchmark.yml` manually on `main`. Two seed jobs run first; three rounds then compare all three configurations on fresh GitHub-hosted Ubuntu 24.04 x64 runners. The first round also validates that the replayed PR passes in each configuration. Later rounds depend on it. Each round tests the same Release preset using GCC 14, four parallel build jobs, and four parallel test jobs. The workflow logs the runner image and compiler identity. Seeds use run-specific keys and measured jobs never save to those keys. The warm arm must actually restore vcpkg packages without building any, and report compiler cache lookups and hits. Use a new dispatch for a new experiment rather than rerunning seed jobs with the same keys.

When the benchmark finishes, the **Cache benchmark report** workflow publishes a job summary and downloadable Markdown report. To generate it locally, run `python3 .github/scripts/cache-benchmark-report.py <run-id>` with an authenticated `gh` CLI.

Compare original against warm for end-to-end benefit; compare integration off against warm to isolate the cache benefit within the integration. Use job `started_at` to `completed_at` for total runtime (including setup and cache overhead, excluding queue delay), and job steps for the setup, configure, build, and test breakdown. Report the median and range of the three runs per mode. This only measures the Linux/GCC Release core job, not the entire upstream CI suite.

## Isolate ccache with the CFD verifier PR

Run `ccache-benchmark.yml` manually on `main`. It uses [PR #867](https://github.com/Desbordante/desbordante-core/pull/867) (`b498477b`), whose [upstream Ubuntu/GCC Release check passed](https://github.com/Desbordante/desbordante-core/actions/runs/43614485769/job/132506444322). The PR changes only `cfd_verifier.cpp` and `test_cfd_verifier.cpp`. The measured integration revision `e734452f` already contains the merged PR; seed revision `e01a97d1` reverses only that patch. The stable Git patch ID of the seed-to-workload diff matches the upstream PR.

A single pre-PR seed creates both caches. Three paired rounds then test the post-PR source on fresh runners: `vcpkg` restores only vcpkg binaries, and `warm` restores the same binaries plus compiler objects. This isolates ccache and includes the time to install it and restore its archive. Measured runs never update either seed. The report lists cache hits and per-round runtime differences, including zero hits or slowdowns if observed.

The `native` dispatch input defaults to `false`: the seed and both arms configure with `DESBORDANTE_BUILD_NATIVE=OFF`, and verify `-march=native` is absent from the compilation database. Set `native: true` to run a fresh native comparison. Both settings log the runner CPU model, GCC's detected native architecture and tuning, and a hash of the full GCC target settings so runners can be compared even when their image labels match.

The [initial native-on comparison](https://github.com/kislball/desbordante-cache-benchmark/actions/runs/47911217681) hit 2/361, 2/361, and 358/361 ccache lookups. Its jobs did not log CPU models, so the cause of the differences is unverified.
