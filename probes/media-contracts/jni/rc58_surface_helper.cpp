#include <aaudio/AAudio.h>
#include <dlfcn.h>
#include <android/native_window_jni.h>
#include <jni.h>
#include <math.h>
#include <media/NdkImageReader.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include <atomic>

extern "C" JNIEXPORT jlong JNICALL
Java_org_westlake_probe_media_MainActivity_nativeCreateAospImageReader(JNIEnv* /*env*/, jclass /*cls*/) {
    AImageReader* reader = nullptr;
    media_status_t st = AImageReader_new(64, 64, AIMAGE_FORMAT_PRIVATE, 2, &reader);
    if (st != AMEDIA_OK || !reader) {
        return 0;
    }
    return static_cast<jlong>(reinterpret_cast<uintptr_t>(reader));
}

extern "C" JNIEXPORT jobject JNICALL
Java_org_westlake_probe_media_MainActivity_nativeGetAospSurface(JNIEnv* env, jclass /*cls*/, jlong handle) {
    auto* reader = reinterpret_cast<AImageReader*>(static_cast<uintptr_t>(handle));
    if (!reader) return nullptr;
    ANativeWindow* win = nullptr;
    media_status_t st = AImageReader_getWindow(reader, &win);
    if (st != AMEDIA_OK || !win) {
        return nullptr;
    }
    return ANativeWindow_toSurface(env, win);
}

extern "C" JNIEXPORT void JNICALL
Java_org_westlake_probe_media_MainActivity_nativeDestroyAospImageReader(JNIEnv* /*env*/, jclass /*cls*/, jlong handle) {
    auto* reader = reinterpret_cast<AImageReader*>(static_cast<uintptr_t>(handle));
    if (reader) {
        AImageReader_delete(reader);
    }
}

namespace {
struct Rc61AAudioCtx {
    double phase = 0.0;
    double step = 0.0;
    std::atomic<int32_t> callbacks{0};
    std::atomic<int64_t> frames{0};
};

static aaudio_data_callback_result_t rc61Callback(
        AAudioStream* /*s*/, void* userData, void* audioData, int32_t numFrames) {
    auto* ctx = static_cast<Rc61AAudioCtx*>(userData);
    float* out = static_cast<float*>(audioData);
    for (int32_t i = 0; i < numFrames; ++i) {
        // Low-amplitude 440 Hz tone (inaudible/gentle during automated L2 cert, non-zero PCM).
        float v = 0.02f * sinf(static_cast<float>(ctx->phase));
        out[2 * i] = v;
        out[2 * i + 1] = v;
        ctx->phase += ctx->step;
        if (ctx->phase > 6.283185307179586) ctx->phase -= 6.283185307179586;
    }
    ctx->callbacks.fetch_add(1);
    ctx->frames.fetch_add(numFrames);
    return AAUDIO_CALLBACK_RESULT_CONTINUE;
}

static int64_t rc61NowUs() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<int64_t>(ts.tv_sec) * 1000000LL + ts.tv_nsec / 1000LL;
}
}  // namespace

