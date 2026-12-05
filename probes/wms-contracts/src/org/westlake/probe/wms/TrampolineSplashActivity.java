package org.westlake.probe.wms;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * RC-54 ratchet helper: mirrors KakaoTalk / Chess.com SplashActivity that launches
 * an in-process target Activity from onCreate() before drawing its own first frame.
 */
public class TrampolineSplashActivity extends Activity {
    public static volatile TrampolineSplashActivity sInstance;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        sInstance = this;
        startActivity(new Intent(this, TrampolineTargetActivity.class));
    }

    @Override
    protected void onDestroy() {
        if (sInstance == this) sInstance = null;
        super.onDestroy();
    }
}
