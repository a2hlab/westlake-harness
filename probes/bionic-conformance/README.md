# bionic-conformance

Layer 2 Bionic/NDK ABI & curated upstream `bionic-unit-tests` JNI conformance probe
([ADR-0010](../../analysis/HK1000-FUNCTION-VERIFICATION-PLAN.md), Layer 2.2).

## What it proves

1. **Built-in Bionic/NDK & JNI ABI contracts (always built, zero external repo required):**
   - `bionic:jni-synchronized-native-method` — 8-thread contention on a `synchronized native` JNI method (verifies A15 `jni_entrypoints_arm64.S` monitor locking).
   - `bionic:errno-and-strerror` — 8-thread TLS `errno` isolation + XSI `strerror_r`.
   - `bionic:addrinfo-and-netdb` — `struct addrinfo` field layout (`ai_addr`/`ai_canonname` parity), `getaddrinfo(AI_NUMERICHOST)`, IPv4/IPv6 `inet_pton`/`inet_ntop`.
   - `bionic:stdio-and-sF` — `stdin`/`stdout`/`stderr`, `__sF` symbol probe, `snprintf` truncation, `fmemopen`/`getline`, `open_memstream`.
   - `bionic:pthread-tls-and-sync` — `pthread_key_create` destructors, C++ `thread_local`, recursive mutex, `CLOCK_MONOTONIC` `pthread_cond_timedwait`.
   - `bionic:sysconf-and-limits` — `_SC_PAGESIZE` vs `getpagesize()`, `_SC_NPROCESSORS_ONLN`, `_SC_CLK_TCK`, `_SC_OPEN_MAX`.
   - `bionic:stat-and-dirent-layout` — `stat`/`fstat`/`lstat` ABI layout, `openat(..., O_NOFOLLOW)` symlink `ELOOP` rejection, `opendir`/`readdir`.
   - `bionic:signals-and-sigset` — `sigaction(SA_SIGINFO)`, `sigset_t`, `pthread_sigmask` block/unblock delivery.
   - `bionic:fortify-string-math` — `strlcpy`, `strlcat`, `memrchr`, `qsort`, `libm` IEEE-754 (`fma`, `isnan`, `copysign`, `atan2`).
   - `bionic:dlopen-and-elf-symbols` — `dlopen(NULL)`, `dladdr`, `dlerror` clear-on-read, `android_get_device_api_level() >= 28`.
   - `bionic:epoll-eventfd-pipe-fds` — `pipe2(O_CLOEXEC|O_NONBLOCK)`, `eventfd`, `epoll_create1(EPOLL_CLOEXEC)` wake/read loop.
2. **Curated upstream AOSP `bionic-unit-tests` (optional `BIONIC_TESTS_DIR`):**
   - When built with `BIONIC_TESTS_DIR=/path/to/bionic-android15/tests ./build.sh`, compiles the curated unmodified AOSP `*_test.cpp` sources listed in `exclusions.json` into `libbionicconformance.so` via `jni/gtest_mini/gtest/gtest.h` and runs them inside the APK, filtering out the documented OH-host-model exclusions.

## Build

```bash
# Standalone (11 built-in ABI/JNI contracts)
./build.sh

# With curated upstream AOSP bionic-android15/tests linked in-process
BIONIC_TESTS_DIR=/path/to/bionic-android15/tests ./build.sh
```
