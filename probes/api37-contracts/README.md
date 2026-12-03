# api37-contracts

Layer 2 white-box probe verifying **AOSP 17 (`android-17.0.0_r1`, API 37)** platform contracts
(ADR-0010 / ADR-0013 single AOSP 17 validation target):

- `api37:platform-version` — checks `Build.VERSION.SDK_INT`, `android_get_device_api_level()`, and `targetSdkVersion == 37`.
- `api37:libc-36-exports` — checks `LIBC_36` symbols (`qsort_r`, `sig2str`, `str2sig`, `lchmod`, `pthread_getaffinity_np`, `pthread_setaffinity_np`, `mseal`) via `dlsym` and exercises `sig2str(SIGUSR1)`.
- `api37:libc-37-exports` — checks `LIBC_37` symbols (`sched_getattr`, `sched_setattr`) via `dlsym` and probes `sysconf(_SC_NSIG)`.
- `api37:safer-native-dcl` — under `targetSdkVersion="37"`, verifies `System.load()` loads a read-only (`0444`) `.so` cleanly and rejects a writable (`0644`) `.so` (ADR-0013 Safer Native DCL).
- `api37:pagesize-and-display` — checks `sysconf(_SC_PAGESIZE)` (4 KB / 16 KB) and `Configuration.smallestScreenWidthDp`.
