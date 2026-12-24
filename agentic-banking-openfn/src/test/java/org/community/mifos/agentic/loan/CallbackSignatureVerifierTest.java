/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.concurrent.atomic.AtomicReference;
import org.community.mifos.agentic.loan.config.OpenFnProperties;
import org.community.mifos.agentic.loan.security.CallbackSignatureVerifier;
import org.junit.jupiter.api.Test;

class CallbackSignatureVerifierTest {

    private static final String STRONG_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef";
    private static final Instant FIXED_NOW = Instant.parse("2026-12-24T12:00:00Z");
    private static final Clock FIXED_CLOCK = Clock.fixed(FIXED_NOW, ZoneOffset.UTC);

    private CallbackSignatureVerifier verifier(boolean allowLegacy) {
        OpenFnProperties props = new OpenFnProperties();
        props.setCallbackSecret(STRONG_SECRET);
        props.setCallbackSignatureWindowSeconds(300);
        props.setCallbackAllowLegacySecret(allowLegacy);
        return new CallbackSignatureVerifier(props, FIXED_CLOCK);
    }

    @Test
    void failsClosedWhenSecretIsMissingOrPlaceholder() {
        OpenFnProperties empty = new OpenFnProperties();
        assertThrows(IllegalStateException.class,
                () -> new CallbackSignatureVerifier(empty, FIXED_CLOCK).validateConfiguration());

        OpenFnProperties placeholder = new OpenFnProperties();
        placeholder.setCallbackSecret("change-me-in-prod");
        assertThrows(IllegalStateException.class,
                () -> new CallbackSignatureVerifier(placeholder, FIXED_CLOCK).validateConfiguration());

        OpenFnProperties tooShort = new OpenFnProperties();
        tooShort.setCallbackSecret("too-short-secret");
        assertThrows(IllegalStateException.class,
                () -> new CallbackSignatureVerifier(tooShort, FIXED_CLOCK).validateConfiguration());
    }

    @Test
    void acceptsValidHmacAndRejectsReplay() {
        CallbackSignatureVerifier v = verifier(false);
        byte[] body = "{\"workflowId\":\"loan-1\",\"phase\":\"ASSESSING\"}".getBytes(StandardCharsets.UTF_8);
        String ts = String.valueOf(FIXED_NOW.getEpochSecond());
        String nonce = "nonce-unique-123";
        String sig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, ts, nonce, body);

        assertTrue(v.verify(body, sig, ts, nonce, null));
        // Exact replay must be rejected
        assertFalse(v.verify(body, sig, ts, nonce, null));
    }

    @Test
    void rejectsTamperedBodyOrWrongSignature() {
        CallbackSignatureVerifier v = verifier(false);
        byte[] body = "{\"workflowId\":\"loan-1\"}".getBytes(StandardCharsets.UTF_8);
        byte[] tampered = "{\"workflowId\":\"loan-2\"}".getBytes(StandardCharsets.UTF_8);
        String ts = String.valueOf(FIXED_NOW.getEpochSecond());
        String sig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, ts, "", body);

        assertFalse(v.verify(tampered, sig, ts, null, null));
        assertFalse(v.verify(body, "sha256=" + "0".repeat(64), ts, null, null));
        assertFalse(v.verify(body, "bad-format", ts, null, null));
    }

    @Test
    void rejectsExpiredOrFutureTimestamp() {
        CallbackSignatureVerifier v = verifier(false);
        byte[] body = "{\"workflowId\":\"loan-1\"}".getBytes(StandardCharsets.UTF_8);

        String expiredTs = String.valueOf(FIXED_NOW.minusSeconds(301).getEpochSecond());
        String expiredSig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, expiredTs, "", body);
        assertFalse(v.verify(body, expiredSig, expiredTs, null, null));

        String futureTs = String.valueOf(FIXED_NOW.plusSeconds(301).getEpochSecond());
        String futureSig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, futureTs, "", body);
        assertFalse(v.verify(body, futureSig, futureTs, null, null));
    }

    @Test
    void legacySecretRejectedByDefaultAndAllowedOnlyWhenExplicitlyEnabled() {
        byte[] body = "{\"workflowId\":\"loan-1\"}".getBytes(StandardCharsets.UTF_8);

        CallbackSignatureVerifier strict = verifier(false);
        assertFalse(strict.verify(body, null, null, null, STRONG_SECRET));

        CallbackSignatureVerifier compat = verifier(true);
        assertTrue(compat.verify(body, null, null, null, STRONG_SECRET));
        assertFalse(compat.verify(body, null, null, null, "wrong-secret"));
    }

    @Test
    void rejectsOutOfRangeEpochTimestampWithoutThrowing() {
        CallbackSignatureVerifier v = verifier(false);
        byte[] body = "{\"workflowId\":\"loan-1\"}".getBytes(StandardCharsets.UTF_8);

        // Long.MAX_VALUE exceeds Instant.MAX (~3.15e16) and throws DateTimeException in Instant.ofEpochSecond
        String maxEpoch = String.valueOf(Long.MAX_VALUE);
        String sig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, maxEpoch, "", body);
        assertFalse(v.verify(body, sig, maxEpoch, null, null));

        String minEpoch = String.valueOf(Long.MIN_VALUE);
        String minSig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, minEpoch, "", body);
        assertFalse(v.verify(body, minSig, minEpoch, null, null));
    }

    @Test
    void rejectsReplayAtExactFreshnessExpiryBoundary() {
        AtomicReference<Instant> current = new AtomicReference<>(FIXED_NOW);
        Clock mutableClock = new Clock() {
            @Override public ZoneId getZone() { return ZoneOffset.UTC; }
            @Override public Clock withZone(ZoneId zone) { return this; }
            @Override public Instant instant() { return current.get(); }
        };

        OpenFnProperties props = new OpenFnProperties();
        props.setCallbackSecret(STRONG_SECRET);
        props.setCallbackSignatureWindowSeconds(300);
        props.setCallbackAllowLegacySecret(false);
        CallbackSignatureVerifier v = new CallbackSignatureVerifier(props, mutableClock);

        // Future-dated request at the upper skew edge (t0 + 300s) remains fresh until t0 + 600s
        Instant signedAt = FIXED_NOW.plusSeconds(300);
        String ts = String.valueOf(signedAt.getEpochSecond());
        String nonce = "boundary-nonce-1";
        byte[] body = "{\"workflowId\":\"loan-boundary\"}".getBytes(StandardCharsets.UTF_8);
        String sig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, ts, nonce, body);

        assertTrue(v.verify(body, sig, ts, nonce, null));

        // Advance clock to exact replay-expiry boundary (signedAt + 300s = FIXED_NOW + 600s)
        current.set(signedAt.plusSeconds(300));
        assertFalse(v.verify(body, sig, ts, nonce, null));
    }

    @Test
    void releaseReplayAllowsRetryAfterPreCommitFailure() {
        CallbackSignatureVerifier v = verifier(false);
        byte[] body = "{\"workflowId\":\"loan-retry\"}".getBytes(StandardCharsets.UTF_8);
        String ts = String.valueOf(FIXED_NOW.getEpochSecond());
        String nonce = "retry-nonce-1";
        String sig = CallbackSignatureVerifier.signHeader(STRONG_SECRET, ts, nonce, body);

        var first = v.verifyAndAcquire(body, sig, ts, nonce, null);
        assertTrue(first.valid());
        assertNotNull(first.replayKey());

        v.releaseReplay(first.replayKey());
        assertTrue(v.verify(body, sig, ts, nonce, null));
    }
}
