package org.community.mifos.agentic;

import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.community.mifos.agentic.service.AgentService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import reactor.core.publisher.Flux;

@SpringBootTest
@TestPropertySource(properties = {
        "spring.ai.openai.api-key=test-hermes-upstream-secret-key-0123456789",
        "spring.ai.openai.base-url=http://localhost:4000",
        "gateway.security.api-keys=0123456789abcdef0123456789abcdef"
})
class GatewaySecurityTest {

    private static final String VALID_KEY = "0123456789abcdef0123456789abcdef";

    @Autowired
    private WebApplicationContext wac;

    @MockitoBean
    private AgentService agentService;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.webAppContextSetup(wac)
                .apply(springSecurity())
                .build();
        when(agentService.chat(anyString())).thenReturn("ok-reply");
        when(agentService.chatStream(anyString())).thenReturn(Flux.just("chunk-1", "chunk-2"));
    }

    @Test
    void unauthenticatedChatIsRejectedWith401AndSecurityHeaders() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error").value("unauthorized"))
                .andExpect(header().string("X-Content-Type-Options", "nosniff"))
                .andExpect(header().string("X-Frame-Options", "DENY"));
    }

    @Test
    void wrongApiKeyIsRejectedWith401() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .header("Authorization", "Bearer wrong-key-00000000000000000000000000")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\"}"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void bearerTokenGrantsAccessToChat() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .header("Authorization", "Bearer " + VALID_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reply").value("ok-reply"));
    }

    @Test
    void apiKeyHeaderGrantsAccessToChat() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .header("X-API-Key", VALID_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reply").value("ok-reply"));
    }

    @Test
    void authorizedAsyncStreamCompletesNormally() throws Exception {
        MvcResult mvcResult = mockMvc.perform(post("/api/hermes/chat/stream")
                        .header("Authorization", "Bearer " + VALID_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\"}"))
                .andExpect(request().asyncStarted())
                .andReturn();

        mockMvc.perform(asyncDispatch(mvcResult))
                .andExpect(status().isOk())
                .andExpect(content().string(org.hamcrest.Matchers.containsString("chunk-1")));
    }

    @Test
    void healthEndpointIsPublicAndOtherEndpointsAreDenied() throws Exception {
        mockMvc.perform(get("/actuator/health"))
                .andExpect(status().isOk());

        mockMvc.perform(get("/actuator/env")
                        .header("Authorization", "Bearer " + VALID_KEY))
                .andExpect(status().isForbidden());
    }
}
