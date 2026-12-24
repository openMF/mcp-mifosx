/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.security;

import jakarta.annotation.PostConstruct;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.DateTimeException;
import java.time.Duration;
import java.time.Instant;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.PriorityQueue;
import java.util.concurrent.ConcurrentHashMap;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.community.mifos.agentic.loan.config.OpenFnProperties;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Verifies inbound OpenFn webhook callbacks using HMAC-SHA256 over the raw
 * request bytes with timestamp window validation and replay protection.
 *
 * <p>Header contract (primary mode):
 * <ul>
 *   <li>{@code X-OpenFn-Timestamp}: Unix epoch seconds</li>
 *   <li>{@code X-OpenFn-Signature}: {@code sha256=<64-char-lowercase-hex>}</li>
 *   <li>{@code X-OpenFn-Nonce}: optional unique request nonce</li>
 * </ul>
 *
 * <p>Signed payload:
 * {@code <timestamp>.<rawBody>} (or {@code <timestamp>.<nonce>.<rawBody>} if nonce is provided).
 */
@Component
public class CallbackSignatureVerifier {

    public static final String HEADER_SIGNATURE = "X-OpenFn-Signature";
    public static final String HEADER_TIMESTAMP = "X-OpenFn-Timestamp";
    public static final String HEADER_NONCE = "X-OpenFn-Nonce";
    public static final String HEADER_LEGACY_SECRET = "X-OpenFn-Secret";

    private static final String SIGNATURE_PREFIX = "sha256=";
    private static final String HMAC_ALGO = "HmacSHA256";
    private static final int CLEANUP_BATCH_LIMIT = 64;

    private final OpenFnProperties props;
    private final Clock clock;
    private final ConcurrentHashMap<String, Instant> seenReplayTokens = new ConcurrentHashMap<>();
    private final PriorityQueue<ReplayEntry> expiryQueue =
            new PriorityQueue<>(Comparator.comparing(ReplayEntry::expiry));
    private final Object queueLock = new Object();

    private record ReplayEntry(String key, Instant expiry) {}

    /**
     * Result of callback verification. When {@link #replayKey()} is non-null, callers
     * may invoke {@link #releaseReplay(String)} if processing fails before the case
     * state is updated, so a retry of the same signed delivery is not permanently blocked.
     */
    public record VerificationResult(boolean valid, String replayKey) {
        static final VerificationResult INVALID = new VerificationResult(false, null);
        static final VerificationResult VALID_LEGACY = new VerificationResult(true, null);
    }

    @Autowired
    public CallbackSignatureVerifier(OpenFnProperties props) {
        this(props, Clock.systemUTC());
    }

    public CallbackSignatureVerifier(OpenFnProperties props, Clock clock) {
        this.props = props;
        this.clock = clock;
    }

    @PostConstruct
    public void validateConfiguration() {
        if (GatewaySecurityProperties.isWeakSecret(props.getCallbackSecret())) {
            throw new IllegalStateException(
                    "openfn.callback-secret (OPENFN_CALLBACK_SECRET) must be configured with a non-placeholder secret >= "
                            + GatewaySecurityProperties.MIN_SECRET_LENGTH + " chars");
        }
        if (props.getCallbackSignatureWindowSeconds() <= 0) {
            throw new IllegalStateException("openfn.callback-signature-window-seconds must be > 0");
        }
    }

    public boolean verify(
            byte[] rawBody,
            String signatureHeader,
            String timestampHeader,
            String nonceHeader,
            String legacySecretHeader) {
        return verifyAndAcquire(rawBody, signatureHeader, timestampHeader, nonceHeader, legacySecretHeader).valid();
    }

    public VerificationResult verifyAndAcquire(
            byte[] rawBody,
            String signatureHeader,
            String timestampHeader,
            String nonceHeader,
            String legacySecretHeader) {

        String secret = props.getCallbackSecret();
        if (GatewaySecurityProperties.isWeakSecret(secret)) {
            return VerificationResult.INVALID;
        }

        boolean hasHmacHeaders = (signatureHeader != null && !signatureHeader.isBlank())
                || (timestampHeader != null && !timestampHeader.isBlank());

        if (hasHmacHeaders) {
            return verifyHmac(secret, rawBody, signatureHeader, timestampHeader, nonceHeader);
        }

        if (props.isCallbackAllowLegacySecret() && legacySecretHeader != null && !legacySecretHeader.isBlank()) {
            boolean matches = MessageDigest.isEqual(
                    secret.trim().getBytes(StandardCharsets.UTF_8),
                    legacySecretHeader.trim().getBytes(StandardCharsets.UTF_8));
            return matches ? VerificationResult.VALID_LEGACY : VerificationResult.INVALID;
        }

        return VerificationResult.INVALID;
    }

