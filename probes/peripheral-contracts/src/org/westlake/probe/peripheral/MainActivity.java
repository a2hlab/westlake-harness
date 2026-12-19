package org.westlake.probe.peripheral;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.database.Cursor;
import android.graphics.ImageFormat;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.location.LocationManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.Image;
import android.media.ImageReader;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaRecorder;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Log;
import android.util.Size;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.ByteBuffer;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Phase 2 white-box peripheral & interaction L2 contract probe:
 *   1. cam2:enumerate-and-characteristics
 *   2. cam2:open-and-preview-frame
 *   3. audio:record-init-and-read
 *   4. media:encoder-h264-roundtrip
 *   5. loc:manager-providers
 *   6. sensor:list-and-accel-event
 *   7. ime:insets-and-utf8-clipboard
 *   8. storage:mediastore-and-extfiles
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";
    private TextView statusView;
    private EditText editText;

    private static void emit(String name, String status, String detail, StringBuilder sb) {
        String line = "[WL-CONTRACT] " + name + " " + status + " " + detail;
        Log.w(TAG, line);
        System.err.println(line);
        sb.append(line).append('\n');
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        editText = new EditText(this);
        editText.setHint("IME Probe Input");
        statusView = new TextView(this);
        statusView.setText("Running peripheral-contracts...");
        root.addView(editText);
        root.addView(statusView);
        setContentView(root);

        new Handler(Looper.getMainLooper()).postDelayed(() -> new Thread(this::runAll, "periph-probe").start(), 600);
    }

    private void runAll() {
        StringBuilder sb = new StringBuilder();
        String camId = checkCameraEnum(sb);
        checkCameraOpenAndPreview(camId, sb);
        checkAudioRecord(sb);
        checkMediaCodecEncoder(sb);
        checkLocation(sb);
        checkSensors(sb);
        checkImeInsetsClipboard(sb);
        checkMediaStoreAndStorage(sb);

        String doneLine = "[WL-CONTRACT] done";
        Log.w(TAG, doneLine);
        System.err.println(doneLine);
        sb.append(doneLine);
        final String text = sb.toString();
        runOnUiThread(() -> statusView.setText(text));
    }

    private String checkCameraEnum(StringBuilder sb) {
        try {
            CameraManager cm = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
            if (cm == null) {
                emit("cam2:enumerate-and-characteristics", "FAIL", "CameraManager is null", sb);
                return null;
            }
            String[] ids = cm.getCameraIdList();
            if (ids == null || ids.length == 0) {
                emit("cam2:enumerate-and-characteristics", "FAIL", "getCameraIdList empty", sb);
                return null;
            }
            String firstId = ids[0];
            CameraCharacteristics cc = cm.getCameraCharacteristics(firstId);
            Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
            Integer orient = cc.get(CameraCharacteristics.SENSOR_ORIENTATION);
            StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            Size[] yuvSizes = map != null ? map.getOutputSizes(ImageFormat.YUV_420_888) : null;
            int nSizes = yuvSizes != null ? yuvSizes.length : 0;
            emit("cam2:enumerate-and-characteristics", nSizes > 0 ? "PASS" : "FAIL",
                    "count=" + ids.length + " first=" + firstId + " facing=" + facing
                            + " orient=" + orient + " yuvSizes=" + nSizes, sb);
            return firstId;
        } catch (Throwable t) {
            emit("cam2:enumerate-and-characteristics", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            return null;
        }
    }

    private static final class PreviewSessionCb extends CameraCaptureSession.StateCallback {
        private final CameraDevice camera;
        private final ImageReader reader;
        private final Handler h;
        private final AtomicReference<CameraCaptureSession> sessRef;
        private final AtomicReference<String> errRef;
        private final CountDownLatch openLatch;

        PreviewSessionCb(CameraDevice camera, ImageReader reader, Handler h,
                AtomicReference<CameraCaptureSession> sessRef,
                AtomicReference<String> errRef, CountDownLatch openLatch) {
            this.camera = camera;
            this.reader = reader;
            this.h = h;
            this.sessRef = sessRef;
            this.errRef = errRef;
            this.openLatch = openLatch;
        }

        @Override
        public void onConfigured(CameraCaptureSession session) {
            sessRef.set(session);
            try {
                CaptureRequest.Builder b = camera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                b.addTarget(reader.getSurface());
                session.setRepeatingRequest(b.build(), null, h);
            } catch (Throwable t) {
                errRef.set("setRepeatingRequest: " + t);
            }
            openLatch.countDown();
        }

        @Override
        public void onConfigureFailed(CameraCaptureSession session) {
            errRef.set("onConfigureFailed");
            openLatch.countDown();
        }
    }

    private static final class PreviewDeviceCb extends CameraDevice.StateCallback {
        private final ImageReader reader;
        private final Handler h;
        private final AtomicReference<CameraDevice> devRef;
        private final AtomicReference<CameraCaptureSession> sessRef;
        private final AtomicReference<String> errRef;
        private final CountDownLatch openLatch;

        PreviewDeviceCb(ImageReader reader, Handler h,
                AtomicReference<CameraDevice> devRef,
                AtomicReference<CameraCaptureSession> sessRef,
                AtomicReference<String> errRef, CountDownLatch openLatch) {
            this.reader = reader;
            this.h = h;
            this.devRef = devRef;
            this.sessRef = sessRef;
            this.errRef = errRef;
            this.openLatch = openLatch;
        }

        @Override
        public void onOpened(CameraDevice camera) {
            devRef.set(camera);
            try {
                camera.createCaptureSession(
                        Collections.singletonList(reader.getSurface()),
                        new PreviewSessionCb(camera, reader, h, sessRef, errRef, openLatch), h);
            } catch (Throwable t) {
                errRef.set("createCaptureSession: " + t);
                openLatch.countDown();
            }
        }

        @Override
        public void onDisconnected(CameraDevice camera) {
            errRef.set("onDisconnected");
            openLatch.countDown();
        }

        @Override
        public void onError(CameraDevice camera, int error) {
            errRef.set("onError=" + error);
            openLatch.countDown();
        }
    }

    private void checkCameraOpenAndPreview(String camId, StringBuilder sb) {
        if (camId == null) {
            emit("cam2:open-and-preview-frame", "FAIL", "no camera id", sb);
            return;
        }
        HandlerThread ht = new HandlerThread("cam2-probe");
        ht.start();
        Handler h = new Handler(ht.getLooper());
        ImageReader reader = null;
        final AtomicReference<CameraDevice> devRef = new AtomicReference<>();
        final AtomicReference<CameraCaptureSession> sessRef = new AtomicReference<>();
        final AtomicReference<String> errRef = new AtomicReference<>();
        final CountDownLatch openLatch = new CountDownLatch(1);
        final CountDownLatch frameLatch = new CountDownLatch(1);
        final AtomicInteger frameCount = new AtomicInteger(0);
        final AtomicInteger firstBytes = new AtomicInteger(0);
        try {
            CameraManager cm = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
            reader = ImageReader.newInstance(640, 480, ImageFormat.YUV_420_888, 2);
            reader.setOnImageAvailableListener(r -> {
                try (Image img = r.acquireLatestImage()) {
                    if (img != null) {
                        int n = frameCount.incrementAndGet();
                        if (n == 1 && img.getPlanes().length > 0) {
                            firstBytes.set(img.getPlanes()[0].getBuffer().remaining());
                        }
                        frameLatch.countDown();
                    }
                } catch (Throwable ignored) {}
            }, h);

            cm.openCamera(camId, new PreviewDeviceCb(reader, h, devRef, sessRef, errRef, openLatch), h);

            boolean opened = openLatch.await(5, TimeUnit.SECONDS);
            boolean gotFrame = opened && errRef.get() == null && frameLatch.await(5, TimeUnit.SECONDS);
            if (gotFrame) {
                emit("cam2:open-and-preview-frame", "PASS",
                        "frames=" + frameCount.get() + " yPlaneBytes=" + firstBytes.get(), sb);
            } else {
                emit("cam2:open-and-preview-frame", "FAIL",
                        "opened=" + opened + " err=" + errRef.get() + " frames=" + frameCount.get(), sb);
            }
        } catch (Throwable t) {
            emit("cam2:open-and-preview-frame", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        } finally {
            try { if (sessRef.get() != null) sessRef.get().close(); } catch (Throwable ignored) {}
            try { if (devRef.get() != null) devRef.get().close(); } catch (Throwable ignored) {}
            try { if (reader != null) reader.close(); } catch (Throwable ignored) {}
            ht.quitSafely();
        }
    }

    private void checkAudioRecord(StringBuilder sb) {
        AudioRecord rec = null;
        try {
            int minBuf = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minBuf <= 0) {
                emit("audio:record-init-and-read", "FAIL", "getMinBufferSize=" + minBuf, sb);
                return;
            }
            rec = new AudioRecord(MediaRecorder.AudioSource.MIC, 16000,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(minBuf, 4096));
            int state = rec.getState();
            if (state != AudioRecord.STATE_INITIALIZED) {
                emit("audio:record-init-and-read", "FAIL", "minBuf=" + minBuf + " state=" + state + " (not initialized)", sb);
                return;
            }
            rec.startRecording();
            short[] pcm = new short[1600];
            int n = rec.read(pcm, 0, pcm.length);
            rec.stop();
            emit("audio:record-init-and-read", n > 0 ? "PASS" : "FAIL",
                    "minBuf=" + minBuf + " readSamples=" + n, sb);
        } catch (Throwable t) {
            emit("audio:record-init-and-read", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        } finally {
            try { if (rec != null) rec.release(); } catch (Throwable ignored) {}
        }
    }

    private void checkMediaCodecEncoder(StringBuilder sb) {
        MediaCodec enc = null;
        try {
            enc = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
            MediaFormat fmt = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, 320, 240);
            fmt.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible);
            fmt.setInteger(MediaFormat.KEY_BIT_RATE, 400000);
            fmt.setInteger(MediaFormat.KEY_FRAME_RATE, 30);
            fmt.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
            enc.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            enc.start();

            int frameSize = 320 * 240 * 3 / 2;
            byte[] yuv = new byte[frameSize];
            for (int i = 0; i < 320 * 240; i++) yuv[i] = (byte) (64 + (i % 64));
            for (int i = 320 * 240; i < frameSize; i++) yuv[i] = (byte) 128;

            int sent = 0;
            int outBytes = 0;
            int outPackets = 0;
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            long deadline = System.currentTimeMillis() + 5000;
            boolean eosSent = false;
            boolean eosGot = false;

            while (System.currentTimeMillis() < deadline && !eosGot) {
                if (!eosSent) {
                    int inIdx = enc.dequeueInputBuffer(20000);
                    if (inIdx >= 0) {
                        ByteBuffer inBuf = enc.getInputBuffer(inIdx);
                        if (sent < 5 && inBuf != null && inBuf.capacity() >= frameSize) {
                            inBuf.clear();
                            inBuf.put(yuv);
                            enc.queueInputBuffer(inIdx, 0, frameSize, sent * 33333L, 0);
                            sent++;
                        } else {
                            enc.queueInputBuffer(inIdx, 0, 0, sent * 33333L, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            eosSent = true;
                        }
                    }
                }
                int outIdx = enc.dequeueOutputBuffer(info, 20000);
                if (outIdx >= 0) {
                    if (info.size > 0) {
                        outBytes += info.size;
                        outPackets++;
                    }
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                        eosGot = true;
                    }
                    enc.releaseOutputBuffer(outIdx, false);
                }
            }
            emit("media:encoder-h264-roundtrip", outBytes > 0 ? "PASS" : "FAIL",
                    "sent=" + sent + " outPackets=" + outPackets + " outBytes=" + outBytes + " eos=" + eosGot, sb);
        } catch (Throwable t) {
            emit("media:encoder-h264-roundtrip", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        } finally {
            try { if (enc != null) { enc.stop(); enc.release(); } } catch (Throwable ignored) {}
        }
    }

    private void checkLocation(StringBuilder sb) {
        try {
            LocationManager lm = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
            if (lm == null) {
                emit("loc:manager-providers", "FAIL", "LocationManager is null", sb);
                return;
            }
            List<String> all = lm.getAllProviders();
            List<String> enabled = lm.getProviders(true);
            boolean isOn = lm.isLocationEnabled();
            emit("loc:manager-providers", (all != null && !all.isEmpty()) ? "PASS" : "FAIL",
                    "enabled=" + isOn + " all=" + all + " active=" + enabled, sb);
        } catch (Throwable t) {
            emit("loc:manager-providers", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private static final class AccelListener implements SensorEventListener {
        private final AtomicInteger events;
        private final CountDownLatch latch;
        private final AtomicReference<String> sample;
        AccelListener(AtomicInteger events, CountDownLatch latch, AtomicReference<String> sample) {
            this.events = events;
            this.latch = latch;
            this.sample = sample;
        }
        @Override public void onSensorChanged(SensorEvent e) {
            int n = events.incrementAndGet();
            if (n == 1 && e != null && e.values != null && e.values.length > 0 && sample != null) {
                StringBuilder vs = new StringBuilder();
                int lim = Math.min(3, e.values.length);
                for (int i = 0; i < lim; i++) {
                    if (i > 0) vs.append(',');
                    vs.append(String.format(java.util.Locale.US, "%.2f", e.values[i]));
                }
                sample.set(vs.toString());
            }
            latch.countDown();
        }
        @Override public void onAccuracyChanged(Sensor s, int a) {}
    }

    private void checkSensors(StringBuilder sb) {
        try {
            SensorManager sm = (SensorManager) getSystemService(Context.SENSOR_SERVICE);
            if (sm == null) {
                emit("sensor:list-and-accel-event", "FAIL", "SensorManager is null", sb);
                emit("sensor:live-hardware-event", "FAIL", "SensorManager is null", sb);
                return;
            }
            List<Sensor> all = sm.getSensorList(Sensor.TYPE_ALL);
            Sensor accel = sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            if (all == null || all.isEmpty() || accel == null) {
                emit("sensor:list-and-accel-event", "FAIL",
                        "count=" + (all == null ? 0 : all.size()) + " accel=" + (accel != null), sb);
            } else {
                CountDownLatch latch = new CountDownLatch(1);
                AtomicInteger events = new AtomicInteger(0);
                AtomicReference<String> sample = new AtomicReference<>("");
                SensorEventListener listener = new AccelListener(events, latch, sample);
                boolean reg = sm.registerListener(listener, accel, SensorManager.SENSOR_DELAY_UI);
                boolean got = reg && latch.await(3, TimeUnit.SECONDS);
                sm.unregisterListener(listener);
                emit("sensor:list-and-accel-event", got ? "PASS" : "FAIL",
                        "count=" + all.size() + " reg=" + reg + " events=" + events.get()
                                + (sample.get().isEmpty() ? "" : " xyz=[" + sample.get() + "]"), sb);
            }

            // Live hardware event contract on permission-free continuous/on-change OH sensors
            // (GRAVITY / MAGNETIC_FIELD / ORIENTATION / ROTATION_VECTOR / LIGHT).
            int[] candidates = new int[]{
                Sensor.TYPE_GRAVITY,
                Sensor.TYPE_MAGNETIC_FIELD,
                Sensor.TYPE_ORIENTATION,
                Sensor.TYPE_ROTATION_VECTOR,
                Sensor.TYPE_LIGHT,
            };
            Sensor picked = null;
            for (int t : candidates) {
                picked = sm.getDefaultSensor(t);
                if (picked != null) break;
            }
            if (picked == null) {
                emit("sensor:live-hardware-event", "FAIL",
                        "count=" + (all == null ? 0 : all.size()) + " no-live-sensor", sb);
            } else {
                CountDownLatch latch2 = new CountDownLatch(1);
                AtomicInteger events2 = new AtomicInteger(0);
                AtomicReference<String> sample2 = new AtomicReference<>("");
                SensorEventListener listener2 = new AccelListener(events2, latch2, sample2);
                boolean reg2 = sm.registerListener(listener2, picked, SensorManager.SENSOR_DELAY_UI);
                boolean got2 = reg2 && latch2.await(3, TimeUnit.SECONDS);
                sm.unregisterListener(listener2);
                emit("sensor:live-hardware-event", got2 ? "PASS" : "FAIL",
                        "count=" + all.size() + " type=" + picked.getType()
                                + " name=" + picked.getName()
                                + " reg=" + reg2 + " events=" + events2.get()
                                + (sample2.get().isEmpty() ? "" : " vals=[" + sample2.get() + "]"), sb);
            }
        } catch (Throwable t) {
            emit("sensor:list-and-accel-event", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
            emit("sensor:live-hardware-event", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkImeInsetsClipboard(StringBuilder sb) {
        try {
            InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            final String sample = "香港八達通 Octopus 123";
            final AtomicReference<String> clipRead = new AtomicReference<>();
            final AtomicReference<String> insetsStr = new AtomicReference<>();
            CountDownLatch uiLatch = new CountDownLatch(1);
            runOnUiThread(() -> {
                try {
                    editText.requestFocus();
                    WindowInsets wi = getWindow().getDecorView().getRootWindowInsets();
                    if (wi != null) {
                        insetsStr.set("top=" + wi.getSystemWindowInsetTop() + " bot=" + wi.getSystemWindowInsetBottom());
                    } else {
                        insetsStr.set("null");
                    }
                    if (cm != null) {
                        cm.setPrimaryClip(ClipData.newPlainText("probe", sample));
                        ClipData cd = cm.getPrimaryClip();
                        if (cd != null && cd.getItemCount() > 0 && cd.getItemAt(0).getText() != null) {
                            clipRead.set(cd.getItemAt(0).getText().toString());
                        }
                    }
                } catch (Throwable t) {
                    insetsStr.set("err:" + t.getMessage());
                } finally {
                    uiLatch.countDown();
                }
            });
            uiLatch.await(3, TimeUnit.SECONDS);
            boolean ok = imm != null && sample.equals(clipRead.get());
            emit("ime:insets-and-utf8-clipboard", ok ? "PASS" : "FAIL",
                    "imm=" + (imm != null) + " insets=" + insetsStr.get() + " clipMatch=" + sample.equals(clipRead.get()), sb);
        } catch (Throwable t) {
            emit("ime:insets-and-utf8-clipboard", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }

    private void checkMediaStoreAndStorage(StringBuilder sb) {
        try {
            int mediaCount = -1;
            try (Cursor c = getContentResolver().query(
                    MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                    new String[]{MediaStore.Images.Media._ID}, null, null, null)) {
                mediaCount = c != null ? c.getCount() : -2;
            }
            File dir = getExternalFilesDir(null);
            boolean ioOk = false;
            if (dir != null) {
                File f = new File(dir, "probe_rw.txt");
                try (FileOutputStream fos = new FileOutputStream(f)) {
                    fos.write("ok".getBytes());
                }
                ioOk = f.exists() && f.length() == 2;
                f.delete();
            }
            emit("storage:mediastore-and-extfiles", (mediaCount >= 0 && ioOk) ? "PASS" : "FAIL",
                    "mediaImages=" + mediaCount + " extFilesRw=" + ioOk, sb);
        } catch (Throwable t) {
            emit("storage:mediastore-and-extfiles", "FAIL", t.getClass().getSimpleName() + ": " + t.getMessage(), sb);
        }
    }
}
