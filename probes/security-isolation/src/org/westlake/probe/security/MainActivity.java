package org.westlake.probe.security;

import android.app.Activity;
import android.os.Bundle;
import android.os.Process;
import android.util.Log;
import android.widget.TextView;

import java.math.BigInteger;
import java.security.Principal;
import java.security.PublicKey;
import java.security.cert.Certificate;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Set;

import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSessionContext;
import javax.security.auth.x500.X500Principal;

/**
 * ADR-0012 Layer 2 negative security & isolation probe.
 */
public class MainActivity extends Activity {
    private static final String TAG = "WL-CONTRACT";

    static {
        System.loadLibrary("securityisolation");
    }

    private static native String runNativeSecurityChecks(String cacheDir);

    private static final class SyntheticSanCert extends X509Certificate {
        private final String dnsSan;
        private final X500Principal principal;

        SyntheticSanCert(String dnsSan) {
            this.dnsSan = dnsSan;
            this.principal = new X500Principal("CN=" + dnsSan);
        }

        @Override
        public Collection<List<?>> getSubjectAlternativeNames() {
            List<Object> entry = new ArrayList<>();
            entry.add(Integer.valueOf(2)); // dNSName
            entry.add(dnsSan);
            List<List<?>> all = new ArrayList<>();
            all.add(entry);
            return all;
        }

        @Override public X500Principal getSubjectX500Principal() { return principal; }
        @Override public Principal getSubjectDN() { return principal; }
        @Override public X500Principal getIssuerX500Principal() { return principal; }
        @Override public Principal getIssuerDN() { return principal; }
        @Override public void checkValidity() {}
        @Override public void checkValidity(Date date) {}
        @Override public int getVersion() { return 3; }
        @Override public BigInteger getSerialNumber() { return BigInteger.ONE; }
        @Override public Date getNotBefore() { return new Date(0); }
        @Override public Date getNotAfter() { return new Date(Long.MAX_VALUE); }
        @Override public byte[] getTBSCertificate() { return new byte[0]; }
        @Override public byte[] getSignature() { return new byte[0]; }
        @Override public String getSigAlgName() { return "SHA256withRSA"; }
        @Override public String getSigAlgOID() { return "1.2.840.113549.1.1.11"; }
        @Override public byte[] getSigAlgParams() { return null; }
        @Override public boolean[] getIssuerUniqueID() { return null; }
        @Override public boolean[] getSubjectUniqueID() { return null; }
        @Override public boolean[] getKeyUsage() { return null; }
        @Override public int getBasicConstraints() { return -1; }
        @Override public byte[] getEncoded() { return new byte[0]; }
        @Override public void verify(PublicKey key) {}
        @Override public void verify(PublicKey key, String sigProvider) {}
        @Override public String toString() { return "SyntheticSanCert(" + dnsSan + ")"; }
        @Override public PublicKey getPublicKey() { return null; }
        @Override public boolean hasUnsupportedCriticalExtension() { return false; }
        @Override public Set<String> getCriticalExtensionOIDs() { return Collections.emptySet(); }
        @Override public Set<String> getNonCriticalExtensionOIDs() { return Collections.emptySet(); }
        @Override public byte[] getExtensionValue(String oid) { return null; }
    }

    private static final class SyntheticSslSession implements SSLSession {
        private final Certificate[] certs;

        SyntheticSslSession(X509Certificate cert) {
            this.certs = new Certificate[] { cert };
        }

        @Override public Certificate[] getPeerCertificates() { return certs; }
        @Override public byte[] getId() { return new byte[0]; }
        @Override public SSLSessionContext getSessionContext() { return null; }
        @Override public long getCreationTime() { return 0; }
        @Override public long getLastAccessedTime() { return 0; }
        @Override public void invalidate() {}
        @Override public boolean isValid() { return true; }
        @Override public void putValue(String name, Object value) {}
        @Override public Object getValue(String name) { return null; }
        @Override public void removeValue(String name) {}
        @Override public String[] getValueNames() { return new String[0]; }
        @Override public Certificate[] getLocalCertificates() { return null; }
        @Override public javax.security.cert.X509Certificate[] getPeerCertificateChain() { return null; }
        @Override public Principal getPeerPrincipal() { return ((X509Certificate) certs[0]).getSubjectX500Principal(); }
        @Override public Principal getLocalPrincipal() { return null; }
        @Override public String getCipherSuite() { return "TLS_AES_128_GCM_SHA256"; }
        @Override public String getProtocol() { return "TLSv1.3"; }
        @Override public String getPeerHost() { return "example.com"; }
        @Override public int getPeerPort() { return 443; }
        @Override public int getPacketBufferSize() { return 16384; }
        @Override public int getApplicationBufferSize() { return 16384; }
    }

