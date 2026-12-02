package org.westlake.probe.bionic;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Layer 2 Bionic/NDK ABI & curated bionic-unit-tests JNI runner (ADR-0010 L2.2).
 * Uses named classes (no anonymous classes inside lambdas) for d8 8.2 compatibility.
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";

    static {
        System.loadLibrary("bionicconformance");
    }

    private static native void nativeResetCounter();
    private static synchronized native int nativeLockedIncrement();
    private static native int nativeReadCounter();
    private static native String runNativeContracts(String cacheDir, String excludePatterns);

    private static final class SyncJniWorker implements Runnable {
        private final int iters;
        private final CountDownLatch done;

        SyncJniWorker(int iters, CountDownLatch done) {
            this.iters = iters;
            this.done = done;
        }

        @Override
        public void run() {
            try {
                for (int i = 0; i < iters; i++) {
                    nativeLockedIncrement();
                }
            } finally {
                done.countDown();
            }
        }
    }

    private void emit(String name, String outcome, String detail, StringBuilder summary) {
        String line = "[WL-CONTRACT] " + name + " " + outcome
                + (detail == null || detail.isEmpty() ? "" : " " + detail);
        Log.i(TAG, line);
        System.err.println(line);
        summary.append(line).append('\n');
    }

    private String loadExcludePatterns() {
        try {
            InputStream in = getAssets().open("bionic_exclude_patterns.txt");
            try {
                BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
                StringBuilder sb = new StringBuilder();
                String line;
                while ((line = br.readLine()) != null) {
                    String trimmed = line.trim();
                    if (!trimmed.isEmpty() && !trimmed.startsWith("#")) {
                        if (sb.length() > 0) sb.append(':');
                        sb.append(trimmed);
                    }
                }
                return sb.toString();
            } finally {
                in.close();
            }
        } catch (Throwable ignored) {
            return "";
        }
    }

    private void checkSynchronizedNativeMethod(StringBuilder summary) {
        final int threads = 8;
        final int iters = 5000;
        nativeResetCounter();
        CountDownLatch done = new CountDownLatch(threads);
        for (int i = 0; i < threads; i++) {
            new Thread(new SyncJniWorker(iters, done), "wl-sync-jni-" + i).start();
        }
        try {
            if (!done.await(15, TimeUnit.SECONDS)) {
                emit("bionic:jni-synchronized-native-method", "FAIL", "timeout waiting for workers", summary);
                return;
            }
        } catch (InterruptedException e) {
            emit("bionic:jni-synchronized-native-method", "FAIL", "interrupted", summary);
            return;
        }
        int total = nativeReadCounter();
        int expected = threads * iters;
        if (total != expected) {
            emit("bionic:jni-synchronized-native-method", "FAIL",
                    "threads=" + threads + " total=" + total + " expected=" + expected
                            + " lost=" + (expected - total), summary);
        } else {
            emit("bionic:jni-synchronized-native-method", "PASS",
                    "threads=" + threads + " total=" + total + " lost=0", summary);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setPadding(32, 64, 32, 32);
        view.setText("Running Westlake bionic-conformance probe...");
        setContentView(view);

        StringBuilder summary = new StringBuilder();
        try {
            checkSynchronizedNativeMethod(summary);
            String excludePatterns = loadExcludePatterns();
            String cacheDir = getCacheDir().getAbsolutePath();
            String raw = runNativeContracts(cacheDir, excludePatterns);
            if (raw == null || raw.isEmpty()) {
                emit("bionic:runner", "FAIL", "empty native contract output", summary);
            } else {
                String[] lines = raw.split("\n");
                for (String row : lines) {
                    if (row.trim().isEmpty()) continue;
                    String[] parts = row.split("\t", 3);
                    if (parts.length >= 2) {
                        emit(parts[0], parts[1], parts.length >= 3 ? parts[2] : "", summary);
                    }
                }
            }
        } catch (Throwable t) {
            emit("bionic:runner", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), summary);
        }

        String doneLine = "[WL-CONTRACT] done";
        Log.i(TAG, doneLine);
        System.err.println(doneLine);
        summary.append(doneLine).append('\n');
        view.setText(summary.toString());
    }
}
