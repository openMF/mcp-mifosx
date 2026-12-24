package org.community.mifos.agentic;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.TestPropertySource;

@SpringBootTest
@TestPropertySource(properties = {
        "spring.ai.openai.api-key=test-hermes-upstream-secret-key-0123456789",
        "spring.ai.openai.base-url=http://localhost:4000",
        "gateway.security.api-keys=0123456789abcdef0123456789abcdef"
})
class AgenticApplicationTests {

    @Test
    void contextLoads() {
    }
}
