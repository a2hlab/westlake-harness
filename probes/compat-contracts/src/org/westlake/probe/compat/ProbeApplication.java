package org.westlake.probe.compat;

import android.app.Application;
import android.os.SystemClock;

public class ProbeApplication extends Application {
    public static volatile long appCreateMs = 0L;

    @Override
    public void onCreate() {
        appCreateMs = SystemClock.elapsedRealtime();
        super.onCreate();
    }
}
