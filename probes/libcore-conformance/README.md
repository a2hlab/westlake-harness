# Libcore & Conscrypt Conformance Probe (ADR-0010 Layer 2.1)

Deterministic conformance probe verifying unmodified AOSP `libcore` & Conscrypt contracts:
1. `crypto:sha1-sha256-aes-gcm` — NIST/RFC SHA-1, SHA-256, HMAC-SHA256, and AES-256-GCM + tamper rejection (catches stubbed digests/ciphers).
2. `crypto:tls-hostname-verification` — `X509TrustManager` system CA store (`>= 20` CAs) and strict TLS hostname mismatch rejection (catches missing hostname verification).
3. `libcore:ssl-protocols-ciphers` — `SSLContext.getDefault()` TLSv1.2 / TLSv1.3 + enabled cipher suites.
4. `libcore:zlib-gzip-crc32` — `CRC32` vector + 128 KB `Deflater`/`Inflater` & `GZIPOutputStream` round-trip.
5. `libcore:jni-synchronized-mutex` — 8-thread × 5,000-iteration monitor mutual-exclusion stress test (catches broken `jni_entrypoints` lock stubs).
6. `libcore:icu-collation-tz-regex` — `Asia/Hong_Kong` timezone offset, Unicode `Normalizer`, `Collator`, and CJK regex (`\p{IsHan}+`).

Build with:

```bash
probes/libcore-conformance/build.sh
```
