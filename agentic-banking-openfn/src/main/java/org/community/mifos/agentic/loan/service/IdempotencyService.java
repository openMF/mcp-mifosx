/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Durable {@code Idempotency-Key} store preventing duplicate loan submissions and
 * duplicate HITL reviews on client/network retries.
 *
 * <p>Replaying the same key with an identical payload hash returns the cached response;
 * reusing a key with a different payload throws {@link IdempotencyConflictException} (HTTP 409).
 */
@Service
public class IdempotencyService {

    public static final String HEADER_NAME = "Idempotency-Key";
    public static final String REPLAYED_HEADER = "Idempotency-Replayed";
    private static final Pattern VALID_KEY = Pattern.compile("^[A-Za-z0-9._:-]{1,128}$");
    private static final Duration DEFAULT_TTL = Duration.ofHours(24);
    private static final TypeReference<Map<String, Object>> MAP_TYPE = new TypeReference<>() {};
    private static final ObjectMapper MAPPER = new ObjectMapper()
            .registerModule(new JavaTimeModule())
            .configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);

    private final JdbcTemplate jdbc;
    private final Clock clock;

    public record CachedResponse(int httpStatus, Map<String, Object> body) {}

    public static class IdempotencyConflictException extends RuntimeException {
        public IdempotencyConflictException(String message) {
            super(message);
        }
    }

    @Autowired
    public IdempotencyService(JdbcTemplate jdbc) {
        this(jdbc, Clock.systemUTC());
    }

    public IdempotencyService(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    public String normalizeKey(String rawKey) {
        if (rawKey == null || rawKey.isBlank()) {
            return null;
        }
        String trimmed = rawKey.trim();
        if (!VALID_KEY.matcher(trimmed).matches()) {
            throw new IllegalArgumentException(
                    "Idempotency-Key must be 1-128 characters matching [A-Za-z0-9._:-]");
        }
        return trimmed;
    }

    public String hashRequest(Object request) {
        try {
            String canonical = MAPPER.writeValueAsString(request);
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(canonical.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException | com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new IllegalStateException("Failed to hash request payload", e);
        }
    }

    public Optional<CachedResponse> findExisting(String key, String scope, String requestHash) {
        Instant now = clock.instant();
        List<StoredRow> rows = jdbc.query(
                "SELECT request_hash, http_status, response_json, expires_at "
                        + "FROM idempotency_records WHERE idempotency_key = ? AND scope = ?",
                (rs, n) -> new StoredRow(
                        rs.getString("request_hash"),
                        rs.getInt("http_status"),
                        rs.getString("response_json"),
                        rs.getTimestamp("expires_at").toInstant()),
                key, scope);
        if (rows.isEmpty()) {
            return Optional.empty();
        }
        StoredRow row = rows.get(0);
        if (now.isAfter(row.expiresAt())) {
            jdbc.update("DELETE FROM idempotency_records WHERE idempotency_key = ? AND scope = ?", key, scope);
            return Optional.empty();
        }
        if (!row.requestHash().equals(requestHash)) {
            throw new IdempotencyConflictException(
                    "Idempotency-Key was already used with a different request payload");
        }
        try {
            Map<String, Object> body = MAPPER.readValue(row.responseJson(), MAP_TYPE);
            return Optional.of(new CachedResponse(row.httpStatus(), body));
        } catch (Exception e) {
            throw new IllegalStateException("Failed to deserialize cached idempotency response", e);
        }
    }

    public void store(String key, String scope, String requestHash, int httpStatus, Map<String, Object> body) {
        Instant now = clock.instant();
        try {
            String json = MAPPER.writeValueAsString(body);
            jdbc.update(
                    "INSERT INTO idempotency_records "
                            + "(idempotency_key, scope, request_hash, http_status, response_json, created_at, expires_at) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    key, scope, requestHash, httpStatus, json,
                    Timestamp.from(now), Timestamp.from(now.plus(DEFAULT_TTL)));
        } catch (DataIntegrityViolationException dup) {
            // Concurrent writer won the race: verify hash matches, otherwise surface 409 conflict
            findExisting(key, scope, requestHash);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to persist idempotency record", e);
        }
    }

    private record StoredRow(String requestHash, int httpStatus, String responseJson, Instant expiresAt) {}
}
