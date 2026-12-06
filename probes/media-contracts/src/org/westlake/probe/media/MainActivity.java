package org.westlake.probe.media;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.media.Image;
import android.media.ImageReader;
import android.media.MediaCodec;
import android.media.MediaCodecList;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Log;
import android.view.Surface;
import android.widget.TextView;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Media contracts, measured on the provider.
 *
 * Each check exercises one contract the gap map reports open in many apps, on a one-second clip
 * bundled as an asset (160x120 H.264 at 10 fps, a 1 kHz AAC tone), and prints one line named by the
 * gap-map row it measures:
 *
 *   [WL-CONTRACT] <row id> PASS <what worked>
 *   [WL-CONTRACT] <row id> FAIL <exception or wrong answer>
 *
 * then "[WL-CONTRACT] done". The checks run off the main thread, as apps decode, and each is
 * independent: one failing does not stop the next. media:decode-file, a whole decode through
 * MediaExtractor and MediaCodec, media:decode-surface, the same decode rendered into a Surface
 * (as every video player does), and media:decode-audio, the AAC track decoded to PCM by the
 * decoder MediaCodecList finds for it (as ExoPlayer finds its decoders), have no row of their own.
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";

    static {
        System.loadLibrary("rc58_surface_helper");
    }

    private static native long nativeCreateAospImageReader();
    private static native Surface nativeGetAospSurface(long readerHandle);
    private static native void nativeDestroyAospImageReader(long readerHandle);
    private static native String nativeTestRc61AAudioContinuity();
    private static native String nativeTestAudio44100And48000AAudio();

    private interface Check {
        String run() throws Throwable;
    }

    private static void line(String row, String outcome, String detail) {
        String text = "[" + TAG + "] " + row + " " + outcome + " " + detail;
        System.err.println(text);
        Log.i(TAG, text);
    }

    private static void check(String row, Check check) {
        try {
            line(row, "PASS", check.run());
        } catch (Throwable t) {
            StackTraceElement[] at = t.getStackTrace();
            line(row, "FAIL", t.getClass().getName() + ": " + t.getMessage()
                    + (at.length > 0 ? " at " + at[0] : ""));
        }
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        TextView view = new TextView(this);
        view.setText("Westlake media contracts probe");
        setContentView(view);
        new Thread(this::runAll, "media-contracts").start();
    }

    private void runAll() {
        File clip, large, ogg;
        try {
            clip = copyAsset("clip.mp4");
            large = copyAsset("clip-320.mp4");
            ogg = copyAsset("rc64_seek.ogg");
        } catch (Throwable t) {
            line("probe:media-contracts", "FAIL", "could not stage the clips: " + t);
            line("done", "", "");
            return;
        }
        final String path = clip.getPath();
        // 160x120 is below the smallest size some hardware decoders take, so the larger clip is the
        // one that reaches a hardware decoder where the device has one.
        final String largePath = large.getPath();
        check("jni:android.media.MediaMetadataRetriever", () -> {
            MediaMetadataRetriever retriever = new MediaMetadataRetriever();
            try {
                retriever.setDataSource(path);
                String duration = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
                String mime = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_MIMETYPE);
                Bitmap frame = retriever.getFrameAtTime(0);
                if (duration == null) throw new IllegalStateException("no duration (mime " + mime + ")");
                if (frame == null) throw new IllegalStateException("duration " + duration + " ms but no frame");
                return "duration=" + duration + "ms mime=" + mime + " frame=" + frame.getWidth() + "x" + frame.getHeight();
            } finally {
                retriever.release();
            }
        });
        check("jni:android.media.MediaExtractor", () -> {
            MediaExtractor extractor = new MediaExtractor();
            try {
                extractor.setDataSource(path);
                int tracks = extractor.getTrackCount();
                StringBuilder mimes = new StringBuilder();
                for (int i = 0; i < tracks; i++) {
                    mimes.append(i == 0 ? "" : ",").append(extractor.getTrackFormat(i).getString(MediaFormat.KEY_MIME));
                }
                if (tracks == 0) throw new IllegalStateException("no tracks");
                extractor.selectTrack(0);
                int size = extractor.readSampleData(ByteBuffer.allocate(256 * 1024), 0);
                if (size <= 0) throw new IllegalStateException("tracks " + mimes + " but no sample data");
                return "tracks=" + tracks + " (" + mimes + ") firstSample=" + size + "B";
            } finally {
                extractor.release();
            }
        });
        // MediaCodec on its own, then a whole decode through MediaExtractor, which apps also do: a
        // decode that fails on the extractor says nothing about the codec.
        check("jni:android.media.MediaCodec", () -> {
            MediaCodec codec = MediaCodec.createDecoderByType("video/avc");
            try {
                String name = codec.getName();
                codec.configure(MediaFormat.createVideoFormat("video/avc", 160, 120), null, null, 0);
                codec.start();
                int input = codec.dequeueInputBuffer(1000000);
                codec.stop();
                if (input < 0) throw new IllegalStateException(name + " gave no input buffer in 1 s");
                return "decoder=" + name + " configured and started, input buffer " + input;
            } finally {
                codec.release();
            }
        });
        check("media:decode-file", () -> decodeVideo(path, null));
        check("media:decode-hw", () -> decodeVideo(largePath, null));
        check("media:decode-surface", () -> decodeToSurface(largePath));
        check("jni:android.media.ImageReader", () -> decodeToImageReader(largePath));
        check("media:imagereader-hardwarebuffer", () -> imageReaderHardwareBuffer());
        check("media:rc58-configure-aosp-surface-no-segv", () -> rc58ConfigureAospSurface());
        check("media:audio-44100-48000-stutter-gate", () -> audio44100And48000StutterGate());
        check("media:rc61-aaudio-zero-xrun", () -> {
            String res = nativeTestRc61AAudioContinuity();
            if (res == null) throw new IllegalStateException("nativeTestRc61AAudioContinuity returned null");
            if (res.startsWith("PASS:")) return res.substring(5);
            if (res.startsWith("ABSENT:")) return "skip_no_oh_sink(" + res.substring(7) + ")";
            throw new IllegalStateException("RC-61 audio continuity failed: " + res);
        });
        check("media:rc64-mediaplayer-ogg-seek", () -> rc64MediaPlayerOggSeek(ogg));
        check("media:rc67-mediacodec-async-error-nonnull-exception", () -> rc67MediaCodecAsyncErrorNonNull());
        check("jni:android.media.AudioTrack", () -> {
            int rate = 48000;
            int min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
            if (min <= 0) throw new IllegalStateException("getMinBufferSize=" + min);
            AudioTrack track = new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build())
                    .setAudioFormat(new AudioFormat.Builder().setSampleRate(rate)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setBufferSizeInBytes(min * 2).build();
            try {
                short[] silence = new short[rate / 10 * 2];
                track.play();
                int written = track.write(silence, 0, silence.length);
                track.stop();
                if (written <= 0) throw new IllegalStateException("write returned " + written);
                return "minBuffer=" + min + "B wrote=" + written + " samples";
            } finally {
                track.release();
            }
        });
        // Last, so that a decoder that takes the process down cannot cost the other rows a result.
        check("media:decode-audio", () -> decodeAudio(path));
        line("done", "", "");
    }


    /**
     * Permanent L2 audio gate (media:audio-44100-48000-stutter-gate):
     * Plays 2.0 s of 440 Hz stereo sine wave at BOTH 48000 Hz and 44100 Hz via AudioTrack
     * (and exercises AAudio via JNI when libaaudio.so is present). Asserts:
     *   1. Stream start succeeds and playback head advances (catches OH StartAudioStream failures
     *      such as OP6T -62980126 / 4231987170 that silent short AudioTrack writes otherwise mask),
     *   2. getUnderrunCount() == 0 (bounded threshold 0),
     *   3. Wall-clock elapsed duration matches nominal 2000 ms PCM duration within +-10%
     *      ([1800, 2200] ms), catching clock stalls and silent-discard sinks,
     *   4. Playback head advances continuously with max stall interval <= 100 ms.
     */
    private static String audio44100And48000StutterGate() throws Throwable {
        StringBuilder summary = new StringBuilder();
        StringBuilder failures = new StringBuilder();

        for (int rate : new int[]{48000, 44100}) {
            String r = runSingleAudioTrackStutterGate(rate);
            if (summary.length() > 0) summary.append("; ");
            summary.append("AT").append(rate).append("=").append(r);
            if (!r.startsWith("OK(")) {
                if (failures.length() > 0) failures.append("; ");
                failures.append("AT").append(rate).append(":").append(r);
            }
        }

        String aaudio = nativeTestAudio44100And48000AAudio();
        if (aaudio == null) aaudio = "FAIL:null_jni_return";
        summary.append("; AA=").append(aaudio);
        if (!aaudio.startsWith("PASS:") && !aaudio.startsWith("ABSENT:")) {
            if (failures.length() > 0) failures.append("; ");
            failures.append("AA:").append(aaudio);
        }

        if (failures.length() > 0) {
            throw new IllegalStateException(failures.toString() + " | all=[" + summary + "]");
        }
        return summary.toString();
    }

    private static String runSingleAudioTrackStutterGate(int rate) {
        final int durationSec = 2;
        final long totalFrames = (long) rate * durationSec;
        final int channels = 2;
        final int bytesPerFrame = channels * 2;
        int minBuf = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO,
                AudioFormat.ENCODING_PCM_16BIT);
        if (minBuf <= 0) {
            return "FAIL(minBuf=" + minBuf + ")";
        }
        int bufBytes = Math.max(minBuf * 2, (rate / 10) * bytesPerFrame); // >= 100 ms ring
        AudioTrack track = null;
        try {
            track = new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_GAME)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build())
                    .setAudioFormat(new AudioFormat.Builder()
                            .setSampleRate(rate)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .build())
                    .setBufferSizeInBytes(bufBytes)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build();
            if (track.getState() != AudioTrack.STATE_INITIALIZED) {
                return "FAIL(init_state=" + track.getState() + ")";
            }

            final int chunkFrames = rate / 50; // 20 ms chunks (960 @ 48k, 882 @ 44.1k)
            short[] pcm = new short[chunkFrames * channels];
            double phase = 0.0;
            final double step = 2.0 * Math.PI * 440.0 / rate;

            long tStart = SystemClock.elapsedRealtime();
            track.play();
            int playState = track.getPlayState();
            if (playState != AudioTrack.PLAYSTATE_PLAYING) {
                return "FAIL(playState=" + playState + ")";
            }

            long framesWritten = 0;
            long lastHead = track.getPlaybackHeadPosition() & 0xFFFFFFFFL;
            long lastHeadAdvanceMs = tStart;
            long firstHeadAdvanceMs = -1;
            long maxHeadStallMs = 0;
            long lastWriteProgressMs = tStart;

            while (framesWritten < totalFrames) {
                int nFrames = (int) Math.min(chunkFrames, totalFrames - framesWritten);
                for (int i = 0; i < nFrames; i++) {
                    short v = (short) (1200.0 * Math.sin(phase));
                    pcm[2 * i] = v;
                    pcm[2 * i + 1] = v;
                    phase += step;
                    if (phase > 2.0 * Math.PI) phase -= 2.0 * Math.PI;
                }
                int sampleOff = 0;
                int sampleRem = nFrames * channels;
                while (sampleRem > 0) {
                    int w = track.write(pcm, sampleOff, sampleRem, AudioTrack.WRITE_NON_BLOCKING);
                    long now = SystemClock.elapsedRealtime();
                    long head = track.getPlaybackHeadPosition() & 0xFFFFFFFFL;
                    if (head > lastHead) {
                        if (firstHeadAdvanceMs < 0) firstHeadAdvanceMs = now;
                        long stall = now - lastHeadAdvanceMs;
                        if (firstHeadAdvanceMs > 0 && stall > maxHeadStallMs) {
                            maxHeadStallMs = stall;
                        }
                        lastHead = head;
                        lastHeadAdvanceMs = now;
                    } else if (firstHeadAdvanceMs > 0) {
                        long stall = now - lastHeadAdvanceMs;
                        if (stall > maxHeadStallMs) maxHeadStallMs = stall;
                    }

                    if (w < 0) {
                        return "FAIL(write_err=" + w + ",head=" + lastHead + ",written=" + framesWritten + ")";
                    }
                    if (w > 0) {
                        sampleOff += w;
                        sampleRem -= w;
                        framesWritten += w / channels;
                        lastWriteProgressMs = now;
                    } else {
                        if (now - lastWriteProgressMs > 500) {
                            int ur = track.getUnderrunCount();
                            return "FAIL(drain_stall_500ms,playState=" + track.getPlayState()
                                    + ",head=" + lastHead + ",written=" + framesWritten + "/" + totalFrames
                                    + ",underruns=" + ur + ",wall=" + (now - tStart) + "ms)";
                        }
                        try { Thread.sleep(2); } catch (InterruptedException ignored) {}
                    }
                }
            }

            // Wait briefly for buffered tail to play out (up to 500 ms).
            long drainDeadline = SystemClock.elapsedRealtime() + 500;
            long targetHead = (long) (totalFrames * 0.90);
            while (SystemClock.elapsedRealtime() < drainDeadline) {
                long now = SystemClock.elapsedRealtime();
                long head = track.getPlaybackHeadPosition() & 0xFFFFFFFFL;
                if (head > lastHead) {
                    if (firstHeadAdvanceMs < 0) firstHeadAdvanceMs = now;
                    long stall = now - lastHeadAdvanceMs;
                    if (firstHeadAdvanceMs > 0 && stall > maxHeadStallMs) maxHeadStallMs = stall;
                    lastHead = head;
                    lastHeadAdvanceMs = now;
                }
                if (lastHead >= targetHead) break;
                try { Thread.sleep(10); } catch (InterruptedException ignored) {}
            }

            long wallMs = SystemClock.elapsedRealtime() - tStart;
            int underruns = track.getUnderrunCount();
            track.stop();

            final long nominalMs = durationSec * 1000L;
            final boolean headOk = lastHead >= targetHead;
            final boolean wallOk = wallMs >= (long) (nominalMs * 0.90) && wallMs <= (long) (nominalMs * 1.10);
            final boolean underrunOk = underruns == 0;
            final boolean stallOk = firstHeadAdvanceMs > 0 && maxHeadStallMs <= 100;

            String metrics = "wall=" + wallMs + "ms,head=" + lastHead + "/" + totalFrames
                    + ",underruns=" + underruns + ",maxStall=" + maxHeadStallMs + "ms";
            if (!headOk || !wallOk || !underrunOk || !stallOk) {
                return "FAIL(" + metrics + ",headOk=" + headOk + ",wallOk=" + wallOk
                        + ",urOk=" + underrunOk + ",stallOk=" + stallOk + ")";
            }
            return "OK(" + metrics + ")";
        } catch (Throwable t) {
            return "FAIL(exc=" + t.getClass().getSimpleName() + ":" + t.getMessage() + ")";
        } finally {
            if (track != null) {
                try { track.release(); } catch (Throwable ignored) {}
            }
        }
    }

    /**
     * Decodes the clip's audio track (a 1 kHz AAC tone) to PCM through MediaCodec's input and
     * output ByteBuffers, with the decoder MediaCodecList names for the track's format: the way
     * ExoPlayer finds a decoder, which no app gets by asking for the type alone.
     */
    private static String decodeAudio(String path) throws Throwable {
        MediaExtractor extractor = new MediaExtractor();
        MediaCodec codec = null;
        try {
            extractor.setDataSource(path);
            MediaFormat format = null;
            for (int i = 0; i < extractor.getTrackCount(); i++) {
                MediaFormat f = extractor.getTrackFormat(i);
                if (f.getString(MediaFormat.KEY_MIME).startsWith("audio/")) {
                    extractor.selectTrack(i);
                    format = f;
                    break;
                }
            }
            if (format == null) throw new IllegalStateException("no audio track");
            String name = new MediaCodecList(MediaCodecList.REGULAR_CODECS).findDecoderForFormat(format);
            if (name == null) throw new IllegalStateException("MediaCodecList has no decoder for " + format);
            codec = MediaCodec.createByCodecName(name);
            codec.configure(format, null, null, 0);
            codec.start();
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            long pcm = 0;
            boolean inputDone = false;
            long deadline = System.currentTimeMillis() + 8000;
            while (System.currentTimeMillis() < deadline) {
                if (!inputDone) {
                    int in = codec.dequeueInputBuffer(10000);
                    if (in >= 0) {
                        int size = extractor.readSampleData(codec.getInputBuffer(in), 0);
                        if (size < 0) {
                            codec.queueInputBuffer(in, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            codec.queueInputBuffer(in, 0, size, extractor.getSampleTime(), 0);
                            extractor.advance();
                        }
                    }
                }
                int out = codec.dequeueOutputBuffer(info, 10000);
                if (out >= 0) {
                    ByteBuffer buffer = codec.getOutputBuffer(out);
                    if (buffer != null && info.size > 0) {
                        buffer.limit(info.offset + info.size);
                        buffer.position(info.offset);
                        pcm += buffer.remaining();
                    }
                    codec.releaseOutputBuffer(out, false);
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                }
            }
            MediaFormat output = codec.getOutputFormat();
            codec.stop();
            if (pcm == 0) throw new IllegalStateException("decoder " + name + " produced no PCM in 8 s");
            if (!output.containsKey(MediaFormat.KEY_SAMPLE_RATE) || !output.containsKey(MediaFormat.KEY_CHANNEL_COUNT)) {
                throw new IllegalStateException("decoder " + name + " decoded " + pcm + " bytes but its output format is "
                        + output);
            }
            return "decoder=" + name + " pcm=" + pcm + " " + output.getInteger(MediaFormat.KEY_SAMPLE_RATE) + " Hz "
                    + output.getInteger(MediaFormat.KEY_CHANNEL_COUNT) + " ch";
        } finally {
            if (codec != null) codec.release();
            extractor.release();
        }
    }

    /**
     * Decodes the clip's video track into a Surface over a SurfaceTexture, rendering each frame, and
     * waits for the SurfaceTexture to report one: the path a player's SurfaceView or TextureView takes.
     */
    private static String decodeToSurface(String path) throws Throwable {
        HandlerThread thread = new HandlerThread("decode-surface");
        thread.start();
        SurfaceTexture texture = new SurfaceTexture(false);
        Surface surface = new Surface(texture);
        CountDownLatch frame = new CountDownLatch(1);
        try {
            texture.setOnFrameAvailableListener(t -> frame.countDown(), new Handler(thread.getLooper()));
            String decoded = decodeVideo(path, surface);
            if (!frame.await(3, TimeUnit.SECONDS)) {
                throw new IllegalStateException(decoded + " but the SurfaceTexture saw no frame in 3 s");
            }
            return decoded + " frameAvailable";
        } finally {
            surface.release();
            texture.release();
            thread.quitSafely();
        }
    }

    /**
     * Decodes the clip's video track into an ImageReader's Surface and reads one image back as
     * YUV_420_888: the path thumbnailers, scanners and frame-processing apps take.
     */
    private static String decodeToImageReader(String path) throws Throwable {
        HandlerThread thread = new HandlerThread("decode-imagereader");
        thread.start();
        ImageReader reader = ImageReader.newInstance(320, 240, ImageFormat.YUV_420_888, 4);
        CountDownLatch available = new CountDownLatch(1);
        try {
            Surface surface = reader.getSurface();
            if (surface == null || !surface.isValid()) throw new IllegalStateException("no valid surface");
            reader.setOnImageAvailableListener(r -> available.countDown(), new Handler(thread.getLooper()));
            String decoded = decodeVideo(path, surface);
            if (!available.await(3, TimeUnit.SECONDS)) {
                throw new IllegalStateException(decoded + " but the reader reported no image in 3 s");
            }
            Image image = reader.acquireLatestImage();
            if (image == null) throw new IllegalStateException(decoded + " but acquireLatestImage gave null");
            try {
                Image.Plane[] planes = image.getPlanes();
                if (planes.length != 3) throw new IllegalStateException(planes.length + " planes");
                ByteBuffer luma = planes[0].getBuffer();
                long sum = 0;
                int count = 0;
                for (int i = 0; i < luma.remaining(); i += 97, count++) sum += luma.get(i) & 0xff;
                long mean = count > 0 ? sum / count : 0;
                if (mean == 0) throw new IllegalStateException("the luma plane is all zero");
                return decoded + " image " + image.getWidth() + "x" + image.getHeight() + " planes=3 yStride="
                        + planes[0].getRowStride() + " uvPixelStride=" + planes[1].getPixelStride()
                        + " meanY=" + mean;
            } finally {
                image.close();
            }
        } finally {
            reader.close();
            thread.quitSafely();
        }
    }

    /**
     * RC-48 ratchet: verifies ImageReader RGBA/PRIVATE + Image.getHardwareBuffer() returns a valid
     * non-null HardwareBuffer matching the buffer geometry (required by Flutter ImageReaderSurfaceProducer).
     */
    private static String imageReaderHardwareBuffer() throws Throwable {
        // Verify ImageFormat.PRIVATE GPU-sampled ImageReader creates a valid Surface without failing.
        ImageReader priv = ImageReader.newInstance(
                64, 64, ImageFormat.PRIVATE, 2,
                android.hardware.HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE);
        try {
            Surface ps = priv.getSurface();
            if (ps == null || !ps.isValid()) {
                throw new IllegalStateException("ImageFormat.PRIVATE ImageReader gave invalid surface");
            }
        } finally {
            priv.close();
        }

        // Render a real RGBA frame via Surface.lockCanvas and verify Image.getHardwareBuffer() non-null.
        HandlerThread thread = new HandlerThread("ir-hwbuf");
        thread.start();
        ImageReader reader = ImageReader.newInstance(
                64, 64, android.graphics.PixelFormat.RGBA_8888, 2,
                android.hardware.HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE
                        | android.hardware.HardwareBuffer.USAGE_CPU_WRITE_OFTEN);
        CountDownLatch available = new CountDownLatch(1);
        try {
            reader.setOnImageAvailableListener(r -> available.countDown(), new Handler(thread.getLooper()));
            Surface s = reader.getSurface();
            if (s == null || !s.isValid()) throw new IllegalStateException("RGBA ImageReader invalid surface");
            android.graphics.Canvas c = s.lockCanvas(null);
            c.drawColor(0xFF336699);
            s.unlockCanvasAndPost(c);
            if (!available.await(3, TimeUnit.SECONDS)) {
                throw new IllegalStateException("ImageReader saw no frame after unlockCanvasAndPost");
            }
            Image img = reader.acquireLatestImage();
            if (img == null) throw new IllegalStateException("acquireLatestImage returned null");
            try {
                android.hardware.HardwareBuffer hb = img.getHardwareBuffer();
                if (hb == null) {
                    throw new IllegalStateException("Image.getHardwareBuffer() returned null (RC-48)");
                }
                try {
                    int w = hb.getWidth();
                    int h = hb.getHeight();
                    if (w <= 0 || h <= 0 || hb.isClosed()) {
                        throw new IllegalStateException("invalid HardwareBuffer " + w + "x" + h + " closed=" + hb.isClosed());
                    }
                    return "PRIVATE_surface=OK RGBA_hwbuf=" + w + "x" + h + " fmt=" + hb.getFormat();
                } finally {
                    hb.close();
                }
            } finally {
                img.close();
            }
        } finally {
            reader.close();
            thread.quitSafely();
        }
    }

    /**
     * RC-58 ratchet: creates a real AOSP BufferQueue Surface (via NDK AImageReader ->
     * ANativeWindow_toSurface, the exact path Chromium WebView video decoding takes) and passes it
     * to MediaCodec.configure(), MediaCodec.setOutputSurface(), and MediaPlayer.setSurface().
     * Before RC-58, liboh_media_bridge.so cast raw Surface.mNativeObject (android::Surface*) to
     * ANativeWindow* without the +16 base-class adjustment from ANativeWindow_fromSurface(),
     * crashing with SIGSEGV addr=0x4 in RefBase::incStrong inside AMediaCodec_configure.
     */
    private static String rc58ConfigureAospSurface() throws Throwable {
        long reader = nativeCreateAospImageReader();
        if (reader == 0) {
            throw new IllegalStateException("AImageReader_new returned null");
        }
        Surface aospSurface = null;
        MediaCodec codec = null;
        MediaPlayer player = null;
        try {
            aospSurface = nativeGetAospSurface(reader);
            if (aospSurface == null || !aospSurface.isValid()) {
                throw new IllegalStateException("ANativeWindow_toSurface returned invalid Surface");
            }
            // 1) MediaCodec.configure with a real AOSP android::Surface (exact WebView crash path).
            codec = MediaCodec.createDecoderByType("video/avc");
            String name = codec.getName();
            MediaFormat fmt = MediaFormat.createVideoFormat("video/avc", 320, 240);
            String configureOutcome;
            try {
                codec.configure(fmt, aospSurface, null, 0);
                configureOutcome = "ok";
                // 2) Exercise MediaCodec.setOutputSurface with the same AOSP Surface (never SIGSEGV).
                try {
                    codec.setOutputSurface(aospSurface);
                } catch (IllegalArgumentException | IllegalStateException ignored) {
                    // Clean Java exception is acceptable when codec has not started; native crash is not.
                }
            } catch (IllegalArgumentException | IllegalStateException e) {
                configureOutcome = "java_exc:" + e.getClass().getSimpleName();
            }
            // 3) Exercise MediaPlayer.setSurface with the same AOSP Surface (never SIGSEGV).
            player = new MediaPlayer();
            player.setSurface(aospSurface);
            player.setSurface(null);
            return "decoder=" + name + " configure=" + configureOutcome + " mpSetSurface=ok";
        } finally {
            if (player != null) {
                try { player.release(); } catch (Throwable ignored) {}
            }
            if (codec != null) {
                try { codec.release(); } catch (Throwable ignored) {}
            }
            if (aospSurface != null) {
                try { aospSurface.release(); } catch (Throwable ignored) {}
            }
            nativeDestroyAospImageReader(reader);
        }
    }

    /**
     * RC-64 ratchet: opens an OGG Vorbis file via MediaPlayer.setDataSource(fd, offset, length)
     * (the exact Cocos2dxMusic / Hill Climb Racing path), prepares, seeks to 0 and 400 ms, and
     * plays cleanly. Before RC-64, Clang -O2 miscompiled FFmpeg's ff_seek_frame_binary() due to
     * av_uninit(pos_min)/av_uninit(pos_max), eliminating the index_entries NULL and index >= 0
     * guards and causing SIGSEGV when av_index_search_timestamp() returned -1 on OGG streams.
     */
    private static String rc64MediaPlayerOggSeek(File oggFile) throws Throwable {
        MediaPlayer mp = new MediaPlayer();
        try (java.io.FileInputStream fis = new java.io.FileInputStream(oggFile)) {
            mp.setDataSource(fis.getFD(), 0, oggFile.length());
            mp.prepare();
            int dur = mp.getDuration();
            mp.seekTo(0);
            mp.seekTo(400);
            mp.seekTo(0);
            mp.start();
            try { Thread.sleep(100); } catch (InterruptedException ignored) {}
            int pos = mp.getCurrentPosition();
            mp.stop();
            return "dur=" + dur + "ms pos=" + pos + "ms seek0_400_0=ok";
        } finally {
            try { mp.release(); } catch (Throwable ignored) {}
        }
    }

    /**
     * RC-67 ratchet: installs an async MediaCodec.Callback on a hardware video decoder and triggers
     * an error via unsupported configuration / invalid operation. Verifies that any async onError()
     * callback receives a non-null MediaCodec.CodecException whose getDiagnosticInfo() does not NPE
     * (fixes Chromium SystemWebView MediaCodecBridge.onError NPE seen in lequipe.fr).
     */
    private static String rc67MediaCodecAsyncErrorNonNull() throws Throwable {
        HandlerThread thread = new HandlerThread("rc67-mc-err");
        thread.start();
        MediaCodec codec = MediaCodec.createDecoderByType("video/avc");
        final CountDownLatch errLatch = new CountDownLatch(1);
        final String[] errInfo = new String[1];
        final Throwable[] cbCrash = new Throwable[1];
        try {
            codec.setCallback(new MediaCodec.Callback() {
                @Override public void onInputBufferAvailable(MediaCodec c, int i) {}
                @Override public void onOutputBufferAvailable(MediaCodec c, int i, MediaCodec.BufferInfo info) {}
                @Override public void onOutputFormatChanged(MediaCodec c, MediaFormat f) {}
                @Override public void onError(MediaCodec c, MediaCodec.CodecException e) {
                    try {
                        if (e == null) {
                            cbCrash[0] = new NullPointerException("onError received null CodecException (RC-67)");
                        } else {
                            String diag = e.getDiagnosticInfo();
                            errInfo[0] = "code=" + e.getErrorCode() + " diag=" + diag;
                        }
                    } catch (Throwable t) {
                        cbCrash[0] = t;
                    } finally {
                        errLatch.countDown();
                    }
                }
            }, new Handler(thread.getLooper()));
            // Trigger OhCodec::onConfigure error via impossible 65536x65536 dimension or encoder flag.
            MediaFormat bad = MediaFormat.createVideoFormat("video/avc", 65536, 65536);
            String syncOutcome = "configured";
            try {
                codec.configure(bad, null, null, 0);
                codec.start();
            } catch (Throwable t) {
                syncOutcome = t.getClass().getSimpleName();
            }
            boolean gotAsync = errLatch.await(1500, TimeUnit.MILLISECONDS);
            if (cbCrash[0] != null) throw cbCrash[0];
            if (gotAsync) {
                return "async_onError_nonnull(" + errInfo[0] + ") sync=" + syncOutcome;
            }
            return "sync_rejected(" + syncOutcome + ") async_npe=0";
        } finally {
            try { codec.release(); } catch (Throwable ignored) {}
            thread.quitSafely();
        }
    }

    /**
     * Decodes the clip's video track with MediaCodec, into ByteBuffers as players without a surface do,
     * or rendered into surface when one is given.
     */
    private static String decodeVideo(String path, Surface surface) throws Throwable {
        MediaExtractor extractor = new MediaExtractor();
        MediaCodec codec = null;
        try {
            extractor.setDataSource(path);
            MediaFormat format = null;
            for (int i = 0; i < extractor.getTrackCount(); i++) {
                MediaFormat f = extractor.getTrackFormat(i);
                if (f.getString(MediaFormat.KEY_MIME).startsWith("video/")) {
                    extractor.selectTrack(i);
                    format = f;
                    break;
                }
            }
            if (format == null) throw new IllegalStateException("no video track");
            codec = MediaCodec.createDecoderByType(format.getString(MediaFormat.KEY_MIME));
            String name = codec.getName();
            codec.configure(format, surface, null, 0);
            codec.start();
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            int frames = 0;
            boolean inputDone = false;
            long deadline = System.currentTimeMillis() + 8000;
            while (frames < 3 && System.currentTimeMillis() < deadline) {
                if (!inputDone) {
                    int in = codec.dequeueInputBuffer(10000);
                    if (in >= 0) {
                        int size = extractor.readSampleData(codec.getInputBuffer(in), 0);
                        if (size < 0) {
                            codec.queueInputBuffer(in, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            codec.queueInputBuffer(in, 0, size, extractor.getSampleTime(), 0);
                            extractor.advance();
                        }
                    }
                }
                int out = codec.dequeueOutputBuffer(info, 10000);
                if (out >= 0) {
                    if (info.size > 0) frames++;
                    codec.releaseOutputBuffer(out, surface != null);
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                }
            }
            codec.stop();
            if (frames == 0) throw new IllegalStateException("decoder " + name + " produced no frames in 8 s");
            return "decoder=" + name + " frames=" + frames;
        } finally {
            if (codec != null) codec.release();
            extractor.release();
        }
    }

    private File copyAsset(String name) throws Exception {
        File out = new File(getFilesDir(), name);
        try (InputStream in = getAssets().open(name); OutputStream os = new FileOutputStream(out)) {
            byte[] buffer = new byte[16384];
            for (int n; (n = in.read(buffer)) > 0; ) os.write(buffer, 0, n);
        }
        return out;
    }
}
