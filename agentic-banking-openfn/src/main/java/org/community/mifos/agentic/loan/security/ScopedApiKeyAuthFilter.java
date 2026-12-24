/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.security;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Stateless role-scoped API key filter using SHA-256 pre-hashed keys and
 * constant-time comparison. Enforces separation of duties between loan
 * submitters and loan underwriters.
 */
public class ScopedApiKeyAuthFilter extends OncePerRequestFilter {

    private static final String BEARER_PREFIX = "Bearer ";
    private static final String API_KEY_HEADER = "X-API-Key";

    private final List<byte[]> submitterHashes;
    private final List<byte[]> underwriterHashes;
    private final List<byte[]> actuatorHashes;

    public ScopedApiKeyAuthFilter(
            List<String> submitterKeys,
            List<String> underwriterKeys,
            List<String> actuatorKeys) {
        this.submitterHashes = submitterKeys.stream().map(ScopedApiKeyAuthFilter::sha256).toList();
        this.underwriterHashes = underwriterKeys.stream().map(ScopedApiKeyAuthFilter::sha256).toList();
        this.actuatorHashes = actuatorKeys.stream().map(ScopedApiKeyAuthFilter::sha256).toList();
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request,
            HttpServletResponse response,
            FilterChain filterChain) throws ServletException, IOException {

        String token = extractToken(request);
        if (token != null) {
            byte[] candidate = sha256(token);
            List<GrantedAuthority> authorities = new ArrayList<>();
            boolean isSubmitter = matchesAny(submitterHashes, candidate);
            boolean isUnderwriter = matchesAny(underwriterHashes, candidate);
            boolean isActuator = matchesAny(actuatorHashes, candidate);

            if (isSubmitter) {
                authorities.add(new SimpleGrantedAuthority("ROLE_LOAN_SUBMITTER"));
            }
            if (isUnderwriter) {
                authorities.add(new SimpleGrantedAuthority("ROLE_LOAN_UNDERWRITER"));
                if (!isSubmitter) {
                    authorities.add(new SimpleGrantedAuthority("ROLE_LOAN_SUBMITTER"));
                }
            }
            if (isActuator) {
                authorities.add(new SimpleGrantedAuthority("ROLE_ACTUATOR"));
            }

            if (!authorities.isEmpty()) {
                String fingerprint = "caller:" + HexFormat.of().formatHex(candidate, 0, 8);
                var auth = new UsernamePasswordAuthenticationToken(fingerprint, null, authorities);
                SecurityContextHolder.getContext().setAuthentication(auth);
            }
        }

        filterChain.doFilter(request, response);
    }

    private static boolean matchesAny(List<byte[]> hashes, byte[] candidate) {
        boolean matched = false;
        for (byte[] expected : hashes) {
            if (MessageDigest.isEqual(expected, candidate)) {
                matched = true;
            }
        }
        return matched;
    }

    private static String extractToken(HttpServletRequest request) {
        String authHeader = request.getHeader("Authorization");
        if (authHeader != null && authHeader.startsWith(BEARER_PREFIX)) {
            String candidate = authHeader.substring(BEARER_PREFIX.length()).trim();
            if (!candidate.isEmpty()) {
                return candidate;
            }
        }
        String apiKeyHeader = request.getHeader(API_KEY_HEADER);
        if (apiKeyHeader != null && !apiKeyHeader.isBlank()) {
            return apiKeyHeader.trim();
        }
        return null;
    }

    private static byte[] sha256(String value) {
        try {
            return MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }
}
