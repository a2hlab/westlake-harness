package org.westlake.probe.wms;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.TextView;

import java.util.concurrent.CountDownLatch;

/**
 * RC-72 probe: singleTop OH-root Activity that calls startActivity(self) from onStart()
 * BEFORE its initial onResume() completes (while TaskActivityRecord.state == INITIALIZING).
 * Verifies TaskLifecycleDriver drains pendingNewIntents on resume so onNewIntent() fires.
 */
public final class SingleTopInitActivity extends Activity {
    static volatile CountDownLatch sNewIntentLatch;
    static volatile String sReceivedTag;
    private boolean mDispatchedSelf;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setText("RC-72 singleTop init probe");
        setContentView(tv);
    }

    @Override
    protected void onStart() {
        super.onStart();
        if (!mDispatchedSelf) {
            mDispatchedSelf = true;
            Intent self = new Intent(this, SingleTopInitActivity.class);
            self.putExtra("rc72_tag", "delivered");
            startActivity(self);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        sReceivedTag = intent != null ? intent.getStringExtra("rc72_tag") : null;
        CountDownLatch latch = sNewIntentLatch;
        if (latch != null) latch.countDown();
        finish();
    }
}
