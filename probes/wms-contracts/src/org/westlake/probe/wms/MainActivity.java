package org.westlake.probe.wms;

import android.app.Activity;
import android.app.ActivityOptions;
import android.app.KeyguardManager;
import android.content.Context;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.widget.TextView;
import android.widget.Toast;

import java.util.Collections;

/**
 * Layer 2 WMS Route-C convergence contract probe (ADR-0010 + Bridge WMS 14-class spec).
 *
 * Verifies truthful degradation (no silent lying-log stubs, no crashes) across:
 *   - W4-01 (SYSTEM_ALERT_WINDOW / W-17c ungranted overlay fail-closed)
 *   - W4-04 (VirtualDisplay T5 truthful unsupported or real display)
 *   - W3-01 / W3-02 (Toast foreground creation & show safety)
 *   - W3-03 (WindowContext API 30+ non-Activity behavior)
 *   - W3-04 / W3-05 (TrustedPresentation / DisplayHash truthful status)
 *   - W3-06 (KeyguardManager read-only state safety)
 *   - W3-07 (setSystemGestureExclusionRects safe residual handling)
 *   - W3-09 (ActivityOptions.makeCustomAnimation safe residual handling)
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";
    private static final int REQ_RC52 = 5201;

    private StringBuilder mProbeSb;
    private TextView mProbeView;
    private boolean mRc52Done;
    private Runnable mRc52Timeout;
    private final android.os.Handler mMainHandler =
            new android.os.Handler(android.os.Looper.getMainLooper());

    private void emit(String name, String outcome, String detail, StringBuilder sb) {
        String line = "[WL-CONTRACT] " + name + " " + outcome
                + (detail == null || detail.isEmpty() ? "" : " " + detail);
        Log.i(TAG, line);
        System.err.println(line);
        sb.append(line).append('\n');
    }

    private void checkW401OverlayFailClosed(StringBuilder sb) {
        try {
            boolean canDraw = Settings.canDrawOverlays(this);
            if (canDraw) {
                emit("wms:w4-01-overlay-failclosed", "FAIL",
                        "canDrawOverlays=true without SYSTEM_ALERT_WINDOW permission or user grant", sb);
                return;
            }
            WindowManager wm = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
            View overlay = new View(this);
            WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                    64, 64,
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                    PixelFormat.TRANSLUCENT);
            try {
                wm.addView(overlay, lp);
                // If addView silently succeeded without permission, that violates W-17c / TCB gate!
                try { wm.removeViewImmediate(overlay); } catch (Throwable ignored) {}
                emit("wms:w4-01-overlay-failclosed", "FAIL",
                        "canDrawOverlays=false yet addView(TYPE_APPLICATION_OVERLAY) succeeded (lying/bypass)", sb);
            } catch (WindowManager.BadTokenException | SecurityException | IllegalArgumentException expected) {
                emit("wms:w4-01-overlay-failclosed", "PASS",
                        "canDrawOverlays=false addView_rejected=" + expected.getClass().getSimpleName(), sb);
            }
        } catch (Throwable t) {
            emit("wms:w4-01-overlay-failclosed", "FAIL",
                    "unexpected " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW404VirtualDisplayTruthful(StringBuilder sb) {
        try {
            DisplayManager dm = (DisplayManager) getSystemService(Context.DISPLAY_SERVICE);
            if (dm == null) {
                emit("wms:w4-04-virtual-display-truthful", "ABSENT", "DisplayManager service null", sb);
                return;
            }
            try {
                VirtualDisplay vd = dm.createVirtualDisplay(
                        "wl-wms-probe-vd", 128, 128, 160, null, 0);
                if (vd == null) {
                    emit("wms:w4-04-virtual-display-truthful", "ABSENT",
                            "createVirtualDisplay returned null (truthful T5 unsupported)", sb);
                } else {
                    int displayId = vd.getDisplay() != null ? vd.getDisplay().getDisplayId() : -1;
                    vd.release();
                    if (displayId <= 0) {
                        emit("wms:w4-04-virtual-display-truthful", "FAIL",
                                "lying stub: non-null VirtualDisplay with invalid displayId=" + displayId, sb);
                    } else {
                        emit("wms:w4-04-virtual-display-truthful", "PASS",
                                "real displayId=" + displayId + " released=OK", sb);
                    }
                }
            } catch (UnsupportedOperationException | SecurityException expected) {
                emit("wms:w4-04-virtual-display-truthful", "ABSENT",
                        "truthful rejection=" + expected.getClass().getSimpleName(), sb);
            }
        } catch (Throwable t) {
            emit("wms:w4-04-virtual-display-truthful", "FAIL",
                    "unexpected " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW301ToastForeground(StringBuilder sb) {
        try {
            Toast toast = Toast.makeText(this, "wl-wms-toast", Toast.LENGTH_SHORT);
            toast.show();
            toast.cancel();
            emit("wms:w3-01-toast-foreground-safe", "PASS", "makeText+show+cancel=OK", sb);
        } catch (Throwable t) {
            emit("wms:w3-01-toast-foreground-safe", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW303WindowContext(StringBuilder sb) {
        if (Build.VERSION.SDK_INT < 30) {
            emit("wms:w3-03-window-context-truthful", "ABSENT", "sdk=" + Build.VERSION.SDK_INT + "<30", sb);
            return;
        }
        try {
            Context wc = createWindowContext(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, null);
            if (wc == null) {
                emit("wms:w3-03-window-context-truthful", "ABSENT", "createWindowContext returned null", sb);
            } else {
                boolean hasWm = wc.getSystemService(Context.WINDOW_SERVICE) != null;
                emit("wms:w3-03-window-context-truthful", "PASS",
                        "windowContext=nonnull hasWindowService=" + hasWm, sb);
            }
        } catch (UnsupportedOperationException | IllegalStateException | SecurityException e) {
            emit("wms:w3-03-window-context-truthful", "ABSENT",
                    "truthful exception=" + e.getClass().getSimpleName(), sb);
        } catch (Throwable t) {
            emit("wms:w3-03-window-context-truthful", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW306KeyguardReadOnly(StringBuilder sb) {
        try {
            KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
            if (km == null) {
                emit("wms:w3-06-keyguard-readonly-safe", "ABSENT", "KeyguardManager null", sb);
                return;
            }
            boolean locked = km.isKeyguardLocked();
            boolean secure = km.isDeviceSecure();
            emit("wms:w3-06-keyguard-readonly-safe", "PASS",
                    "isKeyguardLocked=" + locked + " isDeviceSecure=" + secure, sb);
        } catch (Throwable t) {
            emit("wms:w3-06-keyguard-readonly-safe", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW307GestureExclusion(StringBuilder sb) {
        try {
            if (Build.VERSION.SDK_INT < 29) {
                emit("wms:w3-07-gesture-exclusion-safe", "ABSENT", "sdk<29", sb);
                return;
            }
            View decor = getWindow().getDecorView();
            decor.setSystemGestureExclusionRects(Collections.singletonList(new Rect(0, 200, 40, 400)));
            int count = decor.getSystemGestureExclusionRects().size();
            emit("wms:w3-07-gesture-exclusion-safe", "PASS", "rects_stored=" + count, sb);
        } catch (Throwable t) {
            emit("wms:w3-07-gesture-exclusion-safe", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW309CustomTransition(StringBuilder sb) {
        try {
            ActivityOptions opts = ActivityOptions.makeCustomAnimation(
                    this, android.R.anim.fade_in, android.R.anim.fade_out);
            Bundle b = opts != null ? opts.toBundle() : null;
            if (b == null) {
                emit("wms:w3-09-custom-transition-safe", "FAIL", "makeCustomAnimation bundle null", sb);
            } else {
                emit("wms:w3-09-custom-transition-safe", "PASS", "bundle_keys=" + b.size(), sb);
            }
        } catch (Throwable t) {
            emit("wms:w3-09-custom-transition-safe", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkW305DisplayHashTruthful(StringBuilder sb) {
        if (Build.VERSION.SDK_INT < 31) {
            emit("wms:w3-05-display-hash-truthful", "ABSENT", "sdk<31", sb);
            return;
        }
        try {
            Object dhm = getSystemService("display_hash");
            if (dhm == null) {
                emit("wms:w3-05-display-hash-truthful", "ABSENT", "display_hash service truthfully absent", sb);
            } else {
                emit("wms:w3-05-display-hash-truthful", "PASS",
                        "service=" + dhm.getClass().getSimpleName(), sb);
            }
        } catch (Throwable t) {
            emit("wms:w3-05-display-hash-truthful", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setPadding(32, 64, 32, 32);
        view.setText("Running Westlake WMS Route-C contracts probe...");
        setContentView(view);

        final StringBuilder sb = new StringBuilder();
        checkW401OverlayFailClosed(sb);
        checkW404VirtualDisplayTruthful(sb);
        checkW301ToastForeground(sb);
        checkW303WindowContext(sb);
        checkW306KeyguardReadOnly(sb);
        checkW307GestureExclusion(sb);
        checkW309CustomTransition(sb);
        checkW305DisplayHashTruthful(sb);
        // RC-51 ratchet: Display.getHdrCapabilities() must never return null (AOSP contract;
        // Amazon Prime Video dereferences getHdrCapabilities().getSupportedHdrTypes() directly).
        try {
            android.view.Display disp = getWindowManager().getDefaultDisplay();
            android.view.Display.HdrCapabilities hdr = disp == null ? null : disp.getHdrCapabilities();
            if (hdr == null) {
                emit("wms:display-hdr-capabilities-nonnull", "FAIL", "Display.getHdrCapabilities() returned null (RC-51)", sb);
            } else {
                int[] types = hdr.getSupportedHdrTypes();
                emit("wms:display-hdr-capabilities-nonnull", "PASS",
                        "hdrCapabilities non-null types=" + (types == null ? -1 : types.length), sb);
            }
        } catch (Throwable t) {
            emit("wms:display-hdr-capabilities-nonnull", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }

        // RC-47 ratchet: launch a separate-session Theme.NoDisplay trampoline that
        // calls finish() in onCreate() before adding any window; verify this
        // Activity regains focus cleanly without a stuck SceneBoard placeholder.
        HeadlessFinishActivity.sCreated = new java.util.concurrent.CountDownLatch(1);
        final android.os.Handler h = new android.os.Handler(android.os.Looper.getMainLooper());
        h.postDelayed(() -> {
            try {
                android.content.Intent i = new android.content.Intent(this, HeadlessFinishActivity.class);
                i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
            } catch (Throwable t) {
                emit("wms:rc47-headless-finish", "FAIL", "startActivity threw " + t, sb);
                finishProbe(sb, view);
                return;
            }
            new Thread(() -> {
                try {
                    boolean ran = HeadlessFinishActivity.sCreated.await(4, java.util.concurrent.TimeUnit.SECONDS);
                    if (!ran) {
                        h.post(() -> {
                            emit("wms:rc47-headless-finish", "FAIL", "HeadlessFinishActivity never entered onCreate", sb);
                            finishProbe(sb, view);
                        });
                        return;
                    }
                    long deadline = android.os.SystemClock.uptimeMillis() + 4000;
                    boolean focused = false;
                    while (android.os.SystemClock.uptimeMillis() < deadline) {
                        Thread.sleep(150);
                        if (hasWindowFocus()) {
                            focused = true;
                            break;
                        }
                    }
                    final boolean ok = focused;
                    h.post(() -> {
                        if (ok) {
                            emit("wms:rc47-headless-finish", "PASS",
                                    "headless trampoline finished before addView; caller regained focus", sb);
                        } else {
                            emit("wms:rc47-headless-finish", "FAIL",
                                    "caller did not regain window focus after headless finish (stuck SceneSession)", sb);
                        }
                        runRc52CrossProcessResult(sb, view);
                    });
                } catch (Throwable t) {
                    h.post(() -> {
                        emit("wms:rc47-headless-finish", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
                        runRc52CrossProcessResult(sb, view);
                    });
                }
            }, "rc47-watch").start();
        }, 400);
    }

    private void runRc52CrossProcessResult(StringBuilder sb, TextView view) {
        mProbeSb = sb;
        mProbeView = view;
        mRc52Done = false;
        mRc52Timeout = () -> {
            if (!mRc52Done) {
                mRc52Done = true;
                emit("wms:rc52-cross-process-result", "FAIL",
                        "timed out waiting for cross-process onActivityResult (5000ms)", sb);
                runRc54TrampolineSplash(sb, view);
            }
        };
        mMainHandler.postDelayed(mRc52Timeout, 5000);
        try {
            android.content.Intent i = new android.content.Intent(this, CrossProcessResultActivity.class);
            i.putExtra(CrossProcessResultActivity.EXTRA_ECHO, "ping52");
            android.app.PendingIntent pi = android.app.PendingIntent.getActivity(
                    this, REQ_RC52, i,
                    android.app.PendingIntent.FLAG_UPDATE_CURRENT | android.app.PendingIntent.FLAG_IMMUTABLE);
            startIntentSenderForResult(pi.getIntentSender(), REQ_RC52, null, 0, 0, 0);
        } catch (Throwable t) {
            mMainHandler.removeCallbacks(mRc52Timeout);
            mRc52Done = true;
            emit("wms:rc52-cross-process-result", "FAIL",
                    "startIntentSenderForResult threw " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            finishProbe(sb, view);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, android.content.Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_RC52 && !mRc52Done) {
            mRc52Done = true;
            if (mRc52Timeout != null) mMainHandler.removeCallbacks(mRc52Timeout);
            String echo = data != null ? data.getStringExtra(CrossProcessResultActivity.EXTRA_ECHO) : null;
            int myPid = android.os.Process.myPid();
            boolean ok = resultCode == Activity.RESULT_OK
                    && echo != null
                    && echo.startsWith("ping52:pid=");
            if (ok) {
                emit("wms:rc52-cross-process-result", "PASS",
                        "startIntentSenderForResult RESULT_OK delivered echo=" + echo + " callerPid=" + myPid, mProbeSb);
            } else {
                emit("wms:rc52-cross-process-result", "FAIL",
                        "unexpected resultCode=" + resultCode + " echo=" + echo + " callerPid=" + myPid, mProbeSb);
            }
            runRc54TrampolineSplash(mProbeSb, mProbeView);
        }
    }

    private void runRc54TrampolineSplash(StringBuilder sb, TextView view) {
        TrampolineTargetActivity.sDrawnLatch = new java.util.concurrent.CountDownLatch(1);
        TrampolineTargetActivity.sFocused = false;
        try {
            android.content.Intent i = new android.content.Intent(this, TrampolineSplashActivity.class);
            i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Throwable t) {
            emit("wms:rc54-trampoline-splash", "FAIL",
                    "startActivity threw " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            finishProbe(sb, view);
            return;
        }
        new Thread(() -> {
            try {
                boolean drawn = TrampolineTargetActivity.sDrawnLatch.await(5, java.util.concurrent.TimeUnit.SECONDS);
                boolean targetFocused = TrampolineTargetActivity.sFocused;
                long deadline = android.os.SystemClock.uptimeMillis() + 3000;
                boolean callerRegained = false;
                while (android.os.SystemClock.uptimeMillis() < deadline) {
                    Thread.sleep(150);
                    if (hasWindowFocus()) {
                        callerRegained = true;
                        break;
                    }
                }
                final boolean ok = drawn && callerRegained;
                final String detail = "drawn=" + drawn + " targetFocused=" + targetFocused
                        + " callerRegained=" + callerRegained;
                mMainHandler.post(() -> {
                    emit("wms:rc54-trampoline-splash", ok ? "PASS" : "FAIL", detail, sb);
                    runRc56RelaunchPreserveFalse(sb, view);
                });
            } catch (Throwable t) {
                mMainHandler.post(() -> {
                    emit("wms:rc54-trampoline-splash", "FAIL",
                            t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
                    runRc56RelaunchPreserveFalse(sb, view);
                });
            }
        }, "rc54-watch").start();
    }

    private void runRc56RelaunchPreserveFalse(StringBuilder sb, TextView view) {
        // RC-56 ratchet: exercise the exact preserveWindow=false relaunch window
        // teardown + re-add sequence on MainActivity's live OH SceneSession:
        //   1) WindowManager.removeViewImmediate(oldDecor) while Activity is NOT destroying
        //      (before RC-56, WindowSessionAdapter.remove() called nativeDestroySession(),
        //      leaving OH SceneSession in state=3 while erasing C++ sessions_).
        //   2) WindowManager.addView(newRoot, baseAppLp) on the SAME ActivityToken
        //      (before RC-56, connectMainSession failed with wsErr=1005 ->
        //      ADD_INVALID_DISPLAY -> WindowManager.InvalidDisplayException).
        final android.view.WindowManager wm = getWindowManager();
        final android.view.View oldDecor = getWindow().getDecorView();
        final android.view.WindowManager.LayoutParams lp = new android.view.WindowManager.LayoutParams();
        lp.copyFrom(getWindow().getAttributes());
        lp.type = android.view.WindowManager.LayoutParams.TYPE_BASE_APPLICATION;

        final TextView replacement = new TextView(this);
        replacement.setBackgroundColor(android.graphics.Color.rgb(20, 120, 70));
        replacement.setTextColor(android.graphics.Color.WHITE);
        replacement.setText("RC-56 replacement main window");

        final java.util.concurrent.CountDownLatch drawnLatch = new java.util.concurrent.CountDownLatch(1);
        final boolean[] drew = new boolean[1];
        replacement.getViewTreeObserver().addOnDrawListener(() -> {
            if (!drew[0]) {
                drew[0] = true;
                drawnLatch.countDown();
            }
        });

        try {
            wm.removeViewImmediate(oldDecor);
            wm.addView(replacement, lp);
        } catch (Throwable t) {
            emit("wms:rc56-relaunch-preserve-window-false", "FAIL",
                    "remove+readd threw " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            finishProbe(sb, view);
            return;
        }

        new Thread(() -> {
            try {
                boolean drawn = drawnLatch.await(5, java.util.concurrent.TimeUnit.SECONDS);
                final boolean ok = drawn;
                final String detail = "removedAndReadded=true drawn=" + drawn + " sameActivityToken=true";
                mMainHandler.post(() -> {
                    emit("wms:rc56-relaunch-preserve-window-false", ok ? "PASS" : "FAIL", detail, sb);
                    runRc72SingleTopInitNewIntent(sb, replacement);
                });
            } catch (Throwable t) {
                mMainHandler.post(() -> {
                    emit("wms:rc56-relaunch-preserve-window-false", "FAIL",
                            t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
                    runRc72SingleTopInitNewIntent(sb, replacement);
                });
            }
        }, "rc56-watch").start();
    }

    private void runRc72SingleTopInitNewIntent(StringBuilder sb, TextView view) {
        SingleTopInitActivity.sNewIntentLatch = new java.util.concurrent.CountDownLatch(1);
        SingleTopInitActivity.sReceivedTag = null;
        try {
            android.content.Intent i = new android.content.Intent(this, SingleTopInitActivity.class);
            i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Throwable t) {
            emit("wms:rc72-singletop-newintent-during-init", "FAIL",
                    "startActivity threw " + t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            finishProbe(sb, view);
            return;
        }
        new Thread(() -> {
            try {
                boolean got = SingleTopInitActivity.sNewIntentLatch.await(5, java.util.concurrent.TimeUnit.SECONDS);
                String tag = SingleTopInitActivity.sReceivedTag;
                final boolean ok = got && "delivered".equals(tag);
                final String detail = "delivered=" + got + " tag=" + tag;
                mMainHandler.post(() -> {
                    emit("wms:rc72-singletop-newintent-during-init", ok ? "PASS" : "FAIL", detail, sb);
                    finishProbe(sb, view);
                });
            } catch (Throwable t) {
                mMainHandler.post(() -> {
                    emit("wms:rc72-singletop-newintent-during-init", "FAIL",
                            t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
                    finishProbe(sb, view);
                });
            }
        }, "rc72-watch").start();
    }

    private void finishProbe(StringBuilder sb, TextView view) {
        String doneLine = "[WL-CONTRACT] done";
        Log.i(TAG, doneLine);
        System.err.println(doneLine);
        sb.append(doneLine).append('\n');
        view.setText(sb.toString());
    }
}
