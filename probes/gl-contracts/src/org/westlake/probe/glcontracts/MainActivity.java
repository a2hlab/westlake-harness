package org.westlake.probe.glcontracts;

import android.app.Activity;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.SurfaceTexture;
import android.opengl.EGL14;
import android.opengl.EGLConfig;
import android.opengl.EGLContext;
import android.opengl.EGLDisplay;
import android.opengl.EGLSurface;
import android.opengl.GLES20;
import android.opengl.GLES30;
import android.opengl.GLES32;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.TextureView;
import android.view.View;
import android.widget.LinearLayout;
import java.lang.reflect.Method;

/**
 * The graphics contracts Telegram, X, a video camera app and three games depended on, checked in one
 * launch: an app's own GL thread initializes EGL; frames it renders into a TextureView are consumed
 * by the UI (hwui imports the buffer and hands it back with a release fence); the producer survives
 * the UI thread stalling longer than a buffer request's timeout; and an app's eglTerminate leaves the
 * display hwui draws with alone. Each check logs "[WL-GL-PROBE] check=<name> verdict=PASS|FAIL"; a
 * crash ends the probe, so a missing PASS is a failure too. Android passes every check.
 */
public class MainActivity extends Activity implements TextureView.SurfaceTextureListener {
    private static final String TAG = "[WL-GL-PROBE] ";
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile int consumed;
    private volatile int produced;
    private volatile int drawn;
    private volatile boolean producing = true;
    private volatile String producerError;
    private boolean allPass = true;

    private void verdict(String check, boolean pass, String detail) {
        allPass &= pass;
        System.err.println(TAG + "check=" + check + " verdict=" + (pass ? "PASS" : "FAIL") + " " + detail);
    }

    /** Redraws every frame and counts the frames hwui draws for the window. Static: javac 21 records a
     *  nameless outer-instance parameter for an inner class's constructor, which d8 rejects. */
    private static class Counter extends View {
        private final MainActivity owner;
        Counter(MainActivity owner) { super(owner); this.owner = owner; }
        @Override protected void onDraw(Canvas canvas) {
            owner.drawn++;
            canvas.drawColor(owner.drawn % 2 == 0 ? Color.LTGRAY : Color.GRAY);
            invalidate();
        }
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        TextureView texture = new TextureView(this);
        texture.setSurfaceTextureListener(this);
        layout.addView(texture, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));
        layout.addView(new Counter(this), new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(layout);
        System.err.println(TAG + "started");
    }

    @Override
    public void onSurfaceTextureAvailable(SurfaceTexture surface, int width, int height) {
        new Thread(() -> produce(surface), "GlContractsProducer").start();
        main.postDelayed(this::checkFrames, 3000);
    }

