/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan;

import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import org.community.mifos.agentic.loan.security.CallbackSignatureVerifier;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

@SpringBootTest
@TestPropertySource(properties = {
        "gateway.security.submitter-api-keys=sub-11111111111111111111111111111111",
        "gateway.security.underwriter-api-keys=und-22222222222222222222222222222222",
        "gateway.security.actuator-api-keys=act-33333333333333333333333333333333",
        "openfn.callback-secret=cbk-44444444444444444444444444444444",
        "openfn.callback-allow-legacy-secret=false",
        "loan.local-fallback-enabled=false"
})
class GatewaySecurityIntegrationTest {

    private static final String SUBMITTER_KEY = "sub-11111111111111111111111111111111";
    private static final String UNDERWRITER_KEY = "und-22222222222222222222222222222222";
    private static final String ACTUATOR_KEY = "act-33333333333333333333333333333333";
    private static final String CALLBACK_SECRET = "cbk-44444444444444444444444444444444";

    @Autowired
    private WebApplicationContext wac;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.webAppContextSetup(wac)
                .apply(springSecurity())
                .build();
    }

    @Test
    void healthIsPublicWhileMetricsRequireActuatorRole() throws Exception {
        mockMvc.perform(get("/actuator/health"))
                .andExpect(status().isOk());

        mockMvc.perform(get("/actuator/metrics"))
                .andExpect(status().isUnauthorized());

        mockMvc.perform(get("/actuator/metrics")
                        .header("Authorization", "Bearer " + SUBMITTER_KEY))
                .andExpect(status().isForbidden());

        mockMvc.perform(get("/actuator/metrics")
                        .header("Authorization", "Bearer " + ACTUATOR_KEY))
                .andExpect(status().isOk());

        mockMvc.perform(get("/actuator/metrics/jvm.memory.used")
                        .header("Authorization", "Bearer " + ACTUATOR_KEY))
                .andExpect(status().isOk());

        mockMvc.perform(get("/actuator/metrics/jvm.memory.used")
                        .header("Authorization", "Bearer " + SUBMITTER_KEY))
                .andExpect(status().isForbidden());
    }

    @Test
    void loanEndpointsRequireAuthAndEnforceSeparationOfDuties() throws Exception {
        mockMvc.perform(get("/api/loans/loan-missing/status"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error").value("unauthorized"))
                .andExpect(header().string("X-Content-Type-Options", "nosniff"))
                .andExpect(header().string("X-Frame-Options", "DENY"));

        // Submitter can read status (404 because workflow doesn't exist, not 401/403)
        mockMvc.perform(get("/api/loans/loan-missing/status")
                        .header("Authorization", "Bearer " + SUBMITTER_KEY))
                .andExpect(status().isNotFound());

        // Submitter CANNOT approve/reject HITL review (403 Forbidden)
        mockMvc.perform(post("/api/loans/loan-missing/review")
                        .header("Authorization", "Bearer " + SUBMITTER_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"action\":\"APPROVE\",\"comments\":\"rev-1\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.error").value("forbidden"));

        // Underwriter passes RBAC (reaches controller -> 404 for unknown workflow)
        mockMvc.perform(post("/api/loans/loan-missing/review")
                        .header("Authorization", "Bearer " + UNDERWRITER_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"action\":\"APPROVE\",\"comments\":\"rev-1\"}"))
                .andExpect(status().isNotFound());
    }

    @Test
    void callbackRequiresValidHmacSignatureAndBlocksReplay() throws Exception {
        byte[] payload = "{\"workflowId\":\"loan-unknown\",\"phase\":\"ASSESSING\"}"
                .getBytes(StandardCharsets.UTF_8);

        // Missing signature -> 401
        mockMvc.perform(post("/api/openfn/callback/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(payload))
                .andExpect(status().isUnauthorized());

        // Valid HMAC -> passes auth, reaches service (404 for unknown workflow)
        String ts = String.valueOf(Instant.now().getEpochSecond());
        String nonce = "it-nonce-1";
        String sig = CallbackSignatureVerifier.signHeader(CALLBACK_SECRET, ts, nonce, payload);

        mockMvc.perform(post("/api/openfn/callback/status")
                        .header(CallbackSignatureVerifier.HEADER_TIMESTAMP, ts)
                        .header(CallbackSignatureVerifier.HEADER_NONCE, nonce)
                        .header(CallbackSignatureVerifier.HEADER_SIGNATURE, sig)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(payload))
                .andExpect(status().isNotFound());

        // Exact replay -> 401
        mockMvc.perform(post("/api/openfn/callback/status")
                        .header(CallbackSignatureVerifier.HEADER_TIMESTAMP, ts)
                        .header(CallbackSignatureVerifier.HEADER_NONCE, nonce)
                        .header(CallbackSignatureVerifier.HEADER_SIGNATURE, sig)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(payload))
                .andExpect(status().isUnauthorized());
    }
}
