package org.community.mifos.agentic.security;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Stateless API key authentication filter using SHA-256 pre-hashed keys and
 * constant-time comparison. Never retains raw credentials in SecurityContext.
 */
public class ApiKeyAuthenticationFilter extends OncePerRequestFilter {

    private static final String BEARER_PREFIX = "Bearer ";
    private static final String API_KEY_HEADER = "X-API-Key";

    private final List<byte[]> allowedKeyHashes;

    public ApiKeyAuthenticationFilter(List<String> validApiKeys) {
        this.allowedKeyHashes = validApiKeys.stream()
                .map(ApiKeyAuthenticationFilter::sha256)
                .toList();
    }

    /**
     * Re-authenticate on Spring MVC {@code ASYNC} dispatches (used by reactive
     * {@code Flux<String>} SSE endpoints like {@code /api/hermes/chat/stream})
     * so stateless requests retain authentication when the async response completes.
     */
    @Override
    protected boolean shouldNotFilterAsyncDispatch() {
        return false;
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request,
            HttpServletResponse response,
            FilterChain filterChain) throws ServletException, IOException {

        String token = extractToken(request);
        if (token != null) {
            byte[] candidateHash = sha256(token);
            byte[] matched = null;
            for (byte[] expected : allowedKeyHashes) {
                if (MessageDigest.isEqual(expected, candidateHash)) {
                    matched = expected;
                }
            }
            if (matched != null) {
                String fingerprint = "caller:" + HexFormat.of().formatHex(matched, 0, 8);
                var auth = new UsernamePasswordAuthenticationToken(
                        fingerprint,
                        null,
                        List.of(new SimpleGrantedAuthority("ROLE_AGENT_USER")));
                SecurityContextHolder.getContext().setAuthentication(auth);
            }
        }

        filterChain.doFilter(request, response);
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
