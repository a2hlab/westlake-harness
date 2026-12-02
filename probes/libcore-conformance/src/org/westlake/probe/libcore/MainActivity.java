package org.westlake.probe.libcore;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.text.Collator;
import java.text.Normalizer;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.TimeZone;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import java.util.zip.CRC32;
import java.util.zip.GZIPInputStream;
import java.util.zip.GZIPOutputStream;

import javax.crypto.AEADBadTagException;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLEngine;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

/**
 * Layer 2 libcore & Conscrypt conformance probe (ADR-0010 L2.1).
 * Note: keep named helper classes instead of anonymous classes inside lambdas for d8 8.2 compatibility.
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";

    private interface Check {
        String run() throws Throwable;
    }

    private static final class Outcome extends Exception {
        final String kind;

        Outcome(String kind, String detail) {
            super(detail);
            this.kind = kind;
        }
    }

    private static final class SyncCounter {
        int value = 0;

        synchronized void increment() {
            int next = value + 1;
            if ((next & 63) == 0) {
                Thread.yield();
            }
            value = next;
        }
    }

    private static final class MutexWorker implements Runnable {
        private final SyncCounter counter;
        private final int iters;
        private final CountDownLatch done;

        MutexWorker(SyncCounter counter, int iters, CountDownLatch done) {
            this.counter = counter;
            this.iters = iters;
            this.done = done;
        }

        @Override
        public void run() {
            try {
                for (int i = 0; i < iters; i++) {
                    counter.increment();
                }
            } finally {
                done.countDown();
            }
        }
    }

    private static Outcome fail(String detail) {
        return new Outcome("FAIL", detail);
    }

    private static void line(String row, String outcome, String detail) {
        String text = "[" + TAG + "] " + row + (outcome.isEmpty() ? "" : " " + outcome)
                + (detail.isEmpty() ? "" : " " + detail);
        System.err.println(text);
        Log.i(TAG, text);
    }

    private static void check(String row, Check fn) {
        try {
            line(row, "PASS", fn.run());
        } catch (Outcome o) {
            line(row, o.kind, o.getMessage());
        } catch (Throwable t) {
            StackTraceElement[] at = t.getStackTrace();
            line(row, "FAIL", t.getClass().getName() + ": " + t.getMessage()
                    + (at.length > 0 ? " at " + at[0] : ""));
        }
    }

    private static String toHex(byte[] bytes) {
        char[] hex = "0123456789abcdef".toCharArray();
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++) {
            int v = bytes[i] & 0xFF;
            out[i * 2] = hex[v >>> 4];
            out[i * 2 + 1] = hex[v & 0x0F];
        }
        return new String(out);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setText("Westlake Libcore & Conscrypt Conformance Probe");
        setContentView(tv);
        new Thread(this::runAll, "libcore-conformance").start();
    }

    private void runAll() {
        // 1. SHA-1, SHA-256, HMAC-SHA256, AES-256-GCM + tamper tag rejection
        check("crypto:sha1-sha256-aes-gcm", () -> {
            byte[] abc = "abc".getBytes(StandardCharsets.US_ASCII);
            String sha1 = toHex(MessageDigest.getInstance("SHA-1").digest(abc));
            if (!"a9993e364706816aba3e25717850c26c9cd0d89d".equals(sha1)) {
                throw fail("SHA-1('abc') wrong: " + sha1);
            }
            String sha256 = toHex(MessageDigest.getInstance("SHA-256").digest(abc));
            if (!"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad".equals(sha256)) {
                throw fail("SHA-256('abc') wrong: " + sha256);
            }
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec("key".getBytes(StandardCharsets.US_ASCII), "HmacSHA256"));
            String hmac = toHex(mac.doFinal("The quick brown fox jumps over the lazy dog".getBytes(StandardCharsets.US_ASCII)));
            if (!"f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8".equals(hmac)) {
                throw fail("HMAC-SHA256 vector mismatch: " + hmac);
            }
            byte[] key = new byte[32];
            byte[] iv = new byte[12];
            for (int i = 0; i < key.length; i++) key[i] = (byte) (i + 1);
            for (int i = 0; i < iv.length; i++) iv[i] = (byte) (i + 10);
            byte[] plain = "westlake-conscrypt-gcm-test-payload".getBytes(StandardCharsets.UTF_8);
            Cipher enc = Cipher.getInstance("AES/GCM/NoPadding");
            enc.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
            byte[] ct = enc.doFinal(plain);
            Cipher dec = Cipher.getInstance("AES/GCM/NoPadding");
            dec.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
            byte[] back = dec.doFinal(ct);
            if (!Arrays.equals(plain, back)) {
                throw fail("AES-256-GCM decrypt mismatch");
            }
            ct[ct.length - 1] ^= 0x01;
            boolean rejected = false;
            try {
                Cipher decBad = Cipher.getInstance("AES/GCM/NoPadding");
                decBad.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
                decBad.doFinal(ct);
            } catch (AEADBadTagException expected) {
                rejected = true;
            }
            if (!rejected) {
                throw fail("AES-256-GCM accepted tampered ciphertext");
            }
            return "SHA-1/SHA-256/HMAC-SHA256 vectors + AES-256-GCM tamper rejection OK";
        });

        // 2. SSLContext default protocols, cipher suites & TrustManager CA store
        check("libcore:ssl-protocols-ciphers", () -> {
            SSLContext ctx = SSLContext.getDefault();
            SSLEngine engine = ctx.createSSLEngine();
            Set<String> protos = new HashSet<>(Arrays.asList(engine.getSupportedProtocols()));
            if (!protos.contains("TLSv1.2")) {
                throw fail("TLSv1.2 missing from supported protocols: " + protos);
            }
            String[] ciphers = engine.getEnabledCipherSuites();
            if (ciphers == null || ciphers.length < 5) {
                throw fail("too few enabled cipher suites: " + (ciphers == null ? 0 : ciphers.length));
            }
            TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            tmf.init((KeyStore) null);
            int caCount = 0;
            for (TrustManager tm : tmf.getTrustManagers()) {
                if (tm instanceof X509TrustManager) {
                    caCount += ((X509TrustManager) tm).getAcceptedIssuers().length;
                }
            }
            if (caCount < 20) {
                throw fail("system X509TrustManager has too few root CAs: " + caCount);
            }
            return "TLSv1.2=" + protos.contains("TLSv1.2") + " TLSv1.3=" + protos.contains("TLSv1.3")
                    + " ciphers=" + ciphers.length + " systemCAs=" + caCount;
        });

        // 3. TLS hostname verification (valid match accepted, mismatched hostname rejected)
        check("crypto:tls-hostname-verification", () -> {
            HostnameVerifier verifier = HttpsURLConnection.getDefaultHostnameVerifier();
            if (verifier == null) {
                throw fail("default HostnameVerifier is null");
            }
            SSLContext ctx = SSLContext.getDefault();
            try (SSLSocket sock = (SSLSocket) ctx.getSocketFactory().createSocket()) {
                sock.connect(new InetSocketAddress("www.google.com", 443), 6000);
                sock.setSoTimeout(6000);
                sock.startHandshake();
                SSLSession session = sock.getSession();
                if (!session.isValid()) {
                    throw fail("TLS session to www.google.com invalid");
                }
                boolean goodOk = verifier.verify("www.google.com", session);
                boolean badOk = verifier.verify("wrong-host.invalid.example", session);
                if (!goodOk) {
                    throw fail("default HostnameVerifier rejected valid host www.google.com");
                }
                if (badOk) {
                    throw fail("SECURITY BUG: default HostnameVerifier accepted wrong-host.invalid.example");
                }
                return "protocol=" + session.getProtocol() + " valid=accepted mismatch=rejected";
            }
        });

        // 4. Zlib / GZIP / CRC32 multi-block round-trip
        check("libcore:zlib-gzip-crc32", () -> {
            CRC32 crc = new CRC32();
            crc.update("123456789".getBytes(StandardCharsets.US_ASCII));
            if (crc.getValue() != 0xcbf43926L) {
                throw fail("CRC32('123456789') wrong: 0x" + Long.toHexString(crc.getValue()));
            }
            byte[] src = new byte[128 * 1024];
            for (int i = 0; i < src.length; i++) {
                src[i] = (byte) ((i * 31 + (i >>> 7)) & 0xFF);
            }
            ByteArrayOutputStream compressed = new ByteArrayOutputStream();
            try (GZIPOutputStream gz = new GZIPOutputStream(compressed)) {
                gz.write(src);
            }
            byte[] gzBytes = compressed.toByteArray();
            ByteArrayOutputStream restored = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            try (GZIPInputStream in = new GZIPInputStream(new ByteArrayInputStream(gzBytes))) {
                int n;
                while ((n = in.read(buf)) >= 0) {
                    restored.write(buf, 0, n);
                }
            }
            if (!Arrays.equals(src, restored.toByteArray())) {
                throw fail("128KB GZIP round-trip corrupted payload");
            }
            return "crc32=0xcbf43926 raw=" + src.length + " gz=" + gzBytes.length + " roundtrip=OK";
        });

        // 5. Synchronized monitor mutual-exclusion stress (8 threads x 5000 = 40000)
        check("libcore:jni-synchronized-mutex", () -> {
            final int threads = 8;
            final int iters = 5000;
            SyncCounter counter = new SyncCounter();
            CountDownLatch done = new CountDownLatch(threads);
            for (int i = 0; i < threads; i++) {
                new Thread(new MutexWorker(counter, iters, done), "mutex-" + i).start();
            }
            if (!done.await(15, TimeUnit.SECONDS)) {
                throw fail("mutex workers timed out");
            }
            int expected = threads * iters;
            if (counter.value != expected) {
                throw fail("race condition: got " + counter.value + " expected " + expected);
            }
            return "threads=" + threads + " total=" + counter.value + " lost=0";
        });

        // 6. ICU TimeZone, Unicode Normalizer, Collator, CJK Regex
        check("libcore:icu-collation-tz-regex", () -> {
            TimeZone hk = TimeZone.getTimeZone("Asia/Hong_Kong");
            if (hk.getRawOffset() != 8 * 3600 * 1000) {
                throw fail("Asia/Hong_Kong rawOffset wrong: " + hk.getRawOffset());
            }
            SimpleDateFormat fmt = new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US);
            fmt.setTimeZone(hk);
            String formatted = fmt.format(new Date(0L));
            if (!"1970-01-01 08:00".equals(formatted)) {
                throw fail("SimpleDateFormat(Asia/Hong_Kong, 0) wrong: " + formatted);
            }
            String nfd = Normalizer.normalize("\u00e9", Normalizer.Form.NFD);
            String nfc = Normalizer.normalize(nfd, Normalizer.Form.NFC);
            if (!"\u00e9".equals(nfc) || nfd.length() != 2) {
                throw fail("Unicode Normalizer NFD/NFC failed");
            }
            Collator coll = Collator.getInstance(Locale.US);
            if (coll.compare("apple", "banana") >= 0) {
                throw fail("Collator ordering wrong");
            }
            if (!Pattern.compile("\\p{IsHan}+").matcher("香港測試").matches()) {
                throw fail("Unicode Han regex failed");
            }
            return "tz=Asia/Hong_Kong(+08:00) normalizer=OK collator=OK hanRegex=OK";
        });

        line("done", "", "");
    }
}
