package org.westlake.probe.api37;

import android.app.Activity;
import android.content.res.Configuration;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;

public class MainActivity extends Activity {
    private static final String TAG = "WL-API37";

    static {
        System.loadLibrary("api37_probe");
    }

    private static native int nativeDeviceApiLevel();
    private static native String nativeCheckLibc36();
    private static native String nativeCheckLibc37();
    private static native int nativeDclPing();

    private static void emit(String contract, String outcome, String detail) {
        String line = "[WL-CONTRACT] " + contract + " " + outcome + " " + detail;
        Log.w(TAG, line);
        System.err.println(line);
    }

    private static void copyFile(File src, File dst) throws Exception {
        try (FileInputStream in = new FileInputStream(src);
             FileOutputStream out = new FileOutputStream(dst)) {
            byte[] buf = new byte[16384];
            int r;
            while ((r = in.read(buf)) > 0) {
                out.write(buf, 0, r);
            }
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setText("api37-contracts probe");
        setContentView(tv);

        // 1. Platform version & targetSdk=37
        try {
            int sdkInt = Build.VERSION.SDK_INT;
            int devApi = nativeDeviceApiLevel();
            int targetSdk = getApplicationInfo().targetSdkVersion;
            boolean ok = (devApi >= 37 || sdkInt >= 37) && targetSdk == 37;
            emit("api37:platform-version", ok ? "PASS" : "FAIL",
                    "sdkInt=" + sdkInt + " deviceApi=" + devApi + " targetSdk=" + targetSdk);
        } catch (Throwable t) {
            emit("api37:platform-version", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage());
        }

        // 2. LIBC_36 symbols
        try {
            String res = nativeCheckLibc36();
            String outcome = res.startsWith("PASS") ? "PASS" : "FAIL";
            emit("api37:libc-36-exports", outcome, res);
        } catch (Throwable t) {
            emit("api37:libc-36-exports", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage());
        }

        // 3. LIBC_37 symbols & _SC_NSIG
        try {
            String res = nativeCheckLibc37();
            String outcome = res.startsWith("PASS") ? "PASS" : "FAIL";
            emit("api37:libc-37-exports", outcome, res);
        } catch (Throwable t) {
            emit("api37:libc-37-exports", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage());
        }

        // 4. Safer Native DCL (API 37): writable .so rejected, read-only 0444 .so loads cleanly
        try {
            File nativeDir = new File(getApplicationInfo().nativeLibraryDir);
            File srcLib = new File(nativeDir, "libdcl_helper.so");
            if (!srcLib.isFile()) {
                emit("api37:safer-native-dcl", "FAIL", "missing libdcl_helper.so in " + nativeDir);
            } else {
                File writableCopy = new File(getFilesDir(), "dcl_writable.so");
                File roCopy = new File(getFilesDir(), "dcl_readonly.so");
                writableCopy.delete();
                roCopy.delete();
                copyFile(srcLib, writableCopy);
                writableCopy.setReadable(true, false);
                writableCopy.setWritable(true, true);

                boolean writableRejected = false;
                String writableDetail;
                try {
                    System.load(writableCopy.getAbsolutePath());
                    writableDetail = "writable_loaded_unexpectedly";
                } catch (Throwable t) {
                    writableRejected = true;
                    writableDetail = "writable_rejected=" + t.getClass().getSimpleName();
                }

                copyFile(srcLib, roCopy);
                roCopy.setReadable(true, false);
                roCopy.setWritable(false, false);
                boolean roLoaded = false;
                int ping = -1;
                String roDetail;
                try {
                    System.load(roCopy.getAbsolutePath());
                    ping = nativeDclPing();
                    roLoaded = (ping == 42);
                    roDetail = "ro_loaded=true ping=" + ping;
                } catch (Throwable t) {
                    roDetail = "ro_failed=" + t.getClass().getSimpleName() + ":" + t.getMessage();
                }

                writableCopy.delete();
                roCopy.delete();
                emit("api37:safer-native-dcl", (writableRejected && roLoaded) ? "PASS" : "FAIL",
                        writableDetail + " " + roDetail);
            }
        } catch (Throwable t) {
            emit("api37:safer-native-dcl", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage());
        }

        // 5. Display configuration & large-screen telemetry
        try {
            Configuration cfg = getResources().getConfiguration();
            emit("api37:pagesize-and-display", "PASS",
                    "swDp=" + cfg.smallestScreenWidthDp
                            + " screenW=" + cfg.screenWidthDp
                            + " screenH=" + cfg.screenHeightDp
                            + " multiWindow=" + isInMultiWindowMode());
        } catch (Throwable t) {
            emit("api37:pagesize-and-display", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage());
        }

        String done = "[WL-CONTRACT] done";
        Log.w(TAG, done);
        System.err.println(done);
    }
}
