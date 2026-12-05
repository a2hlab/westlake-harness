package org.westlake.probe.contracts;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import java.util.concurrent.CountDownLatch;

/**
 * RC-57 ratchet: singleInstance activity declared with a custom implicit action
 * (no OH Want action equivalent). Starting it with an implicit Intent forces
 * ActivityTaskManagerAdapter.bridgeStartAbility -> PackageManager.resolveIntent
 * -> OH StartAbility -> AppSchedulerBridge.buildIntentFromWant (__android_action).
 */
public class ImplicitActionActivity extends Activity {
    static final String ACTION = "org.westlake.probe.contracts.RC57_CUSTOM_ACTION";
    static final CountDownLatch LAUNCHED = new CountDownLatch(1);
    static volatile String seenAction;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent in = getIntent();
        seenAction = in == null ? null : in.getAction();
        LAUNCHED.countDown();
        finish();
    }
}
