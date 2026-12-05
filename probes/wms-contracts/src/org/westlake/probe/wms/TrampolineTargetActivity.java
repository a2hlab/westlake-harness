package org.westlake.probe.wms;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.view.View;
import android.view.ViewTreeObserver;
import android.widget.TextView;
import java.util.concurrent.CountDownLatch;

/**
 * RC-54 ratchet helper: in-process Activity launched by TrampolineSplashActivity
 * before the root Activity ever draws.  Records first draw + focus, then exits.
 */
public class TrampolineTargetActivity extends Activity implements ViewTreeObserver.OnDrawListener {
    public static volatile CountDownLatch sDrawnLatch;
    public static volatile boolean sFocused;
    private boolean mDone;
    private View mDecor;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        sFocused = false;
        TextView tv = new TextView(this);
        tv.setBackgroundColor(Color.rgb(20, 120, 200));
        tv.setTextColor(Color.WHITE);
        tv.setText("RC-54 Trampoline Target");
        setContentView(tv);

        mDecor = getWindow().getDecorView();
        mDecor.getViewTreeObserver().addOnDrawListener(this);
    }

    @Override
    public void onDraw() {
        if (mDone) return;
        mDone = true;
        mDecor.postDelayed(() -> {
            sFocused = hasWindowFocus();
            CountDownLatch l = sDrawnLatch;
            if (l != null) l.countDown();
            TrampolineSplashActivity splash = TrampolineSplashActivity.sInstance;
            finish();
            if (splash != null) splash.finish();
        }, 250);
    }
}