    private void emit(String name, String outcome, String detail, StringBuilder summary) {
        String line = "[WL-CONTRACT] " + name + " " + outcome
                + (detail == null || detail.isEmpty() ? "" : " " + detail);
        Log.i(TAG, line);
        System.err.println(line);
        summary.append(line).append('\n');
    }

    private void checkHostnameMismatchFailClosed(StringBuilder summary) {
        try {
            HostnameVerifier verifier = HttpsURLConnection.getDefaultHostnameVerifier();
            if (verifier == null) {
                emit("sec:tls-hostname-mismatch-failclosed", "FAIL", "default HostnameVerifier is null", summary);
                return;
            }
            SSLSession exactSession = new SyntheticSslSession(new SyntheticSanCert("example.com"));
            SSLSession wildSession = new SyntheticSslSession(new SyntheticSanCert("*.example.com"));
            boolean exactOk = verifier.verify("example.com", exactSession);
            boolean mismatchRejected = !verifier.verify("evil.example.net", exactSession);
            boolean suffixSpoofRejected = !verifier.verify("notexample.com", exactSession);
            boolean wildDeepRejected = !verifier.verify("a.b.example.com", wildSession);
            boolean wildDirectOk = verifier.verify("api.example.com", wildSession);

            if (exactOk && mismatchRejected && suffixSpoofRejected && wildDeepRejected && wildDirectOk) {
                emit("sec:tls-hostname-mismatch-failclosed", "PASS",
                        "exact=accept mismatch=reject suffix_spoof=reject deep_wild=reject wild=accept",
                        summary);
            } else {
                emit("sec:tls-hostname-mismatch-failclosed", "FAIL",
                        "exact=" + exactOk + " mismatchRej=" + mismatchRejected
                                + " suffixRej=" + suffixSpoofRejected
                                + " deepWildRej=" + wildDeepRejected
                                + " wildOk=" + wildDirectOk,
                        summary);
            }
        } catch (Throwable t) {
            emit("sec:tls-hostname-mismatch-failclosed", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), summary);
        }
    }

    private void checkJavaUidSanity(StringBuilder summary) {
        int uid = Process.myUid();
        if (uid <= 0) {
            emit("sec:java-process-uid", "FAIL", "Process.myUid()=" + uid, summary);
        } else {
            emit("sec:java-process-uid", "PASS", "Process.myUid()=" + uid, summary);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setPadding(32, 64, 32, 32);
        view.setText("Running Westlake security-isolation probe...");
        setContentView(view);

        StringBuilder summary = new StringBuilder();
        checkJavaUidSanity(summary);
        checkHostnameMismatchFailClosed(summary);
        try {
            String raw = runNativeSecurityChecks(getCacheDir().getAbsolutePath());
            if (raw == null || raw.isEmpty()) {
                emit("sec:native-runner", "FAIL", "empty native security output", summary);
            } else {
                for (String row : raw.split("\n")) {
                    if (row.trim().isEmpty()) continue;
                    String[] parts = row.split("\t", 3);
                    if (parts.length >= 2) {
                        emit(parts[0], parts[1], parts.length >= 3 ? parts[2] : "", summary);
                    }
                }
            }
        } catch (Throwable t) {
            emit("sec:native-runner", "FAIL",
                    t.getClass().getSimpleName() + ": " + t.getMessage(), summary);
        }

        String doneLine = "[WL-CONTRACT] done";
        Log.i(TAG, doneLine);
        System.err.println(doneLine);
        summary.append(doneLine).append('\n');
        view.setText(summary.toString());
    }
}
