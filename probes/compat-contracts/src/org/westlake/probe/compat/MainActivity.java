package org.westlake.probe.compat;

import android.app.Activity;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.FeatureInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.Choreographer;
import android.widget.TextView;

import java.io.File;
import java.io.OutputStream;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Six deterministic compatibility-contract checks ratcheting real Westlake/nanhaiplus fixes:
 *   1. pm:cross-pkg-locate-apk
 *   2. am:foreign-process-provider-dex-absent
 *   3. pm:gles-feature-info-ordering
 *   4. net:conn-jni-permission-safety
 *   5. am:foreground-half-timeout
 *   6. pm:split-apk-install-session
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";
    private static final long FOREGROUND_DEADLINE_MS = 1800L;

    private final CountDownLatch firstFrameLatch = new CountDownLatch(1);
    private volatile long activityResumeMs = 0L;
    private volatile long firstFrameMs = 0L;

    private interface Check {
        String run() throws Throwable;
    }

    /** Named subclass: d8 8.2 fails on an anonymous class declared inside a lambda. */
    private static final class NoopNetworkCallback extends ConnectivityManager.NetworkCallback {
    }

    private static final class Outcome extends Exception {
        final String kind;

        Outcome(String kind, String detail) {
            super(detail);
            this.kind = kind;
        }
    }

    private static Outcome fail(String detail) {
        return new Outcome("FAIL", detail);
    }

    private static Outcome absent(String detail) {
        return new Outcome("ABSENT", detail);
    }

    private static void line(String row, String outcome, String detail) {
        String text = "[" + TAG + "] " + row + (outcome.isEmpty() ? "" : " " + outcome)
                + (detail.isEmpty() ? "" : " " + detail);
        System.err.println(text);
        Log.i(TAG, text);
    }

    private static void check(String row, Check fn) {
        try {
            line(row, "PASS", fn.run());
        } catch (Outcome o) {
            line(row, o.kind, o.getMessage());
        } catch (Throwable t) {
            StackTraceElement[] at = t.getStackTrace();
            line(row, "FAIL", t.getClass().getName() + ": " + t.getMessage()
                    + (at.length > 0 ? " at " + at[0] : ""));
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setText("Westlake Compat Contracts Probe");
        setContentView(tv);
        Choreographer.getInstance().postFrameCallback(frameTimeNanos -> {
            if (firstFrameMs == 0L) {
                firstFrameMs = SystemClock.elapsedRealtime();
                firstFrameLatch.countDown();
            }
        });
        new Thread(this::runAll, "compat-contracts").start();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (activityResumeMs == 0L) {
            activityResumeMs = SystemClock.elapsedRealtime();
        }
    }

    private void runAll() {
        final PackageManager pm = getPackageManager();

        // 1. Foreign-process DEX-absent provider must be skipped while local in-DEX provider runs.
        check("am:foreign-process-provider-dex-absent", () -> {
            if (!LocalProbeProvider.created) {
                throw fail("LocalProbeProvider.onCreate did not run in main process");
            }
            return "main process booted with DEX-absent :notification provider skipped; LocalProbeProvider created";
        });

        // 2. Cross-package PackageManager locateApk / sourceDir lookup must resolve sibling APKs.
        check("pm:cross-pkg-locate-apk", () -> {
            ApplicationInfo selfInfo = pm.getApplicationInfo(getPackageName(), 0);
            if (selfInfo == null || selfInfo.sourceDir == null || selfInfo.sourceDir.isEmpty()) {
                throw fail("self ApplicationInfo.sourceDir is null/empty");
            }
            String[] preferred = {"com.google.android.gms", "com.android.vending", "org.westlake.probe.contracts"};
            String sibling = null;
            for (String pkg : preferred) {
                try {
                    ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
                    if (ai != null) {
                        sibling = pkg;
                        break;
                    }
                } catch (PackageManager.NameNotFoundException ignored) {
                }
            }
            if (sibling == null) {
                List<PackageInfo> installed = pm.getInstalledPackages(0);
                if (installed != null) {
                    for (PackageInfo pi : installed) {
                        if (pi != null && pi.packageName != null && !pi.packageName.equals(getPackageName())) {
                            sibling = pi.packageName;
                            break;
                        }
                    }
                }
            }
            if (sibling == null) {
                throw absent("no sibling package installed to test cross-package lookup; self=" + selfInfo.sourceDir);
            }
            ApplicationInfo target = pm.getApplicationInfo(sibling, 0);
            if (target == null || target.sourceDir == null || target.sourceDir.isEmpty()) {
                throw fail("sibling " + sibling + " ApplicationInfo.sourceDir is null/empty");
            }
            File apkFile = new File(target.sourceDir);
            if (!apkFile.exists()) {
                throw fail("sibling " + sibling + " sourceDir does not exist: " + target.sourceDir);
            }
            PackageInfo pi = pm.getPackageInfo(sibling, PackageManager.GET_SIGNING_CERTIFICATES);
            if (pi == null) {
                throw fail("sibling " + sibling + " getPackageInfo(GET_SIGNING_CERTIFICATES) returned null");
            }
            return "sibling=" + sibling + " sourceDir=" + target.sourceDir + " size=" + apkFile.length();
        });

        // 3. System available features GLES FeatureInfo ordering / null-safety contract.
        check("pm:gles-feature-info-ordering", () -> {
            FeatureInfo[] features = pm.getSystemAvailableFeatures();
            if (features == null || features.length == 0) {
                throw fail("getSystemAvailableFeatures returned null/empty");
            }
            int glesEntries = 0;
            int maxGles = 0;
            TreeSet<String> names = new TreeSet<>();
            for (FeatureInfo fi : features) {
                if (fi == null) {
                    throw fail("null FeatureInfo element inside getSystemAvailableFeatures array");
                }
                if (fi.name == null) {
                    glesEntries++;
                    if (fi.reqGlEsVersion > maxGles) {
                        maxGles = fi.reqGlEsVersion;
                    }
                } else {
                    if (fi.name.isEmpty()) {
                        throw fail("empty FeatureInfo.name in getSystemAvailableFeatures");
                    }
                    names.add(fi.name);
                }
            }
            if (glesEntries == 0 || maxGles < 0x00030000) {
                throw fail("missing GLES >= 3.0 FeatureInfo entry (glesEntries=" + glesEntries
                        + " maxGles=0x" + Integer.toHexString(maxGles) + ")");
            }
            return "total=" + features.length + " named=" + names.size()
                    + " glesEntries=" + glesEntries + " maxGles=0x" + Integer.toHexString(maxGles);
        });

        // 4. ConnectivityManager & OH_ConnJni permission safety (no SecurityException / ret=201).
        check("net:conn-jni-permission-safety", () -> {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                throw fail("ConnectivityManager is null");
            }
            Network active = cm.getActiveNetwork();
            Network[] all = cm.getAllNetworks();
            NetworkCapabilities caps = active != null ? cm.getNetworkCapabilities(active) : null;
            ConnectivityManager.NetworkCallback cb = new NoopNetworkCallback();
            NetworkRequest req = new NetworkRequest.Builder().build();
            cm.registerNetworkCallback(req, cb);
            cm.unregisterNetworkCallback(cb);
            return "active=" + (active != null) + " allCount=" + (all == null ? -1 : all.length)
                    + " hasInternet=" + (caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET));
        });

        // 5. Foreground half-timeout budget (Application.onCreate -> first Choreographer frame < 1800ms).
        check("am:foreground-half-timeout", () -> {
            boolean drew = firstFrameLatch.await(10, TimeUnit.SECONDS);
            if (!drew) {
                throw fail("first Choreographer frame did not arrive within 10s");
            }
            long start = ProbeApplication.appCreateMs > 0L ? ProbeApplication.appCreateMs : activityResumeMs;
            long toResume = activityResumeMs > 0L ? Math.max(0L, activityResumeMs - start) : -1L;
            long toFrame = Math.max(0L, firstFrameMs - start);
            if (toFrame > FOREGROUND_DEADLINE_MS) {
                throw fail("cold start to first frame took " + toFrame + "ms (> " + FOREGROUND_DEADLINE_MS
                        + "ms OH half-timeout budget, toResume=" + toResume + "ms)");
            }
            return "toResume=" + toResume + "ms toFirstFrame=" + toFrame + "ms budget=" + FOREGROUND_DEADLINE_MS + "ms";
        });

        // 6. Multi-split PackageInstaller.Session staging & cleanup contract.
        check("pm:split-apk-install-session", () -> {
            PackageInstaller installer = pm.getPackageInstaller();
            if (installer == null) {
                throw fail("PackageInstaller is null");
            }
            PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(
                    PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName("org.westlake.probe.compat.dummy");
            int sessionId = installer.createSession(params);
            try (PackageInstaller.Session session = installer.openSession(sessionId)) {
                byte[] stub = new byte[]{'P', 'K', 3, 4, 0, 0, 0, 0};
                try (OutputStream baseOut = session.openWrite("base.apk", 0, stub.length)) {
                    baseOut.write(stub);
                    session.fsync(baseOut);
                }
                try (OutputStream abiOut = session.openWrite("config.arm64_v8a.apk", 0, stub.length)) {
                    abiOut.write(stub);
                    session.fsync(abiOut);
                }
                String[] names = session.getNames();
                Set<String> seen = new HashSet<>(names == null ? Arrays.<String>asList() : Arrays.asList(names));
                if (!seen.contains("base.apk") || !seen.contains("config.arm64_v8a.apk")) {
                    throw fail("session.getNames() missing staged splits: " + seen);
                }
                return "sessionId=" + sessionId + " splits=" + seen;
            } finally {
                try {
                    installer.abandonSession(sessionId);
                } catch (Throwable ignored) {
                }
            }
        });

        line("done", "", "");
    }
}