    @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture surface) { return true; }
    @Override public void onSurfaceTextureSizeChanged(SurfaceTexture surface, int width, int height) { }
    @Override public void onSurfaceTextureUpdated(SurfaceTexture surface) { consumed++; }

    /** An app's own GL thread rendering into the TextureView, as Telegram's intro does. */
    private void produce(SurfaceTexture surface) {
        EGLDisplay display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
        int[] version = new int[2];
        boolean initialized = EGL14.eglInitialize(display, version, 0, version, 1);
        int[] attributes = {EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT, EGL14.EGL_SURFACE_TYPE,
                EGL14.EGL_WINDOW_BIT, EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8,
                EGL14.EGL_NONE};
        EGLConfig[] configs = new EGLConfig[1];
        int[] count = new int[1];
        boolean chosen = initialized && EGL14.eglChooseConfig(display, attributes, 0, configs, 0, 1, count, 0)
                && count[0] > 0;
        verdict("egl-init", chosen, "initialize=" + initialized + " configs=" + count[0]
                + " error=0x" + Integer.toHexString(EGL14.eglGetError()));
        if (!chosen) return;
        // RC-53 ratchet: requesting an RGB_565 window config must promote to a compositable
        // 8-8-8 visual (OH display_buffer_vendor rejects RGB_565=3 and RS Mesa EGL rejects
        // fallback BGR_565=0xe -> permanently black or blurred SurfaceView frames).
        int[] attr565 = {EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                EGL14.EGL_SURFACE_TYPE, EGL14.EGL_WINDOW_BIT,
                EGL14.EGL_RED_SIZE, 5, EGL14.EGL_GREEN_SIZE, 6, EGL14.EGL_BLUE_SIZE, 5,
                EGL14.EGL_NONE};
        EGLConfig[] cfg565 = new EGLConfig[1];
        int[] cnt565 = new int[1];
        boolean ok565 = EGL14.eglChooseConfig(display, attr565, 0, cfg565, 0, 1, cnt565, 0)
                && cnt565[0] > 0;
        int[] r565 = new int[1], g565 = new int[1], b565 = new int[1];
        if (ok565) {
            EGL14.eglGetConfigAttrib(display, cfg565[0], EGL14.EGL_RED_SIZE, r565, 0);
            EGL14.eglGetConfigAttrib(display, cfg565[0], EGL14.EGL_GREEN_SIZE, g565, 0);
            EGL14.eglGetConfigAttrib(display, cfg565[0], EGL14.EGL_BLUE_SIZE, b565, 0);
        }
        boolean promoted565 = ok565 && r565[0] >= 8 && g565[0] >= 8 && b565[0] >= 8;
        verdict("rgb565-promotes-compositable", promoted565,
                "ok=" + ok565 + " rgb=" + r565[0] + "-" + g565[0] + "-" + b565[0]);
        // Also verify GLSurfaceView$ComponentSizeChooser(5,6,5,0) compatibility:
        // scanning all matching configs still finds an exact 5-6-5 config (never throws
        // "No config chosen"), and creating a context + pbuffer surface with it succeeds
        // cleanly via transparent promotion to a matching 8-8-8 config.
        EGLConfig[] all565 = new EGLConfig[64];
        int[] allCnt = new int[1];
        EGLConfig exact565 = null;
        if (EGL14.eglChooseConfig(display, attr565, 0, all565, 0, all565.length, allCnt, 0)) {
            int[] cr = new int[1], cg = new int[1], cb = new int[1];
            for (int i = 0; i < Math.min(allCnt[0], all565.length); i++) {
                EGL14.eglGetConfigAttrib(display, all565[i], EGL14.EGL_RED_SIZE, cr, 0);
                EGL14.eglGetConfigAttrib(display, all565[i], EGL14.EGL_GREEN_SIZE, cg, 0);
                EGL14.eglGetConfigAttrib(display, all565[i], EGL14.EGL_BLUE_SIZE, cb, 0);
                if (cr[0] == 5 && cg[0] == 6 && cb[0] == 5) {
                    exact565 = all565[i];
                    break;
                }
            }
        }
        boolean exactOk = false;
        if (exact565 != null) {
            EGLContext c565 = EGL14.eglCreateContext(display, exact565, EGL14.EGL_NO_CONTEXT,
                    new int[] {EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE}, 0);
            EGLSurface p565 = EGL14.eglCreatePbufferSurface(display, exact565,
                    new int[] {EGL14.EGL_WIDTH, 16, EGL14.EGL_HEIGHT, 16, EGL14.EGL_NONE}, 0);
            if (c565 != EGL14.EGL_NO_CONTEXT && p565 != EGL14.EGL_NO_SURFACE) {
                exactOk = EGL14.eglMakeCurrent(display, p565, p565, c565);
                EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT);
            }
            if (p565 != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, p565);
            if (c565 != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(display, c565);
        }
        verdict("rgb565-exact-chooser-promotes", exactOk,
                "foundExact565=" + (exact565 != null) + " total=" + allCnt[0]);
        EGLContext context = EGL14.eglCreateContext(display, configs[0], EGL14.EGL_NO_CONTEXT,
                new int[] {EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE}, 0);
        EGLSurface window = EGL14.eglCreateWindowSurface(display, configs[0], surface,
                new int[] {EGL14.EGL_NONE}, 0);
        if (!EGL14.eglMakeCurrent(display, window, window, context)) {
            producerError = "eglMakeCurrent 0x" + Integer.toHexString(EGL14.eglGetError());
            return;
        }
        while (producing) {
            float shade = (produced % 60) / 60f;
            GLES20.glClearColor(shade, 0.3f, 1f - shade, 1f);
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT);
            if (!EGL14.eglSwapBuffers(display, window)) {
                producerError = "eglSwapBuffers 0x" + Integer.toHexString(EGL14.eglGetError());
                return;
            }
            produced++;
        }
    }

    private void checkFrames() {
        verdict("textureview-frames", consumed >= 30, "consumed=" + consumed + " produced=" + produced
                + (producerError != null ? " producer=" + producerError : ""));
        // Hold the UI thread past OH's 3000 ms buffer-request timeout: the producer must wait for a
        // buffer, as Android's dequeue does, and resume when the UI does.
        int before = consumed;
        try { Thread.sleep(4000); } catch (InterruptedException ignored) { }
        main.postDelayed(() -> {
            verdict("consumer-stall", producerError == null && consumed >= before + 10,
                    "consumed " + before + "->" + consumed
                    + (producerError != null ? " producer=" + producerError : ""));
            checkTerminate();
        }, 2000);
    }

    /** An app initializing and terminating the default display, as a GL check or an EGL14 helper does. */
    private void checkTerminate() {
        Thread terminator = new Thread(() -> {
            EGLDisplay display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
            int[] version = new int[2];
            EGL14.eglInitialize(display, version, 0, version, 1);
            EGL14.eglTerminate(display);
        }, "GlContractsTerminate");
        terminator.start();
        try { terminator.join(2000); } catch (InterruptedException ignored) { }
        int drawnBefore = drawn;
        int consumedBefore = consumed;
        main.postDelayed(() -> {
            verdict("terminate-keeps-display", drawn >= drawnBefore + 30 && consumed >= consumedBefore + 10,
                    "drawn " + drawnBefore + "->" + drawn + " consumed " + consumedBefore + "->" + consumed);
            runGles3FboStressPass();
            answerCompiledCode();
            System.err.println(TAG + "verdict=" + (allPass ? "ALL_PASS" : "SOME_FAIL"));
            producing = false;
        }, 2000);
    }


    /**
     * Permanent L2 GPU fault sentinel companion (gl:dmesg-gpu-fault-sentinel):
     * Runs a 120-frame GLES3 offscreen shader + glTexSubImage2D texture upload + FBO render
     * + glBlitFramebuffer + eglSwapBuffers stress pass and verifies:
     *   - zero EGL_BAD_SURFACE (0x300D) / EGL_CONTEXT_LOST (0x300E),
     *   - zero GL_GUILTY/INNOCENT/UNKNOWN_CONTEXT_RESET_KHR (glGetGraphicsResetStatus == 0),
     *   - zero GL errors and non-zero glReadPixels command-stream retirement.
     * Paired with host dmesg before/after diff in oh_wire_contract.py.
     */
    private void runGles3FboStressPass() {
        final String[] detailHolder = new String[1];
        final boolean[] passHolder = new boolean[1];
        Thread stressThread = new Thread(() -> {
            final int W = 256, H = 256, FRAMES = 120;
            EGLDisplay dpy = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
            int[] ver = new int[2];
            if (!EGL14.eglInitialize(dpy, ver, 0, ver, 1)) {
                detailHolder[0] = "eglInitialize_failed=0x" + Integer.toHexString(EGL14.eglGetError());
                return;
            }
            int[] cfgAttr = {
                    EGL14.EGL_RENDERABLE_TYPE, 0x0040 /* EGL_OPENGL_ES3_BIT_KHR */,
                    EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                    EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8,
                    EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
                    EGL14.EGL_NONE
            };
            EGLConfig[] cfgs = new EGLConfig[1];
            int[] num = new int[1];
            if (!EGL14.eglChooseConfig(dpy, cfgAttr, 0, cfgs, 0, 1, num, 0) || num[0] <= 0) {
                detailHolder[0] = "eglChooseConfig_es3_failed=0x" + Integer.toHexString(EGL14.eglGetError());
                return;
            }
            EGLContext ctx = EGL14.eglCreateContext(dpy, cfgs[0], EGL14.EGL_NO_CONTEXT,
                    new int[]{EGL14.EGL_CONTEXT_CLIENT_VERSION, 3, EGL14.EGL_NONE}, 0);
            EGLSurface pbuf = EGL14.eglCreatePbufferSurface(dpy, cfgs[0],
                    new int[]{EGL14.EGL_WIDTH, W, EGL14.EGL_HEIGHT, H, EGL14.EGL_NONE}, 0);
            if (ctx == EGL14.EGL_NO_CONTEXT || pbuf == EGL14.EGL_NO_SURFACE) {
                detailHolder[0] = "create_es3_ctx_or_pbuf_failed=0x" + Integer.toHexString(EGL14.eglGetError());
                if (pbuf != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(dpy, pbuf);
                if (ctx != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(dpy, ctx);
                return;
            }
            if (!EGL14.eglMakeCurrent(dpy, pbuf, pbuf, ctx)) {
                detailHolder[0] = "eglMakeCurrent_failed=0x" + Integer.toHexString(EGL14.eglGetError());
                EGL14.eglDestroySurface(dpy, pbuf);
                EGL14.eglDestroyContext(dpy, ctx);
                return;
            }

            int prog = 0;
            int[] tex = new int[2];
            int[] fbo = new int[1];
            try {
                final String vsSrc =
                        "#version 300 es\n"
                        + "layout(location=0) in vec2 aPos;\n"
                        + "out vec2 vUv;\n"
                        + "void main() { vUv = aPos * 0.5 + 0.5; gl_Position = vec4(aPos, 0.0, 1.0); }\n";
                final String fsSrc =
                        "#version 300 es\n"
                        + "precision mediump float;\n"
                        + "uniform sampler2D uTex;\n"
                        + "uniform float uPhase;\n"
                        + "in vec2 vUv;\n"
                        + "out vec4 oColor;\n"
                        + "void main() {\n"
                        + "  vec2 d = vec2(1.0 / 256.0, 1.0 / 256.0);\n"
                        + "  vec4 c = (texture(uTex, vUv) + texture(uTex, vUv + d) + texture(uTex, vUv - d)) / 3.0;\n"
                        + "  float w = 0.25 + 0.25 * sin(uPhase + vUv.x * 6.2831);\n"
                        + "  oColor = vec4(clamp(c.r + w, 0.05, 1.0), clamp(c.g + 0.2, 0.05, 1.0), clamp(c.b + 0.1, 0.05, 1.0), 1.0);\n"
                        + "}\n";

                int vs = compileEs3Shader(GLES30.GL_VERTEX_SHADER, vsSrc);
                int fs = compileEs3Shader(GLES30.GL_FRAGMENT_SHADER, fsSrc);
                prog = GLES30.glCreateProgram();
                GLES30.glAttachShader(prog, vs);
                GLES30.glAttachShader(prog, fs);
                GLES30.glLinkProgram(prog);
                GLES30.glDeleteShader(vs);
                GLES30.glDeleteShader(fs);
                int[] linked = new int[1];
                GLES30.glGetProgramiv(prog, GLES30.GL_LINK_STATUS, linked, 0);
                if (linked[0] == 0) {
                    detailHolder[0] = "glLinkProgram_failed:" + GLES30.glGetProgramInfoLog(prog);
                    return;
                }

                GLES30.glGenTextures(2, tex, 0);
                // Source upload texture
                ByteBuffer initPx = ByteBuffer.allocateDirect(W * H * 4);
                for (int i = 0; i < W * H; i++) {
                    initPx.put((byte) (i & 0xFF));
                    initPx.put((byte) ((i >> 3) & 0xFF));
                    initPx.put((byte) 0x60);
                    initPx.put((byte) 0xFF);
                }
                initPx.flip();
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, tex[0]);
                GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR);
                GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR);
                GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, W, H, 0,
                        GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, initPx);

                // FBO target texture
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, tex[1]);
                GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_NEAREST);
                GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_NEAREST);
                GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, W, H, 0,
                        GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, null);

                GLES30.glGenFramebuffers(1, fbo, 0);
                GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo[0]);
                GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0,
                        GLES30.GL_TEXTURE_2D, tex[1], 0);
                int fboStatus = GLES30.glCheckFramebufferStatus(GLES30.GL_FRAMEBUFFER);
                if (fboStatus != GLES30.GL_FRAMEBUFFER_COMPLETE) {
                    detailHolder[0] = "fbo_incomplete=0x" + Integer.toHexString(fboStatus);
                    return;
                }

                float[] quad = {-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f};
                FloatBuffer quadBuf = ByteBuffer.allocateDirect(quad.length * 4)
                        .order(ByteOrder.nativeOrder()).asFloatBuffer();
                quadBuf.put(quad).position(0);

                final int stripH = 32;
                ByteBuffer stripPx = ByteBuffer.allocateDirect(W * stripH * 4);
                ByteBuffer readPx = ByteBuffer.allocateDirect(4);
                int uPhaseLoc = GLES30.glGetUniformLocation(prog, "uPhase");
                int uTexLoc = GLES30.glGetUniformLocation(prog, "uTex");
                String renderer = GLES30.glGetString(GLES30.GL_RENDERER);
                String glVer = GLES30.glGetString(GLES30.GL_VERSION);

                int completed = 0;
                int lastPixel = 0;
                int lastEglErr = EGL14.EGL_SUCCESS;
                int lastGlErr = GLES30.GL_NO_ERROR;
                int resetStatus = GLES30.GL_NO_ERROR;

                for (int f = 0; f < FRAMES; f++) {
                    stripPx.clear();
                    byte rByte = (byte) ((f * 7 + 40) & 0xFF);
                    byte gByte = (byte) ((f * 11 + 80) & 0xFF);
                    for (int i = 0; i < W * stripH; i++) {
                        stripPx.put(rByte);
                        stripPx.put(gByte);
                        stripPx.put((byte) 0x90);
                        stripPx.put((byte) 0xFF);
                    }
                    stripPx.flip();

                    GLES30.glActiveTexture(GLES30.GL_TEXTURE0);
                    GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, tex[0]);
                    int yOff = (f * stripH) % H;
                    GLES30.glTexSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, yOff, W, stripH,
                            GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, stripPx);

                    GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo[0]);
                    GLES30.glViewport(0, 0, W, H);
                    GLES30.glUseProgram(prog);
                    GLES30.glUniform1i(uTexLoc, 0);
                    GLES30.glUniform1f(uPhaseLoc, f * 0.1f);
                    GLES30.glEnableVertexAttribArray(0);
                    GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, quadBuf);
                    GLES30.glDrawArrays(GLES30.GL_TRIANGLE_STRIP, 0, 4);

                    // Blit offscreen FBO -> Pbuffer default framebuffer & swap
                    GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, fbo[0]);
                    GLES30.glBindFramebuffer(GLES30.GL_DRAW_FRAMEBUFFER, 0);
                    GLES30.glBlitFramebuffer(0, 0, W, H, 0, 0, W, H,
                            GLES30.GL_COLOR_BUFFER_BIT, GLES30.GL_NEAREST);

                    if ((f % 30) == 29) {
                        GLES30.glBindFramebuffer(GLES30.GL_READ_FRAMEBUFFER, 0);
                        readPx.clear();
                        GLES30.glReadPixels(W / 2, H / 2, 1, 1, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, readPx);
                        lastPixel = ((readPx.get(0) & 0xFF) << 24)
                                | ((readPx.get(1) & 0xFF) << 16)
                                | ((readPx.get(2) & 0xFF) << 8)
                                | (readPx.get(3) & 0xFF);
                    }

                    if (!EGL14.eglSwapBuffers(dpy, pbuf)) {
                        lastEglErr = EGL14.eglGetError();
                        detailHolder[0] = "eglSwapBuffers_fail_frame=" + f + " eglErr=0x" + Integer.toHexString(lastEglErr);
                        return;
                    }
                    lastGlErr = GLES30.glGetError();
                    if (lastGlErr != GLES30.GL_NO_ERROR) {
                        detailHolder[0] = "glGetError_frame=" + f + " glErr=0x" + Integer.toHexString(lastGlErr);
                        return;
                    }
                    try {
                        resetStatus = GLES32.glGetGraphicsResetStatus();
                    } catch (Throwable ignored) {
                        resetStatus = GLES30.GL_NO_ERROR;
                    }
                    if (resetStatus != GLES30.GL_NO_ERROR) {
                        detailHolder[0] = "context_reset_frame=" + f + " resetStatus=0x" + Integer.toHexString(resetStatus);
                        return;
                    }
                    completed++;
                }

                boolean nonZeroPixel = (lastPixel & 0xFFFFFF00) != 0;
                passHolder[0] = (completed == FRAMES) && nonZeroPixel
                        && (lastEglErr == EGL14.EGL_SUCCESS) && (lastGlErr == GLES30.GL_NO_ERROR)
                        && (resetStatus == GLES30.GL_NO_ERROR);
                detailHolder[0] = "frames=" + completed + "/" + FRAMES
                        + " texUploads=" + completed + " fboBlits=" + completed
                        + " resetStatus=0x" + Integer.toHexString(resetStatus)
                        + " eglErr=0x" + Integer.toHexString(lastEglErr)
                        + " glErr=0x" + Integer.toHexString(lastGlErr)
                        + " pixel=0x" + Integer.toHexString(lastPixel)
                        + " renderer=" + (renderer != null ? renderer.replace(' ', '_') : "?")
                        + " gl=" + (glVer != null ? glVer.replace(' ', '_') : "?");
            } catch (Throwable t) {
                detailHolder[0] = "exc=" + t.getClass().getSimpleName() + ":" + t.getMessage();
            } finally {
                if (fbo[0] != 0) GLES30.glDeleteFramebuffers(1, fbo, 0);
                if (tex[0] != 0 || tex[1] != 0) GLES30.glDeleteTextures(2, tex, 0);
                if (prog != 0) GLES30.glDeleteProgram(prog);
                EGL14.eglMakeCurrent(dpy, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT);
                EGL14.eglDestroySurface(dpy, pbuf);
                EGL14.eglDestroyContext(dpy, ctx);
            }
        }, "GlGles3Stress");
        stressThread.start();
        try {
            stressThread.join(15000);
        } catch (InterruptedException ignored) {}
        verdict("gles3-fbo-stress", passHolder[0],
                detailHolder[0] != null ? detailHolder[0] : "timeout_or_no_detail");
    }

    private static int compileEs3Shader(int type, String src) {
        int s = GLES30.glCreateShader(type);
        GLES30.glShaderSource(s, src);
        GLES30.glCompileShader(s);
        int[] ok = new int[1];
        GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0);
        if (ok[0] == 0) {
            String log = GLES30.glGetShaderInfoLog(s);
            GLES30.glDeleteShader(s);
            throw new IllegalStateException("shader compile failed (" + type + "): " + log);
        }
        return s;
    }

    /** Whether this app's own code runs compiled: ART's view of the APK's compiled state. */
    private void answerCompiledCode() {
        String status;
        try {
            Method method = Class.forName("dalvik.system.DexFile")
                    .getMethod("getDexFileStatus", String.class, String.class);
            status = String.valueOf(method.invoke(null, getApplicationInfo().sourceDir, "arm64"));
        } catch (Throwable t) {
            status = "THROWS " + t;
        }
        System.err.println(TAG + "answer compiled-code = " + status);
    }
}
