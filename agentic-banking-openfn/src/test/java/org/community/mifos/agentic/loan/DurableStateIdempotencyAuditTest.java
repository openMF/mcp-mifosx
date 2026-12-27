/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.math.BigDecimal;
import org.community.mifos.agentic.loan.model.LoanApplication;
import org.community.mifos.agentic.loan.model.LoanCaseState;
import org.community.mifos.agentic.loan.service.IdempotencyService;
import org.community.mifos.agentic.loan.service.LoanCaseStore;
import org.community.mifos.agentic.loan.service.TamperEvidentAuditService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.dao.OptimisticLockingFailureException;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

@SpringBootTest
@TestPropertySource(properties = {
        "spring.datasource.url=jdbc:h2:mem:durable_audit_test;DB_CLOSE_DELAY=-1",
        "openfn.webhooks.loan-submit=http://127.0.0.1:1/unreachable",
        "loan.local-fallback-enabled=true"
})
class DurableStateIdempotencyAuditTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    @Autowired
    private WebApplicationContext wac;

    @Autowired
    private LoanCaseStore store;

    @Autowired
    private TamperEvidentAuditService auditService;

    @Autowired
    private JdbcTemplate jdbc;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.webAppContextSetup(wac).build();
        jdbc.update("DELETE FROM audit_events");
        jdbc.update("DELETE FROM idempotency_records");
        jdbc.update("DELETE FROM loan_cases");
        store.clearCache();
    }

    @Test
    void caseStateSurvivesCacheClearRestartAndCompletesHitlReview() throws Exception {
        String payload = """
                {
                  "applicantId": "APP-CRASH-1",
                  "fullName": "Ana Lopez",
                  "email": "ana@example.com",
                  "requestedAmount": 15000,
                  "termMonths": 12
                }
                """;

        MvcResult submitRes = mockMvc.perform(post("/api/loans/submit")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(payload))
                .andExpect(status().isAccepted())
                .andReturn();

        JsonNode submitJson = MAPPER.readTree(submitRes.getResponse().getContentAsString());
        String wfId = submitJson.get("workflowId").asText();
        assertNotNull(wfId);

        // Simulate JVM restart by wiping the in-memory cache completely
        store.clearCache();

        // Status & summary must hydrate cleanly from SQL
        mockMvc.perform(get("/api/loans/" + wfId + "/status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("PENDING_HUMAN_REVIEW"));

        // HITL review after restart must succeed and persist COMPLETED
        mockMvc.perform(post("/api/loans/" + wfId + "/review")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"action\":\"APPROVE\",\"comments\":\"verified\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("COMPLETED"));

        store.clearCache();
        mockMvc.perform(get("/api/loans/" + wfId + "/status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("COMPLETED"));
    }

    @Test
    void optimisticLockingRejectsStaleVersionSave() {
        LoanApplication app = LoanApplication.builder()
                .workflowId("loan-opt-1")
                .applicantId("APP-OPT")
                .fullName("Test")
                .requestedAmount(new BigDecimal("10000"))
                .termMonths(12)
                .build();
        LoanCaseState state = new LoanCaseState("loan-opt-1", app);
        store.save(state);
        assertEquals(1L, state.getVersion());

        // Simulate another replica bumping the row version directly in SQL
        jdbc.update("UPDATE loan_cases SET version = 2 WHERE workflow_id = ?", "loan-opt-1");

        state.setStatus(LoanCaseState.Status.GATHERING_DATA);
        assertThrows(OptimisticLockingFailureException.class, () -> store.save(state));
    }

    @Test
    void idempotencyKeyReplaysSameResponseAndRejectsConflictingPayload() throws Exception {
        String body1 = """
                {
                  "applicantId": "APP-IDEM-1",
                  "fullName": "Ana Lopez",
                  "requestedAmount": 12000,
                  "termMonths": 12
                }
                """;
        String body2DifferentAmount = """
                {
                  "applicantId": "APP-IDEM-1",
                  "fullName": "Ana Lopez",
                  "requestedAmount": 99000,
                  "termMonths": 12
                }
                """;

        MvcResult first = mockMvc.perform(post("/api/loans/submit")
                        .header(IdempotencyService.HEADER_NAME, "idem-key-001")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body1))
                .andExpect(status().isAccepted())
                .andReturn();
        String firstWfId = MAPPER.readTree(first.getResponse().getContentAsString()).get("workflowId").asText();

        // Exact replay returns same workflowId with Idempotency-Replayed: true
        mockMvc.perform(post("/api/loans/submit")
                        .header(IdempotencyService.HEADER_NAME, "idem-key-001")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body1))
                .andExpect(status().isAccepted())
                .andExpect(header().string(IdempotencyService.REPLAYED_HEADER, "true"))
                .andExpect(jsonPath("$.workflowId").value(firstWfId));

        // Reusing key with different payload -> 409 Conflict
        mockMvc.perform(post("/api/loans/submit")
                        .header(IdempotencyService.HEADER_NAME, "idem-key-001")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body2DifferentAmount))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error").value("idempotency_key_conflict"));

        // Invalid key characters -> 400 Bad Request
        mockMvc.perform(post("/api/loans/submit")
                        .header(IdempotencyService.HEADER_NAME, "bad key with spaces!")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body1))
                .andExpect(status().isBadRequest());
    }

    @Test
    void tamperEvidentAuditChainVerifiesCleanlyAndDetectsSqlTampering() throws Exception {
        var e1 = auditService.record("loan-aud-1", "LOAN_SUBMITTED", "gateway",
                java.util.Map.of("status", "PENDING_HUMAN_REVIEW"));
        var e2 = auditService.record("loan-aud-1", "HITL_APPROVED", "underwriter",
                java.util.Map.of("status", "COMPLETED"));

        assertEquals(TamperEvidentAuditService.GENESIS_HASH, e1.prevHash());
        assertEquals(e1.eventHash(), e2.prevHash());

        // Intact chain -> 200 OK, valid=true
        mockMvc.perform(get("/api/audit/verify"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.valid").value(true))
                .andExpect(jsonPath("$.eventCount").value(2));

        // Workflow trail endpoint returns ordered events
        mockMvc.perform(get("/api/audit/workflows/loan-aud-1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].action").value("LOAN_SUBMITTED"))
                .andExpect(jsonPath("$[1].action").value("HITL_APPROVED"));

        // Tamper with historical row 1 directly in SQL
        jdbc.update("UPDATE audit_events SET action = 'FORGED_ACTION' WHERE seq = ?", e1.seq());

        // Verification must immediately detect tampering on e1.seq() -> 409 Conflict
        var result = auditService.verifyChain();
        assertFalse(result.valid());
        assertEquals(e1.seq(), result.firstTamperedSeq());

        mockMvc.perform(get("/api/audit/verify"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.valid").value(false))
                .andExpect(jsonPath("$.firstTamperedSeq").value(e1.seq()));
        assertTrue(result.eventCount() == 2);
    }
}
