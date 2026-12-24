package org.community.mifos.agentic.security;

import jakarta.annotation.PostConstruct;
import java.net.URI;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * Fail-closed startup validation for upstream Hermes credentials and base URL.
 */
@Component
public class UpstreamConfigValidator {

    private static final Set<String> FORBIDDEN_API_KEYS = Set.of(
            "my-secret-key",
            "your-strong-secret-key",
            "change-me",
            "change-me-in-prod");

    private final GatewaySecurityProperties securityProps;
    private final String hermesApiKey;
    private final String hermesBaseUrl;

    public UpstreamConfigValidator(
            GatewaySecurityProperties securityProps,
            @Value("${spring.ai.openai.api-key:}") String hermesApiKey,
            @Value("${spring.ai.openai.base-url:}") String hermesBaseUrl) {
        this.securityProps = securityProps;
        this.hermesApiKey = hermesApiKey;
        this.hermesBaseUrl = hermesBaseUrl;
    }

    @PostConstruct
    void validate() {
        if (!securityProps.isValidateUpstreamConfig()) {
            return;
        }
        if (hermesApiKey == null || hermesApiKey.isBlank()
                || FORBIDDEN_API_KEYS.contains(hermesApiKey.trim().toLowerCase())) {
            throw new IllegalStateException(
                    "HERMES_API_KEY (spring.ai.openai.api-key) must be configured with a non-placeholder secret");
        }
        if (hermesBaseUrl == null || hermesBaseUrl.isBlank()) {
            throw new IllegalStateException(
                    "HERMES_BASE_URL (spring.ai.openai.base-url) must be configured");
        }
        URI uri;
        try {
            uri = URI.create(hermesBaseUrl.trim());
        } catch (IllegalArgumentException e) {
            throw new IllegalStateException("HERMES_BASE_URL is not a valid URI", e);
        }
        String scheme = uri.getScheme();
        if (scheme == null || (!scheme.equalsIgnoreCase("http") && !scheme.equalsIgnoreCase("https"))
                || uri.getHost() == null || uri.getHost().isBlank()) {
            throw new IllegalStateException(
                    "HERMES_BASE_URL must be an absolute http(s) URL with a valid host");
        }
    }
}