// RC-61 ratchet: drives a real AAudio callback stream (44.1 kHz F32LE stereo) for 1.5 s
// and verifies zero XRuns and full frame delivery (ratio >= 0.90). Before RC-61,
// OhAudioTrack::consumerLoop() held cblk across blocking OH Write and injected instant
// zero-silence spans, dropping delivery ratio to ~0.42 with ~17 xruns / 61% zero data.
extern "C" JNIEXPORT jstring JNICALL
Java_org_westlake_probe_media_MainActivity_nativeTestRc61AAudioContinuity(JNIEnv* env, jclass /*cls*/) {
    AAudioStreamBuilder* b = nullptr;
    AAudioStream* s = nullptr;
    aaudio_result_t r = AAudio_createStreamBuilder(&b);
    if (r != AAUDIO_OK || !b) {
        return env->NewStringUTF("FAIL:builder_err");
    }
    Rc61AAudioCtx ctx;
    ctx.step = 2.0 * M_PI * 440.0 / 44100.0;
    AAudioStreamBuilder_setDirection(b, AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSampleRate(b, 44100);
    AAudioStreamBuilder_setChannelCount(b, 2);
    AAudioStreamBuilder_setFormat(b, AAUDIO_FORMAT_PCM_FLOAT);
    AAudioStreamBuilder_setPerformanceMode(b, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
    AAudioStreamBuilder_setDataCallback(b, rc61Callback, &ctx);
    r = AAudioStreamBuilder_openStream(b, &s);
    AAudioStreamBuilder_delete(b);
    if (r != AAUDIO_OK || !s) {
        char buf[128];
        snprintf(buf, sizeof(buf), "FAIL:open_err=%d", r);
        return env->NewStringUTF(buf);
    }
    int32_t rate = AAudioStream_getSampleRate(s);
    int64_t t0 = rc61NowUs();
    r = AAudioStream_requestStart(s);
    if (r != AAUDIO_OK) {
        AAudioStream_close(s);
        char buf[128];
        // On boards without an active OH speaker sink HAL (e.g. OP6T err -62980104 -> status -38),
        // OH AudioRenderer::Start fails cleanly before playback begins.
        snprintf(buf, sizeof(buf), "ABSENT:oh_sink_start_err=%d", r);
        return env->NewStringUTF(buf);
    }
    usleep(1500000);
    int32_t xruns = AAudioStream_getXRunCount(s);
    int64_t frames = ctx.frames.load();
    int32_t cbs = ctx.callbacks.load();
    int64_t elapsedUs = rc61NowUs() - t0;
    AAudioStream_requestStop(s);
    AAudioStream_close(s);

    double expected = static_cast<double>(rate) * static_cast<double>(elapsedUs) / 1000000.0;
    double ratio = (expected > 0.0) ? (static_cast<double>(frames) / expected) : 0.0;
    char msg[256];
    if (xruns > 0 || ratio < 0.90) {
        snprintf(msg, sizeof(msg), "FAIL:rate=%d cb=%d frames=%lld ratio=%.2f xruns=%d",
                 rate, cbs, static_cast<long long>(frames), ratio, xruns);
    } else {
        snprintf(msg, sizeof(msg), "PASS:rate=%d cb=%d frames=%lld ratio=%.2f xruns=%d",
                 rate, cbs, static_cast<long long>(frames), ratio, xruns);
    }
    return env->NewStringUTF(msg);
}

namespace {
struct StutterGateAAudioCtx {
    double phase = 0.0;
    double step = 0.0;
    std::atomic<int32_t> callbacks{0};
    std::atomic<int64_t> frames{0};
    std::atomic<int64_t> lastCbUs{0};
    std::atomic<int64_t> maxCbGapUs{0};
};

static aaudio_data_callback_result_t stutterGateAAudioCb(
        AAudioStream* /*s*/, void* userData, void* audioData, int32_t numFrames) {
    auto* ctx = static_cast<StutterGateAAudioCtx*>(userData);
    int64_t now = rc61NowUs();
    int64_t prev = ctx->lastCbUs.exchange(now);
    if (prev > 0) {
        int64_t gap = now - prev;
        int64_t curMax = ctx->maxCbGapUs.load();
        while (gap > curMax && !ctx->maxCbGapUs.compare_exchange_weak(curMax, gap)) {}
    }
    float* out = static_cast<float*>(audioData);
    for (int32_t i = 0; i < numFrames; ++i) {
        float v = 0.02f * sinf(static_cast<float>(ctx->phase));
        out[2 * i] = v;
        out[2 * i + 1] = v;
        ctx->phase += ctx->step;
        if (ctx->phase > 6.283185307179586) ctx->phase -= 6.283185307179586;
    }
    ctx->callbacks.fetch_add(1);
    ctx->frames.fetch_add(numFrames);
    return AAUDIO_CALLBACK_RESULT_CONTINUE;
}

static void runSingleAAudioStutterRate(int32_t targetRate, char* out, size_t outCap, bool* passedOut) {
    *passedOut = false;
    AAudioStreamBuilder* b = nullptr;
    AAudioStream* s = nullptr;
    aaudio_result_t r = AAudio_createStreamBuilder(&b);
    if (r != AAUDIO_OK || !b) {
        snprintf(out, outCap, "FAIL(builder=%d)", r);
        return;
    }
    StutterGateAAudioCtx ctx;
    ctx.step = 2.0 * M_PI * 440.0 / static_cast<double>(targetRate);
    AAudioStreamBuilder_setDirection(b, AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSampleRate(b, targetRate);
    AAudioStreamBuilder_setChannelCount(b, 2);
    AAudioStreamBuilder_setFormat(b, AAUDIO_FORMAT_PCM_FLOAT);
    AAudioStreamBuilder_setPerformanceMode(b, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
    AAudioStreamBuilder_setDataCallback(b, stutterGateAAudioCb, &ctx);
    r = AAudioStreamBuilder_openStream(b, &s);
    AAudioStreamBuilder_delete(b);
    if (r != AAUDIO_OK || !s) {
        snprintf(out, outCap, "FAIL(open=%d)", r);
        return;
    }
    int32_t actualRate = AAudioStream_getSampleRate(s);
    int32_t burst = AAudioStream_getFramesPerBurst(s);
    int32_t cap = AAudioStream_getBufferCapacityInFrames(s);
    int64_t t0 = rc61NowUs();
    r = AAudioStream_requestStart(s);
    if (r != AAUDIO_OK) {
        AAudioStream_close(s);
        snprintf(out, outCap, "FAIL(start=%d,rate=%d,burst=%d,cap=%d)", r, actualRate, burst, cap);
        return;
    }
    int64_t prevRead = AAudioStream_getFramesRead(s);
    int64_t lastReadAdvUs = t0;
    int64_t maxReadStallUs = 0;
    for (int step = 0; step < 80; ++step) { // 80 * 25 ms = 2000 ms
        usleep(25000);
        int64_t now = rc61NowUs();
        int64_t rd = AAudioStream_getFramesRead(s);
        if (rd > prevRead) {
            int64_t gap = now - lastReadAdvUs;
            if (gap > maxReadStallUs) maxReadStallUs = gap;
            prevRead = rd;
            lastReadAdvUs = now;
        } else {
            int64_t gap = now - lastReadAdvUs;
            if (gap > maxReadStallUs) maxReadStallUs = gap;
        }
    }
    int64_t elapsedUs = rc61NowUs() - t0;
    int32_t xruns = AAudioStream_getXRunCount(s);
    int64_t cbFrames = ctx.frames.load();
    int32_t cbs = ctx.callbacks.load();
    int64_t maxCbGapMs = ctx.maxCbGapUs.load() / 1000;
    int64_t maxReadStallMs = maxReadStallUs / 1000;
    AAudioStream_requestStop(s);
    AAudioStream_close(s);

    double expected = static_cast<double>(actualRate) * static_cast<double>(elapsedUs) / 1000000.0;
    double ratio = (expected > 0.0) ? (static_cast<double>(cbFrames) / expected) : 0.0;
    bool ok = (xruns == 0) && (ratio >= 0.90 && ratio <= 1.10) && (maxCbGapMs <= 100) && (cbs > 0);
    *passedOut = ok;
    snprintf(out, outCap, "%s(rate=%d,burst=%d,cap=%d,cb=%d,ratio=%.2f,xruns=%d,maxCbGap=%lldms,maxRdStall=%lldms)",
             ok ? "OK" : "FAIL", actualRate, burst, cap, cbs, ratio, xruns,
             static_cast<long long>(maxCbGapMs), static_cast<long long>(maxReadStallMs));
}
}  // namespace

extern "C" JNIEXPORT jstring JNICALL
Java_org_westlake_probe_media_MainActivity_nativeTestAudio44100And48000AAudio(JNIEnv* env, jclass /*cls*/) {
    void* h = dlopen("libaaudio.so", RTLD_NOW);
    if (!h) {
        return env->NewStringUTF("ABSENT:libaaudio_not_present");
    }
    dlclose(h);

    char r48[256] = {};
    char r44[256] = {};
    bool ok48 = false;
    bool ok44 = false;
    runSingleAAudioStutterRate(48000, r48, sizeof(r48), &ok48);
    runSingleAAudioStutterRate(44100, r44, sizeof(r44), &ok44);

    char combined[600];
    snprintf(combined, sizeof(combined), "%s:48k=%s,44.1k=%s",
             (ok48 && ok44) ? "PASS" : "FAIL", r48, r44);
    return env->NewStringUTF(combined);
}
