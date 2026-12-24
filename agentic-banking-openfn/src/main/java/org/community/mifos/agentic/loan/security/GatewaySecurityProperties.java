/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.security;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "gateway.security")
public class GatewaySecurityProperties {

    public static final int MIN_SECRET_LENGTH = 32;

    private static final Set<String> FORBIDDEN_PLACEHOLDERS = Set.of(
            "change-me",
            "change-me-in-prod",
            "my-secret-key",
            "your-strong-secret-key",
            "secret",
            "password");

    private List<String> submitterApiKeys = new ArrayList<>();
    private List<String> underwriterApiKeys = new ArrayList<>();
    private List<String> actuatorApiKeys = new ArrayList<>();
    private List<String> allowedOrigins = new ArrayList<>();

    public List<String> getSubmitterApiKeys() { return submitterApiKeys; }
    public void setSubmitterApiKeys(List<String> submitterApiKeys) {
        this.submitterApiKeys = submitterApiKeys == null ? new ArrayList<>() : new ArrayList<>(submitterApiKeys);
    }

    public List<String> getUnderwriterApiKeys() { return underwriterApiKeys; }
    public void setUnderwriterApiKeys(List<String> underwriterApiKeys) {
        this.underwriterApiKeys = underwriterApiKeys == null ? new ArrayList<>() : new ArrayList<>(underwriterApiKeys);
    }

    public List<String> getActuatorApiKeys() { return actuatorApiKeys; }
    public void setActuatorApiKeys(List<String> actuatorApiKeys) {
        this.actuatorApiKeys = actuatorApiKeys == null ? new ArrayList<>() : new ArrayList<>(actuatorApiKeys);
    }

    public List<String> getAllowedOrigins() { return allowedOrigins; }
    public void setAllowedOrigins(List<String> allowedOrigins) {
        this.allowedOrigins = allowedOrigins == null ? new ArrayList<>() : new ArrayList<>(allowedOrigins);
    }

    public List<String> validatedSubmitterKeys() {
        return validateRequiredKeys("gateway.security.submitter-api-keys (GATEWAY_SUBMITTER_API_KEYS)", submitterApiKeys);
    }

    public List<String> validatedUnderwriterKeys() {
        return validateRequiredKeys("gateway.security.underwriter-api-keys (GATEWAY_UNDERWRITER_API_KEYS)", underwriterApiKeys);
    }

    public List<String> validatedActuatorKeys() {
        List<String> cleaned = clean(actuatorApiKeys);
        for (String key : cleaned) {
            if (isWeakSecret(key)) {
                throw new IllegalStateException(
                        "gateway.security.actuator-api-keys contains a weak/placeholder key; require >= "
                                + MIN_SECRET_LENGTH + " chars");
            }
        }
        return cleaned;
    }

    private static List<String> validateRequiredKeys(String name, List<String> raw) {
        List<String> cleaned = clean(raw);
        if (cleaned.isEmpty()) {
            throw new IllegalStateException(
                    name + " must contain at least one API key (>= " + MIN_SECRET_LENGTH + " chars)");
        }
        for (String key : cleaned) {
            if (isWeakSecret(key)) {
                throw new IllegalStateException(
                        name + " contains a key that is too short or a forbidden placeholder; require >= "
                                + MIN_SECRET_LENGTH + " chars");
            }
        }
        return cleaned;
    }

    private static List<String> clean(List<String> raw) {
        return raw.stream()
                .filter(k -> k != null && !k.isBlank())
                .map(String::trim)
                .toList();
    }

    public static boolean isWeakSecret(String secret) {
        if (secret == null || secret.isBlank()) {
            return true;
        }
        String trimmed = secret.trim();
        return trimmed.length() < MIN_SECRET_LENGTH
                || FORBIDDEN_PLACEHOLDERS.contains(trimmed.toLowerCase());
    }
}
