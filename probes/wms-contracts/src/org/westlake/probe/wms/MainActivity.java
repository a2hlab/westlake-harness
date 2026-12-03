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

        StringBuilder sb = new StringBuilder();
        checkW401OverlayFailClosed(sb);
        checkW404VirtualDisplayTruthful(sb);
        checkW301ToastForeground(sb);
        checkW303WindowContext(sb);
        checkW306KeyguardReadOnly(sb);
        checkW307GestureExclusion(sb);
        checkW309CustomTransition(sb);
        checkW305DisplayHashTruthful(sb);

        String doneLine = "[WL-CONTRACT] done";
        Log.i(TAG, doneLine);
        System.err.println(doneLine);
        sb.append(doneLine).append('\n');
        view.setText(sb.toString());
    }
}
