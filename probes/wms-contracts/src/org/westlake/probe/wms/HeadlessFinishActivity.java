package org.westlake.probe.wms;

import android.app.Activity;
import android.os.Bundle;

import java.util.concurrent.CountDownLatch;

/**
 * RC-47 ratchet helper: a Theme.NoDisplay trampoline Activity in its own OH
 * SceneSession (singleInstance + distinct taskAffinity) that calls finish() in
 * onCreate() before any Android window is added, mirroring Play Games'
 * GamesSignInActivity and OAuth trampolines.
 */
public class HeadlessFinishActivity extends Activity {
    static volatile CountDownLatch sCreated = new CountDownLatch(1);

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        sCreated.countDown();
        setResult(RESULT_CANCELED);
        finish();
    }
}
