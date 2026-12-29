# Harness review regressions, 2026-12-29

A disconnected HDC process used to pass 7 of 7 checks. A 200-row synthetic run scored 100% with only one functional pass. One simulated BMS conflict caused an uninstall attempt. These are offline reproductions. No phone or board was modified.

The baseline used f93378f96. The fix worktree starts at 87c971f4c and preserves the intervening journey changes. The scanner used Westlake v2 at 0ed70cb9. [Recorded measurements](results.json) include the inputs and outcomes.

| Offline case | Before | After |
|---|---|---|
| Empty BMS queries and an already-installed response | 1 uninstall request | 0 requests |
| Failed L3, unavailable L4 and stale SOAK | All three strict commands exited 0 | All three exited 1 |
| Disconnected audit | 7 passed | Collection unavailable, exit 1 |
| One unlabelled case without screenshots | 100% confidence | 0 evaluated, incomplete |
| 100 degraded L3 rows and 1 of 100 L4 rows passing | 100% composite | 0% L3, 1% L4, 0.64% composite |
| Retest one failing app with a previous success in the same directory | 1 pass in 2 rows | 0 passes in 1 row |
| Unreadable process statistics and fault directory | Zero growth, gate passed | Unknown growth, gate failed |
| Installed scanner and v2 root | Import failed, source scan found 0 libraries | CLI starts, 10 literal library names, 10 unresolved without deployment evidence |

## Rules checked

- Only a confirmed new installation can enter cleanup. Check the version and matching first-install and update times again before removal. Preserve the package on inconclusive evidence, replacement, or retry.
- Bind each layer report to the invocation. Require complete app or journey inventories and explicit passing outcomes. A failed child or missing SOAK sample blocks acceptance.
- Count every selected row in coverage. Compute precision and recall only from labelled cases. Use measured upstream layer scores. A resume entry must match the device, runtime fingerprints, package version and run options.
- Include runtime data in the wheel. Scan production source in both supported layouts, excluding snapshots, stubs, tests and comments. An empty scan or unresolved deployment evidence exits 2. A literal load site alone does not establish that a library is missing on a device.

## Reproduce from the repository root

The installed-wheel test uses the host Python environment for dependencies and disables package downloads. The two Rust selectors run 17 Python regressions.

~~~sh
PYTHONPATH=harness:tests python3 -m unittest discover -s tests -p 'test_review_*.py'
cargo test --manifest-path tools/spec-checks/Cargo.toml --test review_gates
python3 scripts/lab/check_user_paths.py --untracked
~~~

See [device regressions](../../tests/test_review_gates.py), [scanner regressions](../../tests/test_review_scanner.py) and [the Rust selectors](../../tools/spec-checks/tests/review_gates.rs). Board acceptance still requires a matching runtime and fresh screenshots.
