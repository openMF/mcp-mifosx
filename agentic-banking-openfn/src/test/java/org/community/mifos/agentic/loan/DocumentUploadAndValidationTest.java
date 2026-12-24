/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

@SpringBootTest
@TestPropertySource(properties = {
        "loan.local-fallback-enabled=false"
})
class DocumentUploadAndValidationTest {

    @Autowired
    private WebApplicationContext wac;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.webAppContextSetup(wac).build();
    }

    @Test
    void emptyPathsListReturnsSanitizedProblemDetail() throws Exception {
        mockMvc.perform(post("/api/loans/loan-missing/documents")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"paths\":[]}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.title").value("Validation Failed"))
                .andExpect(jsonPath("$.errors[0].field").value("paths"));
    }

    @Test
    void multipartUploadForUnknownWorkflowReturnsSanitized404ProblemDetail() throws Exception {
        MockMultipartFile spoofed = new MockMultipartFile(
                "file", "fake.png", "image/png", "not-a-png".getBytes(StandardCharsets.UTF_8));
        mockMvc.perform(multipart("/api/loans/loan-missing/documents/upload")
                        .file(spoofed))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.title").value("Not Found"));
    }
}
