package org.westlake.probe.wms;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * RC-52 ratchet helper: runs in a separate process (:remote_result) so
 * startActivityForResult routes across OpenHarmony StartAbility + OhAndroidBroker
 * rather than InProcessActivityStarter. Returns RESULT_OK with an extra payload.
 */
public class CrossProcessResultActivity extends Activity {
    public static final String EXTRA_ECHO = "rc52_echo";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        String in = getIntent() != null ? getIntent().getStringExtra(EXTRA_ECHO) : null;
        Intent out = new Intent();
        out.putExtra(EXTRA_ECHO, (in != null ? in : "") + ":pid=" + android.os.Process.myPid());
        setResult(Activity.RESULT_OK, out);
        finish();
    }
}
