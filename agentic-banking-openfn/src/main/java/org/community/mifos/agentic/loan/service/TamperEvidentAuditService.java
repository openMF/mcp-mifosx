/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Append-only, tamper-evident SHA-256 hash-chained audit log.
 *
 * <p>Every security- and lifecycle-relevant event links cryptographically to the
 * preceding event via {@code event_hash = SHA-256(prev_hash|occurred_at|workflow_id|action|actor|payload_hash)}.
 * Only the SHA-256 digest of event metadata is persisted — never raw PII or credentials.
 */
@Service
public class TamperEvidentAuditService {

    public static final String GENESIS_HASH = "0".repeat(64);
    private static final ObjectMapper CANONICAL_MAPPER = new ObjectMapper()
            .configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);

    private final JdbcTemplate jdbc;
    private final Clock clock;

    public record AuditEvent(
            long seq,
            String eventId,
            String occurredAt,
            String workflowId,
            String action,
            String actor,
            String payloadHash,
            String prevHash,
            String eventHash) {}

    public record AuditVerificationResult(
            boolean valid,
            long eventCount,
            Long firstTamperedSeq,
            String headHash) {}

    @Autowired
    public TamperEvidentAuditService(JdbcTemplate jdbc) {
        this(jdbc, Clock.systemUTC());
    }

    public TamperEvidentAuditService(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    /**
     * Appends a new hash-chained audit event. Synchronized to serialize chain-head reads
     * and inserts so {@code prev_hash} links strictly in {@code seq} order.
     */
    public synchronized AuditEvent record(
            String workflowId, String action, String actor, Map<String, Object> metadata) {
        String eventId = UUID.randomUUID().toString();
        String occurredAt = clock.instant().toString();
        String safeWorkflow = workflowId == null ? "" : workflowId;
        String safeAction = action == null ? "UNKNOWN" : action;
        String safeActor = (actor == null || actor.isBlank()) ? "system" : actor;
        String payloadHash = sha256(toCanonicalJson(metadata));

        String prevHash = currentHeadHash();
        String eventHash = computeEventHash(prevHash, occurredAt, safeWorkflow, safeAction, safeActor, payloadHash);

        jdbc.update(
                "INSERT INTO audit_events "
                        + "(event_id, occurred_at, workflow_id, action, actor, payload_hash, prev_hash, event_hash) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                eventId, occurredAt, safeWorkflow, safeAction, safeActor, payloadHash, prevHash, eventHash);

        Long seq = jdbc.queryForObject(
                "SELECT seq FROM audit_events WHERE event_id = ?", Long.class, eventId);
        return new AuditEvent(
                seq != null ? seq : 0L,
                eventId, occurredAt, safeWorkflow, safeAction, safeActor, payloadHash, prevHash, eventHash);
    }

    /**
     * Walks the entire audit log in sequence order and verifies both per-row SHA-256
     * hashes and unbroken {@code prev_hash} linkage from genesis.
     */
    public AuditVerificationResult verifyChain() {
        List<AuditEvent> events = jdbc.query(
                "SELECT seq, event_id, occurred_at, workflow_id, action, actor, payload_hash, prev_hash, event_hash "
                        + "FROM audit_events ORDER BY seq ASC",
                (rs, n) -> new AuditEvent(
                        rs.getLong("seq"),
                        rs.getString("event_id"),
                        rs.getString("occurred_at"),
                        rs.getString("workflow_id"),
                        rs.getString("action"),
                        rs.getString("actor"),
                        rs.getString("payload_hash"),
                        rs.getString("prev_hash"),
                        rs.getString("event_hash")));

        String expectedPrev = GENESIS_HASH;
        for (AuditEvent e : events) {
            if (!expectedPrev.equals(e.prevHash())) {
                return new AuditVerificationResult(false, events.size(), e.seq(), expectedPrev);
            }
            String recomputed = computeEventHash(
                    e.prevHash(), e.occurredAt(), e.workflowId(), e.action(), e.actor(), e.payloadHash());
            if (!recomputed.equals(e.eventHash())) {
                return new AuditVerificationResult(false, events.size(), e.seq(), expectedPrev);
            }
            expectedPrev = e.eventHash();
        }
        return new AuditVerificationResult(true, events.size(), null, expectedPrev);
    }

    public List<AuditEvent> listByWorkflow(String workflowId) {
        return jdbc.query(
                "SELECT seq, event_id, occurred_at, workflow_id, action, actor, payload_hash, prev_hash, event_hash "
                        + "FROM audit_events WHERE workflow_id = ? ORDER BY seq ASC",
                (rs, n) -> new AuditEvent(
                        rs.getLong("seq"),
                        rs.getString("event_id"),
                        rs.getString("occurred_at"),
                        rs.getString("workflow_id"),
                        rs.getString("action"),
                        rs.getString("actor"),
                        rs.getString("payload_hash"),
                        rs.getString("prev_hash"),
                        rs.getString("event_hash")),
                workflowId);
    }

    private String currentHeadHash() {
        List<String> rows = jdbc.queryForList(
                "SELECT event_hash FROM audit_events ORDER BY seq DESC FETCH FIRST 1 ROWS ONLY",
                String.class);
        return rows.isEmpty() ? GENESIS_HASH : rows.get(0);
    }

    public static String computeEventHash(
            String prevHash,
            String occurredAt,
            String workflowId,
            String action,
            String actor,
            String payloadHash) {
        String preimage = prevHash + "|" + occurredAt + "|" + workflowId + "|"
                + action + "|" + actor + "|" + payloadHash;
        return sha256(preimage);
    }

    private static String toCanonicalJson(Map<String, Object> metadata) {
        try {
            return CANONICAL_MAPPER.writeValueAsString(metadata == null ? Map.of() : metadata);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to serialize audit metadata", e);
        }
    }

    private static String sha256(String input) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(input.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }
}
