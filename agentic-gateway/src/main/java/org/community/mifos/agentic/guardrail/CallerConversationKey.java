package org.community.mifos.agentic.guardrail;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

/**
 * Produces caller-isolated conversation keys for {@code ChatMemory} so two verified
 * callers supplying the same {@code conversationId} can never read or pollute each
 * other's multi-turn history. Requires a non-blank verified caller identity.
 */
public final class CallerConversationKey {

    private CallerConversationKey() {}

    public static String of(String verifiedCallerId, String conversationId) {
        if (verifiedCallerId == null || verifiedCallerId.isBlank()) {
            throw new IllegalArgumentException("verifiedCallerId must not be blank");
        }
        if (conversationId == null || conversationId.isBlank()) {
            throw new IllegalArgumentException("conversationId must not be blank");
        }
        return sha256Prefix(verifiedCallerId.trim()) + ":" + conversationId.trim();
    }

    private static String sha256Prefix(String value) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(hash, 0, 8);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }
}
