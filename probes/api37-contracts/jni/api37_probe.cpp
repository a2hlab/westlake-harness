#include <dlfcn.h>
#include <errno.h>
#include <jni.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <android/api-level.h>

static int has_sym(const char* name) {
    dlerror();
    void* p = dlsym(RTLD_DEFAULT, name);
    return p != NULL ? 1 : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_org_westlake_probe_api37_MainActivity_nativeDeviceApiLevel(JNIEnv*, jclass) {
    return (jint)android_get_device_api_level();
}

extern "C" JNIEXPORT jstring JNICALL
Java_org_westlake_probe_api37_MainActivity_nativeCheckLibc36(JNIEnv* env, jclass) {
    const char* syms[] = {
        "qsort_r",
        "sig2str",
        "str2sig",
        "lchmod",
        "pthread_getaffinity_np",
        "pthread_setaffinity_np",
        "mseal",
    };
    const int n = (int)(sizeof(syms) / sizeof(syms[0]));
    int found = 0;
    char missing[256] = {0};
    size_t mpos = 0;
    for (int i = 0; i < n; i++) {
        if (has_sym(syms[i])) {
            found++;
        } else {
            int w = snprintf(missing + mpos, sizeof(missing) - mpos, "%s%s", mpos ? "," : "", syms[i]);
            if (w > 0 && mpos + (size_t)w < sizeof(missing)) mpos += (size_t)w;
        }
    }

    char sig_check[64] = "no_sig2str";
    typedef int (*sig2str_fn)(int, char*);
    sig2str_fn fn = (sig2str_fn)dlsym(RTLD_DEFAULT, "sig2str");
    if (fn != NULL) {
        char sbuf[32] = {0};
        int rc = fn(SIGUSR1, sbuf);
        snprintf(sig_check, sizeof(sig_check), "sig2str(USR1)=%d:%s", rc, sbuf);
    }

    char out[512];
    snprintf(out, sizeof(out), "%s found=%d/%d missing=[%s] %s",
             (found == n) ? "PASS" : "FAIL",
             found, n, missing, sig_check);
    return env->NewStringUTF(out);
}

extern "C" JNIEXPORT jstring JNICALL
Java_org_westlake_probe_api37_MainActivity_nativeCheckLibc37(JNIEnv* env, jclass) {
    const char* syms[] = {
        "sched_getattr",
        "sched_setattr",
    };
    const int n = (int)(sizeof(syms) / sizeof(syms[0]));
    int found = 0;
    char missing[128] = {0};
    size_t mpos = 0;
    for (int i = 0; i < n; i++) {
        if (has_sym(syms[i])) {
            found++;
        } else {
            int w = snprintf(missing + mpos, sizeof(missing) - mpos, "%s%s", mpos ? "," : "", syms[i]);
            if (w > 0 && mpos + (size_t)w < sizeof(missing)) mpos += (size_t)w;
        }
    }
    // Bionic AOSP 17 defines _SC_NSIG = 0x00a4 (164)
    errno = 0;
    long nsig = sysconf(164);
    int nsig_err = errno;
    long pagesz = sysconf(_SC_PAGESIZE);

    char out[384];
    snprintf(out, sizeof(out), "%s found=%d/%d missing=[%s] sc_nsig=%ld(err=%d) pagesz=%ld",
             (found == n) ? "PASS" : "FAIL",
             found, n, missing, nsig, nsig_err, pagesz);
    return env->NewStringUTF(out);
}
