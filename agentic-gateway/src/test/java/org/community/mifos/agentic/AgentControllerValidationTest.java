package org.community.mifos.agentic;

import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.community.mifos.agentic.service.AgentService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

@SpringBootTest
class AgentControllerValidationTest {

    @Autowired
    private WebApplicationContext wac;

    @MockitoBean
    private AgentService agentService;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.webAppContextSetup(wac).build();
        when(agentService.chat(anyString())).thenReturn("ok-reply");
    }

    @Test
    void acceptsValidTypedChatRequest() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\",\"conversationId\":\"conv-123\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reply").value("ok-reply"))
                .andExpect(jsonPath("$.conversationId").value("conv-123"));
    }

    @Test
    void rejectsInvalidPayloadsAndSanitizesUnexpectedErrors() throws Exception {
        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"   \"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.title").value("Validation Failed"));

        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\",\"conversationId\":\"../../etc/passwd\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("conversationId"));

        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"hello\\u0007world\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.title").value("Validation Failed"));

        when(agentService.chat("boom")).thenThrow(new RuntimeException("secret-internal-host:4000"));
        mockMvc.perform(post("/api/hermes/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"boom\"}"))
                .andExpect(status().isInternalServerError())
                .andExpect(jsonPath("$.detail").value("An internal error occurred"));
    }
}
