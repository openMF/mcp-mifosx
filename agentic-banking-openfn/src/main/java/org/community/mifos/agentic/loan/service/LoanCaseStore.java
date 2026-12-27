/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>Durable JDBC-backed case store with optimistic locking ({@code version})
 * and crash-safe hydration across restarts. Falls back to an in-memory map
 * when constructed without a {@link JdbcTemplate} (e.g., pure unit tests).
 */
package org.community.mifos.agentic.loan.service;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import org.community.mifos.agentic.loan.config.LoanProperties;
import org.community.mifos.agentic.loan.model.LoanApplication;
import org.community.mifos.agentic.loan.model.LoanCaseState;
import org.community.mifos.agentic.loan.model.LoanDecision;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.OptimisticLockingFailureException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class LoanCaseStore {

    private static final ObjectMapper MAPPER = new ObjectMapper()
            .registerModule(new JavaTimeModule())
            .configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);

    private final ConcurrentHashMap<String, LoanCaseState> cases = new ConcurrentHashMap<>();
    private final Duration ttl;
    private final JdbcTemplate jdbc;

    /** In-memory constructor for lightweight unit tests without a DataSource. */
    public LoanCaseStore(LoanProperties props) {
        this(props, null);
    }

    @Autowired
    public LoanCaseStore(LoanProperties props, JdbcTemplate jdbc) {
        this.ttl = Duration.ofHours(props.getStateTtlHours());
        this.jdbc = jdbc;
    }

    /** Inserts or updates a loan case, persisting to JDBC with optimistic locking when enabled. */
    public void put(LoanCaseState state) {
        save(state);
    }

    /** Persists the current state of a loan case with optimistic concurrency control. */
    public void save(LoanCaseState state) {
        if (jdbc != null) {
            persistToJdbc(state);
        }
        cases.put(state.getWorkflowId(), state);
    }

    public Optional<LoanCaseState> get(String workflowId) {
        LoanCaseState cached = cases.get(workflowId);
        if (cached != null) {
            if (isExpired(cached)) {
                remove(workflowId);
                return Optional.empty();
            }
            return Optional.of(cached);
        }
        if (jdbc == null) {
            return Optional.empty();
        }
        Optional<LoanCaseState> loaded = loadFromJdbc(workflowId);
        if (loaded.isEmpty()) {
            return Optional.empty();
        }
        LoanCaseState state = loaded.get();
        if (isExpired(state)) {
            remove(workflowId);
            return Optional.empty();
        }
        LoanCaseState existing = cases.putIfAbsent(workflowId, state);
        return Optional.of(existing != null ? existing : state);
    }

    public Collection<LoanCaseState> all() {
        if (jdbc != null) {
            List<String> ids = jdbc.queryForList("SELECT workflow_id FROM loan_cases", String.class);
            for (String id : ids) {
                if (!cases.containsKey(id)) {
                    loadFromJdbc(id).ifPresent(s -> cases.putIfAbsent(id, s));
                }
            }
        }
        return new ArrayList<>(cases.values());
    }

    public void remove(String workflowId) {
        cases.remove(workflowId);
        if (jdbc != null) {
            jdbc.update("DELETE FROM loan_cases WHERE workflow_id = ?", workflowId);
        }
    }

    /** Clears only the in-memory cache (useful in tests to simulate a JVM restart). */
    public void clearCache() {
        cases.clear();
    }

    private boolean isExpired(LoanCaseState state) {
        return Instant.now().isAfter(state.getUpdatedAt().plus(ttl));
    }

    private void persistToJdbc(LoanCaseState state) {
        String json = serialize(state);
        Timestamp createdTs = Timestamp.from(state.getCreatedAt());
        Timestamp updatedTs = Timestamp.from(state.getUpdatedAt());

        if (state.getVersion() == 0L) {
            Integer count = jdbc.queryForObject(
                    "SELECT COUNT(*) FROM loan_cases WHERE workflow_id = ?",
                    Integer.class,
                    state.getWorkflowId());
            if (count == null || count == 0) {
                jdbc.update(
                        "INSERT INTO loan_cases (workflow_id, version, status, state_json, created_at, updated_at) "
                                + "VALUES (?, ?, ?, ?, ?, ?)",
                        state.getWorkflowId(),
                        1L,
                        state.getStatus().name(),
                        json,
                        createdTs,
                        updatedTs);
                state.setVersion(1L);
                return;
            }
        }

        long expectedVersion = state.getVersion();
        int updated = jdbc.update(
                "UPDATE loan_cases SET version = ?, status = ?, state_json = ?, updated_at = ? "
                        + "WHERE workflow_id = ? AND version = ?",
                expectedVersion + 1L,
                state.getStatus().name(),
                json,
                updatedTs,
                state.getWorkflowId(),
                expectedVersion);
        if (updated == 0) {
            throw new OptimisticLockingFailureException(
                    "Concurrent modification detected for workflowId=" + state.getWorkflowId()
                            + " at version=" + expectedVersion);
        }
        state.setVersion(expectedVersion + 1L);
    }

    private Optional<LoanCaseState> loadFromJdbc(String workflowId) {
        List<LoanCaseState> rows = jdbc.query(
                "SELECT version, state_json FROM loan_cases WHERE workflow_id = ?",
                (rs, rowNum) -> deserialize(rs.getString("state_json"), rs.getLong("version")),
                workflowId);
        return rows.isEmpty() ? Optional.empty() : Optional.of(rows.get(0));
    }

    private static String serialize(LoanCaseState state) {
        try {
            CaseSnapshot snap = new CaseSnapshot(
                    state.getWorkflowId(),
                    state.getApplication(),
                    state.getStatus(),
                    state.getSummary(),
                    state.getFinalResult(),
                    new ArrayList<>(state.getDocumentPaths()),
                    state.getIntermediate(),
                    state.getOpenfnRunId(),
                    state.getOpenfnWorkOrderId(),
                    state.getHumanAction(),
                    state.getHumanComments(),
                    state.getErrorMessage(),
                    state.getCreatedAt(),
                    state.getUpdatedAt());
            return MAPPER.writeValueAsString(snap);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to serialize LoanCaseState", e);
        }
    }

    private static LoanCaseState deserialize(String json, long version) {
        try {
            CaseSnapshot snap = MAPPER.readValue(json, CaseSnapshot.class);
            LoanCaseState state = new LoanCaseState(snap.workflowId(), snap.application());
            if (snap.status() != null) {
                state.setStatus(snap.status());
            }
            if (snap.summary() != null) {
                state.setSummary(snap.summary());
            }
            if (snap.finalResult() != null) {
                state.setFinalResult(snap.finalResult());
            }
            if (snap.documentPaths() != null) {
                state.getDocumentPaths().addAll(snap.documentPaths());
            }
            if (snap.intermediate() != null) {
                state.getIntermediate().putAll(snap.intermediate());
            }
            state.setOpenfnRunId(snap.openfnRunId());
            state.setOpenfnWorkOrderId(snap.openfnWorkOrderId());
            state.setHumanAction(snap.humanAction());
            state.setHumanComments(snap.humanComments());
            state.setErrorMessage(snap.errorMessage());
            state.restoreTimestamps(snap.createdAt(), snap.updatedAt());
            state.setVersion(version);
            return state;
        } catch (Exception e) {
            throw new IllegalStateException("Failed to deserialize LoanCaseState", e);
        }
    }

    private record CaseSnapshot(
            String workflowId,
            LoanApplication application,
            LoanCaseState.Status status,
            LoanDecision summary,
            LoanDecision finalResult,
            List<String> documentPaths,
            Map<String, Object> intermediate,
            String openfnRunId,
            String openfnWorkOrderId,
            String humanAction,
            String humanComments,
            String errorMessage,
            Instant createdAt,
            Instant updatedAt) {}
}
