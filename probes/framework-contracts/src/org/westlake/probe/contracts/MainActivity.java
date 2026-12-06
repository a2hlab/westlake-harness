package org.westlake.probe.contracts;

import android.app.Activity;
import android.app.AlarmManager;
import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.app.job.JobWorkItem;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Intent;
import android.app.GrammaticalInflectionManager;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.hardware.Sensor;
import android.hardware.biometrics.BiometricManager;
import android.hardware.fingerprint.FingerprintManager;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.metrics.MediaMetricsManager;
import android.media.metrics.PlaybackSession;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.os.Process;
import android.os.UserHandle;
import android.os.UserManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.service.notification.StatusBarNotification;
import android.telephony.TelephonyManager;
import android.util.Log;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.accessibility.CaptioningManager;
import android.view.textclassifier.TextClassification;
import android.view.textclassifier.TextClassificationManager;
import android.view.textclassifier.TextClassifier;
import android.widget.TextView;
import android.widget.Toast;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Framework contracts, measured on the provider.
 *
 * Each check exercises one contract the gap map reports open in many apps and prints one line named
 * by the gap-map row it measures:
 *
 *   [WL-CONTRACT] <row id> PASS <what Android's answer looked like>
 *   [WL-CONTRACT] <row id> ABSENT <the truthful answer of a device without the feature>
 *   [WL-CONTRACT] <row id> FAIL <exception, or an answer Android would not give>
 *
 * then "[WL-CONTRACT] done". The package manager's queries are asked for this probe's own components,
 * declared in its manifest, so each has one right answer. Starting an activity nothing handles has
 * no row of its own; it is measured as am:start-unresolved, where Android throws
 * ActivityNotFoundException. The intent:* lines say what handles a web link, a share, the
 * document picker and the screens of Android's own apps on the device, or that nothing does: what an
 * app's start of one can reach.
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";
    private static final String PREFIX = "org.westlake.probe.contracts.";

    private interface Check {
        String run() throws Throwable;
    }

    /** A check's outcome other than PASS, with its detail. */
    private static final class Outcome extends Exception {
        final String kind;

        Outcome(String kind, String detail) {
            super(detail);
            this.kind = kind;
        }
    }

    /** Counts the first sensor event. (A named class: d8 fails on an anonymous one inside a lambda.) */
    private static final class EventLatch implements SensorEventListener {
        final CountDownLatch event = new CountDownLatch(1);

        @Override
        public void onSensorChanged(SensorEvent e) {
            event.countDown();
        }

        @Override
        public void onAccuracyChanged(Sensor sensor, int accuracy) {
        }
    }

    private static void line(String row, String outcome, String detail) {
        String text = "[" + TAG + "] " + row + " " + outcome + " " + detail;
        System.err.println(text);
        Log.i(TAG, text);
    }

    private static void check(String row, Check check) {
        try {
            line(row, "PASS", check.run());
        } catch (Outcome o) {
            line(row, o.kind, o.getMessage());
        } catch (Throwable t) {
            StackTraceElement[] at = t.getStackTrace();
            line(row, "FAIL", t.getClass().getName() + ": " + t.getMessage() + (at.length > 0 ? " at " + at[0] : ""));
        }
    }

    private static Outcome fail(String detail) {
        return new Outcome("FAIL", detail);
    }

    private static Outcome absent(String detail) {
        return new Outcome("ABSENT", detail);
    }

    private static final int RESULT_REQUEST = 4243;
    private final CountDownLatch resultArrived = new CountDownLatch(1);
    private volatile String resultSeen;
    // The start from the main thread, made in onCreate: null once it threw ActivityNotFoundException.
    private volatile String mainThreadStart = "not run";

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != RESULT_REQUEST) return;
        resultSeen = "resultCode=" + resultCode + " answer=" + (data == null ? "no data" : data.getIntExtra("answer", -1));
        resultArrived.countDown();
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        TextView view = new TextView(this);
        view.setText("Westlake framework contracts probe");
        setContentView(view);
        // Starting an activity nothing handles, on the main thread as an app's button handler does.
        // The am:start-unresolved line reports it, last, with the starts made from the worker thread.
        try {
            startActivity(new Intent(PREFIX + "NOTHING_HANDLES_THIS"));
            mainThreadStart = "startActivity returned for an intent nothing handles; Android throws ActivityNotFoundException";
        } catch (ActivityNotFoundException expected) {
            mainThreadStart = null;
        } catch (Throwable t) {
            mainThreadStart = t.toString();
        }
        new Thread(this::runAll, "framework-contracts").start();
    }

    private void runAll() {
        final PackageManager pm = getPackageManager();
        check("svc:audio", () -> {
            AudioManager audio = getSystemService(AudioManager.class);
            if (audio == null) throw fail("no AudioManager");
            int max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            int volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
            String rate = audio.getProperty(AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE);
            String burst = audio.getProperty(AudioManager.PROPERTY_OUTPUT_FRAMES_PER_BUFFER);
            AudioDeviceInfo[] outputs = audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS);
            int focus = audio.requestAudioFocus(new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN).build());
            String seen = "maxVolume=" + max + " volume=" + volume + " sampleRate=" + rate + " framesPerBuffer=" + burst
                    + " outputs=" + (outputs == null ? "null" : outputs.length) + " focus=" + focus
                    + " ringerMode=" + audio.getRingerMode();
            if (max <= 0 || rate == null || burst == null || outputs == null || outputs.length == 0
                    || focus != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                throw fail("answers Android would not give: " + seen);
            }
            return seen;
        });
        check("pm:call:queryIntentContentProviders", () -> {
            List<ResolveInfo> found = pm.queryIntentContentProviders(new Intent(PREFIX + "PROVIDER"), 0);
            if (found == null || found.isEmpty()) throw fail("no provider for its own filter (" + found + ")");
            return found.size() + " found: " + found.get(0).providerInfo.name;
        });
        check("pm:call:queryIntentActivityOptions", () -> {
            List<ResolveInfo> found = pm.queryIntentActivityOptions(null, null, new Intent(PREFIX + "OPTION"), 0);
            if (found == null || found.isEmpty()) throw fail("no activity for its own filter (" + found + ")");
            return found.size() + " found: " + found.get(0).activityInfo.name;
        });
        check("pm:call:queryBroadcastReceivers", () -> {
            List<ResolveInfo> found = pm.queryBroadcastReceivers(new Intent(PREFIX + "PING"), 0);
            if (found == null || found.isEmpty()) throw fail("no receiver for its own filter (" + found + ")");
            return found.size() + " found: " + found.get(0).activityInfo.name;
        });
        ComponentName second = new ComponentName(this, SecondActivity.class);
        final int[] afterDisable = {-1};
        check("pm:call:setComponentEnabledSetting", () -> {
            pm.setComponentEnabledSetting(second, PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                    PackageManager.DONT_KILL_APP);
            afterDisable[0] = pm.getComponentEnabledSetting(second);
            List<ResolveInfo> found = pm.queryIntentActivities(new Intent(PREFIX + "OPTION"), 0);
            pm.setComponentEnabledSetting(second, PackageManager.COMPONENT_ENABLED_STATE_DEFAULT,
                    PackageManager.DONT_KILL_APP);
            if (found != null && !found.isEmpty()) {
                throw fail("disabled activity still resolves (" + found.size() + " found)");
            }
            return "disabled activity no longer resolves";
        });
        check("pm:call:getComponentEnabledSetting", () -> {
            if (afterDisable[0] != PackageManager.COMPONENT_ENABLED_STATE_DISABLED) {
                throw fail("read back " + afterDisable[0] + " after disabling, not "
                        + PackageManager.COMPONENT_ENABLED_STATE_DISABLED);
            }
            int now = pm.getComponentEnabledSetting(second);
            return "read back DISABLED, then " + now + " after resetting";
        });
        check("jni:android.view.KeyCharacterMap", () -> {
            KeyCharacterMap map = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD);
            int a = map.get(KeyEvent.KEYCODE_A, 0);
            KeyEvent[] events = map.getEvents("ab".toCharArray());
            if (a != 'a' || events == null || events.length == 0) {
                throw fail("KEYCODE_A -> " + a + ", events for \"ab\" " + (events == null ? "null" : events.length));
            }
            return "KEYCODE_A -> 'a', " + events.length + " events for \"ab\", type " + map.getKeyboardType();
        });
        check("svc:jobscheduler", () -> {
            JobScheduler jobs = getSystemService(JobScheduler.class);
            if (jobs == null) throw fail("no JobScheduler");
            ComponentName service = new ComponentName(this, ProbeJob.class);
            int result = jobs.schedule(new JobInfo.Builder(ProbeJob.NOW, service).setOverrideDeadline(0).build());
            if (result != JobScheduler.RESULT_SUCCESS) throw fail("schedule returned " + result);
            if (!ProbeJob.RAN.await(15, TimeUnit.SECONDS)) {
                throw fail("scheduled (pending=" + (jobs.getPendingJob(ProbeJob.NOW) != null) + ") but never ran in 15 s");
            }
            // A job 1.5 s ahead that needs a network: pending until it runs, not run before its time,
            // given the network it runs on, and no longer pending once it is done. An 8 s override
            // deadline prevents Android 15–17's inexact TimeController alarm batching from deferring
            // the 1.5 s minimum-latency job past the 10 s await window while preserving both latency
            // and network verification.
            long scheduledAt = SystemClock.elapsedRealtime();
            jobs.schedule(new JobInfo.Builder(ProbeJob.LATER, service).setMinimumLatency(1500)
                    .setOverrideDeadline(8000)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).build());
            boolean pending = jobs.getPendingJob(ProbeJob.LATER) != null;
            if (!ProbeJob.LATER_RAN.await(10, TimeUnit.SECONDS)) {
                int reason = jobs.getPendingJobReason(ProbeJob.LATER);
                jobs.cancel(ProbeJob.LATER);
                throw fail("a job 1.5 s ahead that needs a network never ran in 10 s (pending reason " + reason + ")");
            }
            long waited = ProbeJob.laterAt - scheduledAt;
            if (!pending) throw fail("a job scheduled 1.5 s ahead was not pending before it ran");
            if (waited < 1500) throw fail("a job with a 1.5 s minimum latency ran after " + waited + " ms");
            if (ProbeJob.laterNetwork == null) throw fail("a job that needs a network ran without one (getNetwork null)");
            long until = SystemClock.elapsedRealtime() + 3000;
            while (jobs.getPendingJob(ProbeJob.LATER) != null && SystemClock.elapsedRealtime() < until) Thread.sleep(100);
            if (jobs.getPendingJob(ProbeJob.LATER) != null) throw fail("a job that finished is still pending");
            // Work enqueued for a job reaches it through dequeueWork, as JobIntentService takes it.
            jobs.enqueue(new JobInfo.Builder(ProbeJob.WORK, service).setOverrideDeadline(0).build(),
                    new JobWorkItem(new Intent().putExtra("probe", "work-1")));
            if (!ProbeJob.WORKED.await(10, TimeUnit.SECONDS)) throw fail("enqueued work never reached its job in 10 s");
            if (!"work-1".equals(ProbeJob.work)) throw fail("the job dequeued " + ProbeJob.work + ", not the enqueued work");
            // RC-45 ratchet: concurrent multi-threaded schedule/cancel must never crash the
            // native WorkSchedulerSrvClient bridge under WorkManager-style parallelism.
            final java.util.concurrent.CountDownLatch startGate = new java.util.concurrent.CountDownLatch(1);
            final java.util.concurrent.CountDownLatch doneGate = new java.util.concurrent.CountDownLatch(4);
            final java.util.concurrent.atomic.AtomicReference<Throwable> concErr =
                    new java.util.concurrent.atomic.AtomicReference<>();
            for (int w = 0; w < 4; w++) {
                final int baseId = 9100 + w * 10;
                Thread t = new Thread(() -> {
                    try {
                        startGate.await(5, TimeUnit.SECONDS);
                        for (int k = 0; k < 4; k++) {
                            int id = baseId + k;
                            int rc = jobs.schedule(new JobInfo.Builder(id, service)
                                    .setMinimumLatency(60_000L).build());
                            if (rc != JobScheduler.RESULT_SUCCESS) {
                                concErr.compareAndSet(null, new IllegalStateException("concurrent schedule rc=" + rc));
                            }
                            jobs.cancel(id);
                        }
                    } catch (Throwable err) {
                        concErr.compareAndSet(null, err);
                    } finally {
                        doneGate.countDown();
                    }
                }, "WL-JobConc-" + w);
                t.start();
            }
            startGate.countDown();
            if (!doneGate.await(10, TimeUnit.SECONDS)) throw fail("concurrent schedule/cancel timed out");
            if (concErr.get() != null) throw fail("concurrent schedule/cancel failed: " + concErr.get());
            return "a job ran at once; one 1.5 s ahead that needs a network ran after " + waited
                    + " ms with its network and was then no longer pending; enqueued work reached its job; 4-thread concurrent schedule/cancel passed";
        });
        check("svc:usb-manager", () -> {
            android.hardware.usb.UsbManager usb =
                    (android.hardware.usb.UsbManager) getSystemService(android.content.Context.USB_SERVICE);
            if (usb == null) throw fail("getSystemService(USB_SERVICE) returned null (RC-49)");
            java.util.HashMap<String, android.hardware.usb.UsbDevice> devs = usb.getDeviceList();
            if (devs == null) throw fail("UsbManager.getDeviceList() returned null");
            android.hardware.usb.UsbAccessory[] acc = usb.getAccessoryList();
            return "UsbManager non-null devices=" + devs.size() + " accessories=" + (acc == null ? 0 : acc.length);
        });
        check("pm:installed-and-providers-self-visible", () -> {
            String self = getPackageName();
            List<android.content.pm.PackageInfo> pkgs = pm.getInstalledPackages(0);
            if (pkgs == null || pkgs.isEmpty()) throw fail("getInstalledPackages(0) returned empty (RC-50)");
            boolean foundPkg = false;
            for (android.content.pm.PackageInfo pi : pkgs) {
                if (pi != null && self.equals(pi.packageName)) { foundPkg = true; break; }
            }
            if (!foundPkg) throw fail("getInstalledPackages(0) missing self=" + self + " count=" + pkgs.size());
            List<android.content.pm.ApplicationInfo> apps = pm.getInstalledApplications(0);
            if (apps == null || apps.isEmpty()) throw fail("getInstalledApplications(0) returned empty (RC-50)");
            boolean foundApp = false;
            for (android.content.pm.ApplicationInfo ai : apps) {
                if (ai != null && self.equals(ai.packageName)) { foundApp = true; break; }
            }
            if (!foundApp) throw fail("getInstalledApplications(0) missing self=" + self + " count=" + apps.size());
            List<android.content.pm.ProviderInfo> allProvs = pm.queryContentProviders(null, 0, 0);
            boolean foundAllProv = false;
            if (allProvs != null) {
                for (android.content.pm.ProviderInfo pi : allProvs) {
                    if (pi != null && self.equals(pi.packageName) && pi.name != null && pi.name.endsWith("ProbeProvider")) {
                        foundAllProv = true; break;
                    }
                }
            }
            if (!foundAllProv) {
                throw fail("queryContentProviders(null,0,0) missing ProbeProvider count="
                        + (allProvs == null ? -1 : allProvs.size()));
            }
            List<android.content.pm.ProviderInfo> myProvs =
                    pm.queryContentProviders(getApplicationInfo().processName, android.os.Process.myUid(), 0);
            boolean foundMyProv = false;
            if (myProvs != null) {
                for (android.content.pm.ProviderInfo pi : myProvs) {
                    if (pi != null && self.equals(pi.packageName) && pi.name != null && pi.name.endsWith("ProbeProvider")) {
                        foundMyProv = true; break;
                    }
                }
            }
            if (!foundMyProv) {
                throw fail("queryContentProviders(self,myUid,0) missing ProbeProvider count="
                        + (myProvs == null ? -1 : myProvs.size()));
            }
            return "pkgs=" + pkgs.size() + " apps=" + apps.size()
                    + " allProvs=" + allProvs.size() + " myProvs=" + myProvs.size();
        });
        check("svc:vibrator", () -> {
            Vibrator vibrator = getSystemService(Vibrator.class);
            if (vibrator == null) throw fail("no Vibrator");
            boolean has = vibrator.hasVibrator();
            vibrator.vibrate(VibrationEffect.createOneShot(20, VibrationEffect.DEFAULT_AMPLITUDE));
            if (!has) throw absent("hasVibrator=false, and vibrate() returned");
            return "hasVibrator=true, vibrate() returned";
        });
        check("svc:sensor", () -> {
            SensorManager sensors = getSystemService(SensorManager.class);
            if (sensors == null) throw fail("no SensorManager");
            List<Sensor> all = sensors.getSensorList(Sensor.TYPE_ALL);
            if (all == null) throw fail("getSensorList returned null");
            Sensor accelerometer = sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            if (all.isEmpty() && accelerometer == null) throw absent("no sensors listed, no accelerometer");
            if (accelerometer == null) return all.size() + " sensors, no accelerometer";
            EventLatch listener = new EventLatch();
            boolean registered = sensors.registerListener(listener, accelerometer, SensorManager.SENSOR_DELAY_NORMAL);
            boolean got = registered && listener.event.await(5, TimeUnit.SECONDS);
            sensors.unregisterListener(listener);
            if (!got) throw fail(all.size() + " sensors listed; the accelerometer "
                    + (registered ? "delivered no event in 5 s" : "refused a listener"));
            return all.size() + " sensors; the accelerometer delivered events";
        });
        check("svc:phone", () -> {
            TelephonyManager phone = getSystemService(TelephonyManager.class);
            if (phone == null) throw fail("no TelephonyManager");
            int type = phone.getPhoneType();
            int sim = phone.getSimState();
            String operator = phone.getNetworkOperatorName();
            String seen = "phoneType=" + type + " simState=" + sim + " operator=" + operator;
            if (type == TelephonyManager.PHONE_TYPE_NONE) throw absent(seen);
            return seen;
        });
        check("svc:keyguard", () -> {
            KeyguardManager keyguard = getSystemService(KeyguardManager.class);
            if (keyguard == null) throw fail("no KeyguardManager");
            return "locked=" + keyguard.isKeyguardLocked() + " secure=" + keyguard.isDeviceSecure();
        });
        check("svc:textclassification", () -> {
            TextClassificationManager manager = getSystemService(TextClassificationManager.class);
            if (manager == null) throw fail("no TextClassificationManager");
            TextClassifier classifier = manager.getTextClassifier();
            if (classifier == null) throw fail("getTextClassifier returned null");
            if (classifier == TextClassifier.NO_OP) throw absent("the NO_OP classifier, as on a device without one");
            String text = "Visit https://example.com today";
            TextClassification result = classifier.classifyText(
                    new TextClassification.Request.Builder(text, 6, 25).build());
            return classifier.getClass().getSimpleName() + " classified a URL: " + result.getEntityCount()
                    + " entities" + (result.getEntityCount() > 0 ? ", first " + result.getEntity(0) : "");
        });
        check("svc:user", () -> {
            UserManager users = getSystemService(UserManager.class);
            if (users == null) throw fail("no UserManager");
            boolean unlocked = users.isUserUnlocked();
            List<UserHandle> profiles = users.getUserProfiles();
            long serial = users.getSerialNumberForUser(Process.myUserHandle());
            String seen = "unlocked=" + unlocked + " profiles=" + profiles + " serial=" + serial
                    + " goat=" + users.isUserAGoat();
            if (!unlocked || profiles == null || !profiles.contains(Process.myUserHandle()) || serial < 0) {
                throw fail("answers Android would not give: " + seen);
            }
            return seen;
        });
        check("svc:fingerprint", () -> {
            FingerprintManager fingerprint = getSystemService(FingerprintManager.class);
            boolean feature = pm.hasSystemFeature(PackageManager.FEATURE_FINGERPRINT);
            if (fingerprint == null) {
                if (feature) throw fail("no FingerprintManager, but FEATURE_FINGERPRINT is claimed");
                throw absent("no FingerprintManager and no FEATURE_FINGERPRINT, as on a device without a sensor");
            }
            boolean hardware = fingerprint.isHardwareDetected();
            if (!hardware) throw absent("isHardwareDetected=false");
            return "hardware detected, enrolled=" + fingerprint.hasEnrolledFingerprints();
        });
        check("svc:biometric", () -> {
            BiometricManager biometric = getSystemService(BiometricManager.class);
            if (biometric == null) throw fail("no BiometricManager; Android always has one, even without a sensor");
            int strong = biometric.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG);
            if (strong == BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE
                    || strong == BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE) {
                throw absent("canAuthenticate(BIOMETRIC_STRONG)=" + strong + ", as on a device without a sensor");
            }
            return "canAuthenticate(BIOMETRIC_STRONG)=" + strong;
        });
        check("svc:captioning", () -> {
            CaptioningManager captioning = getSystemService(CaptioningManager.class);
            if (captioning == null) throw fail("no CaptioningManager");
            float scale = captioning.getFontScale();
            if (scale <= 0) throw fail("font scale " + scale);
            return "enabled=" + captioning.isEnabled() + " locale=" + captioning.getLocale() + " fontScale=" + scale;
        });
        check("svc:media_metrics", () -> {
            MediaMetricsManager metrics = getSystemService(MediaMetricsManager.class);
            if (metrics == null) throw fail("no MediaMetricsManager");
            PlaybackSession session = metrics.createPlaybackSession();
            if (session == null) throw fail("createPlaybackSession returned null");
            String id = String.valueOf(session.getSessionId());
            session.close();
            return "a playback session " + id;
        });
        check("svc:grammatical_inflection", () -> {
            GrammaticalInflectionManager inflection = getSystemService(GrammaticalInflectionManager.class);
            if (inflection == null) throw fail("no GrammaticalInflectionManager");
            return "application grammatical gender " + inflection.getApplicationGrammaticalGender();
        });
        // RC-59: SearchManager ("search") must be published so Activity.getSystemService(SEARCH_SERVICE)
        // never throws ServiceNotFoundException, and getSearchableInfo() must parse real @xml/searchable.
        check("svc:search", () -> {
            android.app.SearchManager sm = (android.app.SearchManager) getSystemService(android.content.Context.SEARCH_SERVICE);
            if (sm == null) throw fail("getSystemService(SEARCH_SERVICE) returned null");
            android.app.SearchableInfo info = sm.getSearchableInfo(getComponentName());
            if (info == null) throw fail("getSearchableInfo(MainActivity) returned null despite @xml/searchable");
            if (!getComponentName().equals(info.getSearchActivity())) {
                throw fail("getSearchActivity=" + info.getSearchActivity() + " != " + getComponentName());
            }
            if (info.getHintId() == 0) {
                throw fail("searchable XML hintId missing: hintId=0");
            }
            java.util.List<android.app.SearchableInfo> global = sm.getSearchablesInGlobalSearch();
            if (global == null) throw fail("getSearchablesInGlobalSearch returned null");
            return "searchable=" + info.getSearchActivity().getShortClassName()
                    + " hintId=0x" + Integer.toHexString(info.getHintId())
                    + " global=" + global.size();
        });
        // RC-60: StatusBarManager ("statusbar") must be published so TileService.requestListeningState()
        // and StatusBarManager.requestAddTileService() work without NPE on null IStatusBarService.
        check("svc:statusbar", () -> {
            android.service.quicksettings.TileService.requestListeningState(
                    this, new ComponentName(getPackageName(), getPackageName() + ".DummyTileService"));
            // Cross-package request must be rejected with SecurityException (AOSP ownership check).
            boolean crossPkgRejected = false;
            try {
                android.service.quicksettings.TileService.requestListeningState(
                        this, new ComponentName("com.other.unrelated", "com.other.unrelated.Tile"));
            } catch (SecurityException expected) {
                crossPkgRejected = true;
            }
            if (!crossPkgRejected) {
                throw fail("cross-package requestListeningState was not rejected with SecurityException");
            }
            // requestAddTileService must invoke callback with a truthful StatusBarManager result code.
            CountDownLatch tileLatch = new CountDownLatch(1);
            int[] tileResult = new int[]{-999};
            android.app.StatusBarManager sbm = getSystemService(android.app.StatusBarManager.class);
            if (sbm == null) throw fail("getSystemService(StatusBarManager.class) returned null");
            sbm.requestAddTileService(
                    new ComponentName(getPackageName(), getPackageName() + ".DummyTileService"),
                    "Probe",
                    android.graphics.drawable.Icon.createWithData(new byte[]{0}, 0, 1),
                    Runnable::run,
                    code -> {
                        tileResult[0] = code;
                        tileLatch.countDown();
                    });
            if (!tileLatch.await(3, TimeUnit.SECONDS)) {
                throw fail("requestAddTileService callback never fired");
            }
            return "requestListeningState=ok crossPkgRejected=true addTileCode=" + tileResult[0];
        });
        // RC-63: NsdManager ("servicediscovery") must be published so Cast/mDNS clients
        // (including microG CastMediaRouteProvider) get a non-null NsdManager supporting
        // register -> discover -> resolve -> stop -> unregister.
        check("svc:servicediscovery", () -> {
            android.net.nsd.NsdManager nsd =
                    (android.net.nsd.NsdManager) getSystemService(android.content.Context.NSD_SERVICE);
            if (nsd == null) throw fail("getSystemService(NSD_SERVICE) returned null");
            NsdRegWatch regWatch = new NsdRegWatch();
            NsdDiscWatch discWatch = new NsdDiscWatch();
            NsdResolveWatch resWatch = new NsdResolveWatch();
            android.net.nsd.NsdServiceInfo info = new android.net.nsd.NsdServiceInfo();
            info.setServiceName("wl-probe-svc");
            info.setServiceType("_westlake._tcp.");
            info.setPort(45678);
            nsd.registerService(info, android.net.nsd.NsdManager.PROTOCOL_DNS_SD, regWatch);
            if (!regWatch.registered.await(3, TimeUnit.SECONDS)) {
                throw fail("registerService never fired onServiceRegistered (err=" + regWatch.err + ")");
            }
            nsd.discoverServices("_westlake._tcp.", android.net.nsd.NsdManager.PROTOCOL_DNS_SD, discWatch);
            if (!discWatch.started.await(3, TimeUnit.SECONDS)) {
                throw fail("discoverServices never fired onDiscoveryStarted (err=" + discWatch.err + ")");
            }
            if (!discWatch.found.await(3, TimeUnit.SECONDS) || discWatch.foundInfo == null) {
                throw fail("discoverServices did not find registered service");
            }
            nsd.resolveService(discWatch.foundInfo, resWatch);
            if (!resWatch.resolved.await(3, TimeUnit.SECONDS) || resWatch.resolvedInfo == null) {
                throw fail("resolveService never fired onServiceResolved (err=" + resWatch.err + ")");
            }
            int port = resWatch.resolvedInfo.getPort();
            nsd.stopServiceDiscovery(discWatch);
            nsd.unregisterService(regWatch);
            if (!discWatch.stopped.await(3, TimeUnit.SECONDS)) {
                throw fail("stopServiceDiscovery never fired onDiscoveryStopped");
            }
            if (!regWatch.unregistered.await(3, TimeUnit.SECONDS)) {
                throw fail("unregisterService never fired onServiceUnregistered");
            }
            if (port != 45678) throw fail("resolved port=" + port + ", expected 45678");
            return "register+discover+resolve+stop+unregister ok port=" + port;
        });
        // RC-62: A MAIN+LAUNCHER entry launched from OH (launcher or `aa start`) must receive
        // ACTION_MAIN + CATEGORY_LAUNCHER (and not spurious CATEGORY_HOME), matching AOSP so
        // Chromium browsers (e.g. Microsoft Edge) do not reject the launch intent and finish().
        check("am:rc62-launcher-main-category", () -> {
            Intent launch = getIntent();
            if (launch == null) throw fail("getIntent() is null");
            String act = launch.getAction();
            boolean hasLauncher = launch.hasCategory(Intent.CATEGORY_LAUNCHER);
            boolean hasHome = launch.hasCategory(Intent.CATEGORY_HOME);
            if (!Intent.ACTION_MAIN.equals(act)) {
                throw fail("launch intent action=" + act + ", expected ACTION_MAIN");
            }
            if (!hasLauncher) {
                throw fail("launch intent missing CATEGORY_LAUNCHER (categories=" + launch.getCategories() + ")");
            }
            if (hasHome) {
                throw fail("launch intent has spurious CATEGORY_HOME (categories=" + launch.getCategories() + ")");
            }
            if ((launch.getFlags() & Intent.FLAG_ACTIVITY_NEW_TASK) == 0) {
                throw fail("launch intent missing FLAG_ACTIVITY_NEW_TASK (flags=0x"
                        + Integer.toHexString(launch.getFlags()) + ")");
            }
            return "action=ACTION_MAIN category=CATEGORY_LAUNCHER flags=NEW_TASK (no CATEGORY_HOME)";
        });
        check("pm:call:getInstallerPackageName", () -> {
            String installer = pm.getInstallerPackageName(getPackageName());
            InstallSourceInfo source = pm.getInstallSourceInfo(getPackageName());
            if (source == null) throw fail("getInstallSourceInfo returned null");
            return "installer=" + installer + " (as for an app installed from a file), install source answered";
        });
        // The notification service keeps the app's channels and its posts, and answers whether the
        // user allows them the same way it answers POST_NOTIFICATIONS. LOW importance: no sound.
        check("svc:notification", () -> {
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("wl-probe", "Probe", NotificationManager.IMPORTANCE_LOW));
            NotificationChannel kept = nm.getNotificationChannel("wl-probe");
            if (kept == null) throw fail("the channel created is not kept (getNotificationChannel null)");
            boolean enabled = nm.areNotificationsEnabled();
            boolean permitted = checkSelfPermission("android.permission.POST_NOTIFICATIONS") == PackageManager.PERMISSION_GRANTED;
            if (enabled != permitted) {
                throw fail("areNotificationsEnabled=" + enabled + " but POST_NOTIFICATIONS " + (permitted ? "granted" : "denied"));
            }
            nm.notify(4244, new Notification.Builder(this, "wl-probe")
                    .setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("probe").build());
            boolean listed = false;
            long listUntil = SystemClock.elapsedRealtime() + (enabled ? 1500 : 250);
            while (SystemClock.elapsedRealtime() < listUntil) {
                listed = false;
                for (StatusBarNotification posted : nm.getActiveNotifications()) listed |= posted.getId() == 4244;
                if (listed) break;
                Thread.sleep(50);
            }
            nm.cancel(4244);
            boolean gone = false;
            long cancelUntil = SystemClock.elapsedRealtime() + 1500;
            while (SystemClock.elapsedRealtime() < cancelUntil) {
                gone = true;
                for (StatusBarNotification posted : nm.getActiveNotifications()) gone &= posted.getId() != 4244;
                if (gone) break;
                Thread.sleep(50);
            }
            if (enabled && !listed) throw fail("posted with notifications allowed, and not among the active notifications");
            if (!enabled && listed) throw fail("listed though the user has not allowed notifications");
            if (!gone) throw fail("still active after cancel");
            return "channel kept; notifications " + (enabled ? "allowed (POST_NOTIFICATIONS granted): the post listed, then cancelled"
                    : "not allowed by the user (POST_NOTIFICATIONS denied): the post dropped, as Android drops it");
        });
        // An alarm set while the app runs is delivered at its time: a listener alarm to its listener,
        // and a PendingIntent alarm to the receiver it names, one declared in this app's manifest.
        check("svc:alarm", () -> {
            AlarmManager am = getSystemService(AlarmManager.class);
            CountDownLatch heard = new CountDownLatch(1);
            long at = SystemClock.elapsedRealtime() + 1500;
            am.setExact(AlarmManager.ELAPSED_REALTIME, at, "wl-probe", heard::countDown,
                    new Handler(Looper.getMainLooper()));
            Intent ring = new Intent(this, ProbeReceiver.class).setAction(ProbeReceiver.ALARM);
            PendingIntent operation = PendingIntent.getBroadcast(this, 7, ring, PendingIntent.FLAG_IMMUTABLE);
            am.set(AlarmManager.ELAPSED_REALTIME, at, operation);
            boolean listened = heard.await(8, TimeUnit.SECONDS);
            boolean received = ProbeReceiver.ALARMED.await(listened ? 2 : 8, TimeUnit.SECONDS);
            am.cancel(operation);
            if (!listened && !received) throw fail("neither alarm arrived in 8 s: an alarm set is accepted and never delivered");
            if (!listened) throw fail("the listener alarm never arrived (the PendingIntent alarm did)");
            if (!received) throw fail("the PendingIntent alarm never reached the receiver it names (the listener alarm arrived)");
            return "a listener alarm, and a PendingIntent alarm to the app's own receiver, each delivered at its time";
        });
        // A text toast shows over this activity and goes after its duration: its callbacks hear it
        // shown and then hidden about 2 s later (LENGTH_SHORT), and the activity keeps window focus,
        // as a toast takes neither focus nor touches.
        check("wm:toast", () -> {
            ToastWatch watch = new ToastWatch();
            boolean focusedBefore = hasWindowFocus();
            long start = SystemClock.uptimeMillis();
            runOnUiThread(() -> {
                Toast toast = Toast.makeText(this, "Westlake probe toast", Toast.LENGTH_SHORT);
                toast.addCallback(watch);
                toast.show();
            });
            if (!watch.shown.await(3, TimeUnit.SECONDS)) throw fail("a text toast was not shown in 3 s (no onToastShown)");
            Thread.sleep(300);
            boolean focusedDuring = hasWindowFocus();
            if (!watch.hidden.await(8, TimeUnit.SECONDS)) throw fail("the toast was shown and not hidden in 8 s (no onToastHidden)");
            long[] at = {watch.shownAt, watch.hiddenAt};
            long showedFor = at[1] - at[0];
            if (focusedBefore && !focusedDuring) {
                throw fail("this activity lost window focus while the toast showed; a toast takes neither focus nor touches");
            }
            if (showedFor < 1500 || showedFor > 6000) {
                throw fail("the toast showed for " + showedFor + " ms; LENGTH_SHORT shows for about 2 s");
            }
            return "a text toast was shown " + (at[0] - start) + " ms after show() and hidden " + showedFor
                    + " ms later" + (focusedBefore ? ", the activity keeping window focus" : "");
        });
        // What handles a web link, a share and the system document picker here. An app that opens
        // one starts whatever does; on a device with none, its start finds nothing.
        check("intent:view-web", () -> handlers(pm,
                new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.example.com/")), "a web link"));
        check("intent:share", () -> handlers(pm,
                new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, "probe"), "a text share"));
        check("intent:pick-document", () -> handlers(pm,
                new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"),
                "the document picker (OPEN_DOCUMENT)"));
        // Screens of Android's own apps, which every Android device has: Settings' (its app details
        // screen here) and the VPN consent that VpnService.prepare names.
        check("intent:system-screen", () -> {
            String settings = handlers(pm, new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName())), "a screen of Settings (app details)");
            Intent consent = android.net.VpnService.prepare(this);
            if (consent == null) return settings + "; VPN consent already given";
            if (pm.resolveActivity(consent, 0) == null) {
                throw absent("nothing handles the VPN consent " + consent.getComponent() + " on this device; " + settings);
            }
            return settings + "; VPN consent " + consent.getComponent().flattenToShortString();
        });
        // These two bring another activity up over this one, so they come last. An activity this app
        // starts is created, started and resumed, and stays resumed while it is on top: a player
        // that pauses in onPause (mpv) stays paused after an extra pause and resume.
        check("am:launch-lifecycle", () -> {
            runOnUiThread(() -> startActivity(new Intent(this, LifecycleActivity.class)));
            if (!LifecycleActivity.RESUMED.await(10, TimeUnit.SECONDS)) {
                throw fail("the started activity was not resumed in 10 s: " + LifecycleActivity.seen());
            }
            Thread.sleep(2000);
            String seen = LifecycleActivity.seen();
            LifecycleActivity started = LifecycleActivity.current;
            if (started != null) runOnUiThread(started::finish);
            LifecycleActivity.DESTROYED.await(5, TimeUnit.SECONDS);
            if (!"onCreate onStart onResume".equals(seen)) {
                throw fail("callbacks " + seen + " in 2 s on top; Android gives onCreate onStart onResume");
            }
            return "onCreate onStart onResume, and no pause in 2 s on top";
        });
        // startActivityForResult to an activity of this app, which sets a result and finishes;
        // Android delivers it to onActivityResult before this activity resumes.
        check("am:activity-result", () -> {
            runOnUiThread(() -> startActivityForResult(new Intent(this, ResultActivity.class), RESULT_REQUEST));
            if (!resultArrived.await(10, TimeUnit.SECONDS)) {
                throw fail("the started activity set a result and finished; onActivityResult never ran in 10 s");
            }
            if (!("resultCode=" + RESULT_OK + " answer=42").equals(resultSeen)) throw fail("wrong result: " + resultSeen);
            // A caller that finishes as soon as it has started an activity for a result, as a launcher
            // trampoline does, gets no result, and the app goes on.
            runOnUiThread(() -> startActivity(new Intent(this, TrampolineActivity.class)));
            if (!TrampolineActivity.DESTROYED.await(10, TimeUnit.SECONDS)) {
                throw fail("an activity that started another for a result and finished was not destroyed in 10 s");
            }
            Thread.sleep(2000);
            if (TrampolineActivity.resultSeen) throw fail("a result reached a caller that had already finished");
            return "onActivityResult got " + resultSeen + "; a caller that finished first got no result, and the app went on";
        });
        // RC-57: custom implicit Android Intent (no OH Want action equivalent) via PendingIntent
        // + startIntentSenderForResult must resolve against installed APKs via PackageManager
        // and preserve the original Android action across OH StartAbility.
        check("am:rc57-implicit-custom-action", () -> {
            final Throwable[] startErr = new Throwable[1];
            final CountDownLatch dispatched = new CountDownLatch(1);
            runOnUiThread(() -> {
                try {
                    Intent imp = new Intent(ImplicitActionActivity.ACTION);
                    PendingIntent pi = PendingIntent.getActivity(
                            this, 5701, imp,
                            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                    startIntentSenderForResult(pi.getIntentSender(), 5702, null, 0, 0, 0);
                } catch (Throwable t) {
                    startErr[0] = t;
                } finally {
                    dispatched.countDown();
                }
            });
            dispatched.await(5, TimeUnit.SECONDS);
            if (startErr[0] != null) {
                throw fail("startIntentSenderForResult(custom implicit action) threw: " + startErr[0]);
            }
            if (!ImplicitActionActivity.LAUNCHED.await(10, TimeUnit.SECONDS)) {
                throw fail("ImplicitActionActivity did not launch in 10 s");
            }
            if (!ImplicitActionActivity.ACTION.equals(ImplicitActionActivity.seenAction)) {
                throw fail("received action=" + ImplicitActionActivity.seenAction
                        + ", expected " + ImplicitActionActivity.ACTION);
            }
            return "resolved implicit custom action via OH StartAbility and delivered " + ImplicitActionActivity.seenAction;
        });
        // RC-65: AOSP 17 android:nativeService="true" (0x010106ae -> ServiceInfo.FLAG_NATIVE_SERVICE 0x20)
        // declares a pure-native service with no Java class (e.g. Chromium NativeOnlySandboxedProcessService0).
        // PackageManager must preserve FLAG_NATIVE_SERVICE and bindService/startService must return false/null
        // cleanly so apps fall back to standard Java services instead of crashing a headless process.
        check("svc:rc65-native-service-fallback", () -> {
            final int FLAG_NATIVE_SERVICE = 0x20;
            ComponentName cn = new ComponentName(this, getPackageName() + ".Rc65NativeOnlyService");
            android.content.pm.ServiceInfo si = pm.getServiceInfo(cn, 0);
            if (si == null) throw fail("getServiceInfo returned null for Rc65NativeOnlyService");
            if ((si.flags & FLAG_NATIVE_SERVICE) == 0) {
                throw fail("ServiceInfo.flags=0x" + Integer.toHexString(si.flags)
                        + " missing FLAG_NATIVE_SERVICE (0x20)");
            }
            Intent svcIntent = new Intent().setComponent(cn);
            android.content.ServiceConnection conn = new NoopServiceConnection();
            boolean bound = bindService(svcIntent, conn, android.content.Context.BIND_AUTO_CREATE);
            if (bound) {
                try { unbindService(conn); } catch (Throwable ignored) {}
                throw fail("bindService returned true for unsupported android:nativeService=true");
            }
            ComponentName started = startService(svcIntent);
            if (started != null) {
                throw fail("startService returned " + started + " for unsupported android:nativeService=true");
            }
            return "FLAG_NATIVE_SERVICE=0x" + Integer.toHexString(si.flags)
                    + " bindService=false startService=null";
        });
        // RC-66: PowerManager.WakeLock.release() must not throw IllegalArgumentException("token not held")
        // when OH CreateRunningLock was unavailable or the lock was already released (matches AOSP
        // PowerManagerService.releaseWakeLockInternal() and fixes onPause() crashes like de.mdiener.rain.usa).
        check("svc:rc66-wakelock-release-idempotent", () -> {
            android.os.PowerManager pmgr = (android.os.PowerManager) getSystemService(android.content.Context.POWER_SERVICE);
            if (pmgr == null) throw fail("POWER_SERVICE returned null");
            android.os.PowerManager.WakeLock wl = pmgr.newWakeLock(
                    android.os.PowerManager.PARTIAL_WAKE_LOCK, "westlake:rc66");
            wl.setReferenceCounted(false);
            wl.acquire(5000);
            wl.release();
            wl.release();
            return "acquire+double-release ok (non-refcounted, zero IAE)";
        });
        // RC-68: ConfigurationChangeDispatcher must skip activities that are already finishing/destroyed
        // so a LocaleManager/UiModeManager config change never queues ActivityRelaunchItem behind a
        // queued DestroyActivityItem (fixes ESET ActivityTransactionItem IllegalArgumentException).
        check("am:rc68-config-change-skips-finishing", () -> {
            android.app.LocaleManager lm = getSystemService(android.app.LocaleManager.class);
            if (lm == null) throw absent("LocaleManager absent");
            android.os.LocaleList prev = lm.getApplicationLocales();
            runOnUiThread(() -> {
                startActivity(new Intent(this, TrampolineActivity.class));
                lm.setApplicationLocales(android.os.LocaleList.forLanguageTags("fr-FR"));
            });
            try { Thread.sleep(300); } catch (InterruptedException ignored) {}
            runOnUiThread(() -> lm.setApplicationLocales(prev != null ? prev : android.os.LocaleList.getEmptyLocaleList()));
            try { Thread.sleep(200); } catch (InterruptedException ignored) {}
            return "finishing trampoline + setApplicationLocales survived with zero IAE";
        });
        // RC-69: RenderScript.create() + ScriptIntrinsicBlur must work via CPU librs_jni.so
        // (fixes Samsung Internet & WeatherBug NPE in RenderScript.create on AOSP 17).
        check("gfx:rc69-renderscript-intrinsic-blur", () -> {
            android.graphics.Bitmap src = android.graphics.Bitmap.createBitmap(
                    64, 64, android.graphics.Bitmap.Config.ARGB_8888);
            android.graphics.Bitmap dst = android.graphics.Bitmap.createBitmap(
                    64, 64, android.graphics.Bitmap.Config.ARGB_8888);
            for (int y = 0; y < 64; y++) {
                for (int x = 0; x < 64; x++) {
                    src.setPixel(x, y, x < 32 ? 0xFF000000 : 0xFFFFFFFF);
                }
            }
            @SuppressWarnings("deprecation")
            android.renderscript.RenderScript rs = android.renderscript.RenderScript.create(this);
            if (rs == null) throw fail("RenderScript.create() returned null");
            try {
                @SuppressWarnings("deprecation")
                android.renderscript.Allocation inAlloc =
                        android.renderscript.Allocation.createFromBitmap(rs, src);
                @SuppressWarnings("deprecation")
                android.renderscript.Allocation outAlloc =
                        android.renderscript.Allocation.createTyped(rs, inAlloc.getType());
                @SuppressWarnings("deprecation")
                android.renderscript.ScriptIntrinsicBlur blur =
                        android.renderscript.ScriptIntrinsicBlur.create(
                                rs, android.renderscript.Element.U8_4(rs));
                blur.setRadius(10.0f);
                blur.setInput(inAlloc);
                blur.forEach(outAlloc);
                outAlloc.copyTo(dst);
                blur.destroy();
                inAlloc.destroy();
                outAlloc.destroy();
            } finally {
                rs.destroy();
            }
            int leftR = android.graphics.Color.red(dst.getPixel(2, 32));
            int midR  = android.graphics.Color.red(dst.getPixel(32, 32));
            int rightR = android.graphics.Color.red(dst.getPixel(61, 32));
            src.recycle();
            dst.recycle();
            if (leftR >= 40 || rightR <= 215 || midR < 90 || midR > 165) {
                throw fail("blur pixel profile unexpected: left=" + leftR + " mid=" + midR + " right=" + rightR);
            }
            return "ScriptIntrinsicBlur r=10 verified: left=" + leftR + " mid=" + midR + " right=" + rightR;
        });
        // RC-70: Device-encrypted (DE, el1) and credential-encrypted (CE, el2) data dirs must be
        // distinct paths; deleting a legacy CE file after writing its DE counterpart (Official GMS
        // Chimera current_config.fb migration pattern) must leave the DE file intact.
        check("storage:rc70-de-ce-data-dir-distinct", () -> {
            android.content.pm.ApplicationInfo ai = getPackageManager().getApplicationInfo(getPackageName(), 0);
            String de = ai.deviceProtectedDataDir;
            String ce = ai.dataDir;
            if (de == null || ce == null || de.isEmpty() || ce.isEmpty()) {
                throw fail("missing DE/CE dir: de=" + de + " ce=" + ce);
            }
            if (de.equals(ce)) {
                throw fail("DE and CE data dirs are aliased to the same path: " + de);
            }
            android.content.Context deCtx = createDeviceProtectedStorageContext();
            java.io.File deDir = deCtx.getDir("rc70_chimera", MODE_PRIVATE);
            java.io.File ceDir = getDir("rc70_chimera", MODE_PRIVATE);
            if (deDir.getAbsolutePath().equals(ceDir.getAbsolutePath())) {
                throw fail("DE and CE getDir resolved to identical path: " + deDir);
            }
            java.io.File deFile = new java.io.File(deDir, "current_config.fb");
            java.io.File ceFile = new java.io.File(ceDir, "current_config.fb");
            byte[] payload = "rc70-chimera-de-ok".getBytes(java.nio.charset.StandardCharsets.UTF_8);
            try {
                try (java.io.FileOutputStream fos = new java.io.FileOutputStream(deFile)) {
                    fos.write(payload);
                }
                // Simulate CE legacy cleanup immediately after DE write.
                //noinspection ResultOfMethodCallIgnored
                ceFile.delete();
                if (!deFile.exists() || deFile.length() != payload.length) {
                    throw fail("CE delete destroyed DE file! exists=" + deFile.exists()
                            + " len=" + deFile.length());
                }
                byte[] readBack = java.nio.file.Files.readAllBytes(deFile.toPath());
                if (!java.util.Arrays.equals(payload, readBack)) {
                    throw fail("DE file contents corrupted after CE cleanup");
                }
            } finally {
                //noinspection ResultOfMethodCallIgnored
                deFile.delete();
                //noinspection ResultOfMethodCallIgnored
                ceFile.delete();
            }
            return "de=" + de + " ce=" + ce + " deFilePreservedAfterCeDelete=true";
        });
        // RC-71: SafetyCenterManager (framework-permission-s.jar) must be non-null via
        // getSystemService(SafetyCenterManager.class) and honestly report disabled on OH,
        // preventing null-manager NPEs in Official GMS credential ModuleInitializer.
        check("svc:rc71-safety-center-manager-nonnull", () -> {
            Class<?> scmClass = Class.forName("android.safetycenter.SafetyCenterManager");
            Object scm = getSystemService(scmClass);
            if (scm == null) {
                throw fail("getSystemService(SafetyCenterManager.class) returned null");
            }
            Object enabled = scmClass.getMethod("isSafetyCenterEnabled").invoke(scm);
            if (!(enabled instanceof Boolean) || ((Boolean) enabled)) {
                throw fail("expected isSafetyCenterEnabled()==false on OH, got " + enabled);
            }
            Object data = scmClass.getMethod("getSafetyCenterData").invoke(scm);
            if (data == null) {
                throw fail("getSafetyCenterData() returned null");
            }
            return "SafetyCenterManager non-null, isSafetyCenterEnabled=false, data=" + data.getClass().getSimpleName();
        });
        // An activity that calls recreate() is destroyed and a new instance brought up with the
        // state it saved, as when an app applies a new theme or language.
        check("am:recreate", () -> {
            runOnUiThread(() -> startActivity(new Intent(this, RecreateActivity.class)));
            boolean recreated = RecreateActivity.SECOND.await(10, TimeUnit.SECONDS);
            RecreateActivity open = RecreateActivity.current;
            if (open != null) runOnUiThread(open::finish);
            RecreateActivity.FINISHED.await(5, TimeUnit.SECONDS);
            if (!recreated) {
                throw fail("recreate() brought no new instance up in 10 s (" + RecreateActivity.instances + " created)");
            }
            if (RecreateActivity.savedSeen != 42) throw fail("a new instance came up without the state the first saved");
            return "a new instance came up with the state the first saved";
        });
        // A focused editor gets the soft keyboard: the input method manager serves it, and the
        // window's insets report the keyboard. Last, as its activity stays up over this one.
        check("svc:input_method", () -> {
            runOnUiThread(() -> startActivity(new Intent(this, KeyboardActivity.class)));
            if (!KeyboardActivity.KEYBOARD.await(15, TimeUnit.SECONDS)) throw fail(KeyboardActivity.keyboardDetail);
            if (!KeyboardActivity.keyboardPassed) throw fail(KeyboardActivity.keyboardDetail);
            return KeyboardActivity.keyboardDetail;
        });
        // Then a dialog over that editor, closed: WMS gives window focus back to the window under it.
        check("wm:focus-handoff", () -> {
            if (!KeyboardActivity.HANDOFF.await(15, TimeUnit.SECONDS)) throw fail(KeyboardActivity.handoffDetail);
            if (!KeyboardActivity.handoffPassed) throw fail(KeyboardActivity.handoffDetail);
            return KeyboardActivity.handoffDetail;
        });
        // Last, as on Android the chooser stays up over this one. Starting an activity nothing handles
        // throws ActivityNotFoundException, by action from the main thread (onCreate) and from this
        // one, and by name; Intent.createChooser over it opens the chooser and does not throw.
        check("am:start-unresolved", () -> {
            if (mainThreadStart != null) throw fail("from the main thread: " + mainThreadStart);
            try {
                startActivity(new Intent(PREFIX + "NOTHING_HANDLES_THIS"));
                throw fail("startActivity from a worker thread returned for an intent nothing handles; "
                        + "Android throws ActivityNotFoundException");
            } catch (ActivityNotFoundException expected) {
            }
            try {
                startActivity(new Intent().setClassName("org.westlake.probe.absent", "org.westlake.probe.absent.Main"));
                throw fail("startActivity returned for an activity of a package that is not installed; "
                        + "Android throws ActivityNotFoundException");
            } catch (ActivityNotFoundException expected) {
            }
            try {
                startActivity(Intent.createChooser(new Intent(PREFIX + "NOTHING_HANDLES_THIS"), "probe"));
            } catch (ActivityNotFoundException e) {
                throw fail("a chooser over an intent nothing handles threw ActivityNotFoundException; "
                        + "Android's chooser opens and says that nothing does");
            }
            // Every Android device has these screens, and apps start them unguarded: one of Settings',
            // the VPN consent that VpnService.prepare names, and the document picker.
            Intent[] screens = {
                    new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:" + getPackageName())),
                    android.net.VpnService.prepare(this),
                    new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"),
            };
            for (Intent screen : screens) {
                if (screen == null) continue; // VPN consent already given: prepare names no screen
                try {
                    startActivityForResult(screen, 11);
                } catch (ActivityNotFoundException e) {
                    throw fail("a screen every Android device has threw ActivityNotFoundException: " + screen);
                }
            }
            return "ActivityNotFoundException from the main thread and a worker thread, by action and by name; "
                    + "a chooser over the intent does not throw, nor do a screen of Settings, VPN consent "
                    + "and the document picker";
        });
        line("done", "", "");
    }

    /** A toast's callbacks, as the toast manager reports it shown and hidden. */
    private static final class ToastWatch extends Toast.Callback {
        final CountDownLatch shown = new CountDownLatch(1);
        final CountDownLatch hidden = new CountDownLatch(1);
        volatile long shownAt;
        volatile long hiddenAt;

        @Override
        public void onToastShown() {
            shownAt = SystemClock.uptimeMillis();
            shown.countDown();
        }

        @Override
        public void onToastHidden() {
            hiddenAt = SystemClock.uptimeMillis();
            hidden.countDown();
        }
    }

    private static final class NsdRegWatch implements android.net.nsd.NsdManager.RegistrationListener {
        final CountDownLatch registered = new CountDownLatch(1);
        final CountDownLatch unregistered = new CountDownLatch(1);
        volatile int err;

        @Override public void onRegistrationFailed(android.net.nsd.NsdServiceInfo i, int code) { err = code; }
        @Override public void onUnregistrationFailed(android.net.nsd.NsdServiceInfo i, int code) { err = code; }
        @Override public void onServiceRegistered(android.net.nsd.NsdServiceInfo i) { registered.countDown(); }
        @Override public void onServiceUnregistered(android.net.nsd.NsdServiceInfo i) { unregistered.countDown(); }
    }

    private static final class NsdDiscWatch implements android.net.nsd.NsdManager.DiscoveryListener {
        final CountDownLatch started = new CountDownLatch(1);
        final CountDownLatch found = new CountDownLatch(1);
        final CountDownLatch stopped = new CountDownLatch(1);
        volatile android.net.nsd.NsdServiceInfo foundInfo;
        volatile int err;

        @Override public void onStartDiscoveryFailed(String t, int code) { err = code; }
        @Override public void onStopDiscoveryFailed(String t, int code) { err = code; }
        @Override public void onDiscoveryStarted(String t) { started.countDown(); }
        @Override public void onDiscoveryStopped(String t) { stopped.countDown(); }
        @Override public void onServiceFound(android.net.nsd.NsdServiceInfo i) { foundInfo = i; found.countDown(); }
        @Override public void onServiceLost(android.net.nsd.NsdServiceInfo i) {}
    }

    private static final class NsdResolveWatch implements android.net.nsd.NsdManager.ResolveListener {
        final CountDownLatch resolved = new CountDownLatch(1);
        volatile android.net.nsd.NsdServiceInfo resolvedInfo;
        volatile int err;

        @Override public void onResolveFailed(android.net.nsd.NsdServiceInfo i, int code) { err = code; }
        @Override public void onServiceResolved(android.net.nsd.NsdServiceInfo i) { resolvedInfo = i; resolved.countDown(); }
    }

    private static final class NoopServiceConnection implements android.content.ServiceConnection {
        @Override public void onServiceConnected(ComponentName n, android.os.IBinder b) {}
        @Override public void onServiceDisconnected(ComponentName n) {}
    }

    /** What handles the intent on this device, or ABSENT when nothing does. */
    private static String handlers(PackageManager pm, Intent intent, String what) throws Outcome {
        List<ResolveInfo> found = pm.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY);
        if (found == null || found.isEmpty()) throw absent("nothing handles " + what + " on this device");
        return found.size() + " handle " + what + ", " + found.get(0).activityInfo.packageName + " first";
    }
}
