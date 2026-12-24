package org.community.mifos.agentic.security;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * Security configuration properties bound from the {@code gateway.security} prefix.
 *
 * <p>Enforces fail-closed defaults: at least one API key of at least
 * {@value #MIN_KEY_LENGTH} characters (and not a known placeholder) must be
 * configured, CORS is deny-all unless explicit origins are supplied, and upstream
 * Hermes configuration is validated on startup unless explicitly disabled.
 */
@ConfigurationProperties(prefix = "gateway.security")
public class GatewaySecurityProperties {

    /** Minimum required length (in characters) for any configured gateway API key. */
    public static final int MIN_KEY_LENGTH = 32;

    private static final Set<String> FORBIDDEN_PLACEHOLDERS = Set.of(
            "my-secret-key",
            "your-strong-secret-key",
            "change-me",
            "change-me-in-prod",
            "secret",
            "password");

    private List<String> apiKeys = new ArrayList<>();
    private List<String> allowedOrigins = new ArrayList<>();
    private boolean validateUpstreamConfig = true;

    /**
     * Returns the raw configured API keys prior to trimming and validation.
     *
     * @return mutable list of configured API keys (never {@code null})
     */
    public List<String> getApiKeys() {
        return apiKeys;
    }

    /**
     * Sets the configured API keys; {@code null} is normalized to an empty list.
     *
     * @param apiKeys raw API keys from configuration
     */
    public void setApiKeys(List<String> apiKeys) {
        this.apiKeys = apiKeys == null ? new ArrayList<>() : new ArrayList<>(apiKeys);
    }

    /**
     * Returns the explicit CORS allowed origins. An empty list means CORS is denied.
     *
     * @return list of allowed origins (never {@code null})
     */
    public List<String> getAllowedOrigins() {
        return allowedOrigins;
    }

    /**
     * Sets the explicit CORS allowed origins; {@code null} is normalized to an empty list.
     *
     * @param allowedOrigins allowed origin URLs (wildcard {@code *} is rejected at startup)
     */
    public void setAllowedOrigins(List<String> allowedOrigins) {
        this.allowedOrigins = allowedOrigins == null ? new ArrayList<>() : new ArrayList<>(allowedOrigins);
    }

    /**
     * Returns whether startup validation of upstream Hermes credentials and base URL is enabled.
     *
     * @return {@code true} if upstream configuration is validated on startup
     */
    public boolean isValidateUpstreamConfig() {
        return validateUpstreamConfig;
    }

    /**
     * Enables or disables startup validation of upstream Hermes configuration.
     *
     * @param validateUpstreamConfig {@code true} to validate on startup (default)
     */
    public void setValidateUpstreamConfig(boolean validateUpstreamConfig) {
        this.validateUpstreamConfig = validateUpstreamConfig;
    }

    /**
     * Normalizes (drops null/blank entries and trims whitespace) and validates
     * the configured API keys.
     *
     * @return immutable list of trimmed, validated API keys
     * @throws IllegalStateException if no non-blank keys are configured, or if any key is
     *         shorter than {@value #MIN_KEY_LENGTH} characters or matches a forbidden placeholder
     */
    public List<String> validatedApiKeys() {
        List<String> cleaned = apiKeys.stream()
                .filter(k -> k != null && !k.isBlank())
                .map(String::trim)
                .toList();
        if (cleaned.isEmpty()) {
            throw new IllegalStateException(
                    "gateway.security.api-keys (GATEWAY_API_KEYS) must contain at least one API key (>= "
                            + MIN_KEY_LENGTH + " chars)");
        }
        for (String key : cleaned) {
            if (isWeakSecret(key)) {
                throw new IllegalStateException(
                        "Configured gateway API key is too short or uses a forbidden placeholder; require >= "
                                + MIN_KEY_LENGTH + " chars");
            }
        }
        return cleaned;
    }

    /**
     * Checks whether a candidate secret is null, blank, shorter than
     * {@value #MIN_KEY_LENGTH} characters after trimming, or a forbidden placeholder.
     *
     * @param secret candidate secret value
     * @return {@code true} if the secret is weak and must be rejected
     */
    public static boolean isWeakSecret(String secret) {
        if (secret == null || secret.isBlank()) {
            return true;
        }
        String trimmed = secret.trim();
        return trimmed.length() < MIN_KEY_LENGTH
                || FORBIDDEN_PLACEHOLDERS.contains(trimmed.toLowerCase());
    }
}
