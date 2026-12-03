#include <jni.h>

extern "C" JNIEXPORT jint JNICALL
Java_org_westlake_probe_api37_MainActivity_nativeDclPing(JNIEnv*, jclass) {
    return 42;
}