    /**
     * Releases a previously acquired replay key when delivery fails before updating state.
     */
    public void releaseReplay(String replayKey) {
        if (replayKey != null) {
            seenReplayTokens.remove(replayKey);
        }
    }

    private VerificationResult verifyHmac(
            String secret,
            byte[] rawBody,
            String signatureHeader,
            String timestampHeader,
            String nonceHeader) {

        if (signatureHeader == null || !signatureHeader.startsWith(SIGNATURE_PREFIX)
                || timestampHeader == null || timestampHeader.isBlank()) {
            return VerificationResult.INVALID;
        }

        String trimmedTimestamp = timestampHeader.trim();
        Instant requestTime;
        try {
            long epochSeconds = Long.parseLong(trimmedTimestamp);
            requestTime = Instant.ofEpochSecond(epochSeconds);
        } catch (NumberFormatException | DateTimeException e) {
            return VerificationResult.INVALID;
        }

        Instant now = clock.instant();
        long windowSeconds = props.getCallbackSignatureWindowSeconds();
        Duration maxSkew = Duration.ofSeconds(windowSeconds);
        if (Duration.between(requestTime, now).abs().compareTo(maxSkew) > 0) {
            return VerificationResult.INVALID;
        }

        String providedHex = signatureHeader.substring(SIGNATURE_PREFIX.length()).trim();
        byte[] providedBytes;
        try {
            providedBytes = HexFormat.of().parseHex(providedHex);
        } catch (IllegalArgumentException e) {
            return VerificationResult.INVALID;
        }
        if (providedBytes.length != 32) {
            return VerificationResult.INVALID;
        }

        String trimmedNonce = nonceHeader == null ? "" : nonceHeader.trim();
        byte[] expectedBytes = computeHmac(secret.trim(), trimmedTimestamp, trimmedNonce, rawBody);

        if (!MessageDigest.isEqual(expectedBytes, providedBytes)) {
            return VerificationResult.INVALID;
        }

        String replayKey = trimmedNonce.isEmpty()
                ? trimmedTimestamp + ":" + providedHex.toLowerCase()
                : trimmedTimestamp + ":" + trimmedNonce;

        // Retain the replay record for every instant the signed timestamp can still pass
        // freshness validation (requestTime + windowSeconds, inclusive).
        Instant expiry = requestTime.plusSeconds(windowSeconds);
        if (!recordNonReplay(replayKey, now, expiry)) {
            return VerificationResult.INVALID;
        }
        return new VerificationResult(true, replayKey);
    }

    private boolean recordNonReplay(String replayKey, Instant now, Instant expiry) {
        evictExpiredAmortized(now);

        Instant existing = seenReplayTokens.putIfAbsent(replayKey, expiry);
        if (existing != null) {
            if (now.isAfter(existing)) {
                if (!seenReplayTokens.replace(replayKey, existing, expiry)) {
                    return false;
                }
            } else {
                return false;
            }
        }

        synchronized (queueLock) {
            expiryQueue.offer(new ReplayEntry(replayKey, expiry));
        }
        return true;
    }

    /**
     * Amortized O(log N) cleanup using the expiry-ordered min-heap. Only evicts entries
     * whose replay window has strictly expired ({@code now.isAfter(entry.expiry)}),
     * preserving all unexpired replay records without full-map scans.
     */
    private void evictExpiredAmortized(Instant now) {
        synchronized (queueLock) {
            int evicted = 0;
            while (evicted < CLEANUP_BATCH_LIMIT) {
                ReplayEntry head = expiryQueue.peek();
                if (head == null || !now.isAfter(head.expiry())) {
                    break;
                }
                expiryQueue.poll();
                seenReplayTokens.remove(head.key(), head.expiry());
                evicted++;
            }
        }
    }

    public static byte[] computeHmac(String secret, String timestamp, String nonce, byte[] rawBody) {
        try {
            Mac mac = Mac.getInstance(HMAC_ALGO);
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), HMAC_ALGO));
            mac.update(timestamp.getBytes(StandardCharsets.UTF_8));
            mac.update((byte) '.');
            if (nonce != null && !nonce.isEmpty()) {
                mac.update(nonce.getBytes(StandardCharsets.UTF_8));
                mac.update((byte) '.');
            }
            if (rawBody != null && rawBody.length > 0) {
                mac.update(rawBody);
            }
            return mac.doFinal();
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("HMAC-SHA256 computation failed", e);
        }
    }

    public static String signHeader(String secret, String timestamp, String nonce, byte[] rawBody) {
        return SIGNATURE_PREFIX + HexFormat.of().formatHex(computeHmac(secret, timestamp, nonce, rawBody));
    }
}
