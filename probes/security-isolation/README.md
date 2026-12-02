# security-isolation

Layer 2 ADR-0012 negative security & isolation probe ([ADR-0010](../../analysis/HK1000-FUNCTION-VERIFICATION-PLAN.md), Layer 2.3).

Runs as an unprivileged Android app UID and asserts fail-closed security boundaries:
- `sec:java-process-uid` / `sec:non-root-uid` — app must not run with UID/EUID/GID/EGID 0.
- `sec:runtime-stage-immutable` — root-executed stages, system libraries, and `appspawnx` directories are not writable by the app UID.
- `sec:symlink-nofollow-enforcement` — `open(..., O_NOFOLLOW)` rejects symlink traversal with `ELOOP`.
- `sec:cross-uid-data-isolation` — foreign app data directories cannot be listed by this app UID.
- `sec:proc-cross-pid-isolation` — `/proc/1/{environ,maps,mem}` cannot be read.
- `sec:binder-memfd-seal-shrink` — `memfd_create(MFD_ALLOW_SEALING)` + `F_SEAL_SHRINK` rejects `ftruncate(0)` with `EPERM` (`SocketBinder` invariant).
- `sec:peercred-socket-auth` — `AF_UNIX` `SO_PEERCRED` returns exact kernel `pid`/`uid`/`gid`.
- `sec:tls-hostname-mismatch-failclosed` — default `HostnameVerifier` rejects mismatched CN/SAN, suffix spoofing, and multi-label wildcard spoofing.
- `sec:private-dir-mode` — private cache directory is owned by the app UID and not world-writable.

Pair with `probes/security_audit.py` for host-side ADR-0012 Stage 0 privilege/ownership checks.
