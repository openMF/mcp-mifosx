package org.community.mifos.agentic.guardrail;

import java.util.HashMap;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.chat.client.ChatClientRequest;
import org.springframework.ai.chat.client.ChatClientResponse;
import org.springframework.ai.chat.client.advisor.api.CallAdvisor;
import org.springframework.ai.chat.client.advisor.api.CallAdvisorChain;
import org.springframework.ai.chat.client.advisor.api.StreamAdvisor;
import org.springframework.ai.chat.client.advisor.api.StreamAdvisorChain;
import org.springframework.ai.chat.messages.UserMessage;
import org.springframework.ai.chat.prompt.Prompt;
import reactor.core.publisher.Flux;

/**
 * Spring AI 2.0 {@link CallAdvisor} and {@link StreamAdvisor} that redacts banking PII
 * from outbound user messages before they enter {@code ChatMemory} or reach the upstream LLM.
 */
public class PiiRedactionAdvisor implements CallAdvisor, StreamAdvisor {

    public static final int ORDER = 10;
    public static final String CONTEXT_REDACTION_COUNTS = "gateway.pii.redactionCounts";

    private static final Logger log = LoggerFactory.getLogger(PiiRedactionAdvisor.class);

    private final boolean enabled;

    public PiiRedactionAdvisor(AgenticAiProperties props) {
        this.enabled = props.isPiiRedactionEnabled();
    }

    @Override
    public String getName() {
        return getClass().getSimpleName();
    }

    @Override
    public int getOrder() {
        return ORDER;
    }

    @Override
    public ChatClientResponse adviseCall(ChatClientRequest request, CallAdvisorChain chain) {
        return chain.nextCall(sanitizeRequest(request));
    }

    @Override
    public Flux<ChatClientResponse> adviseStream(ChatClientRequest request, StreamAdvisorChain chain) {
        return chain.nextStream(sanitizeRequest(request));
    }

    ChatClientRequest sanitizeRequest(ChatClientRequest request) {
        if (!enabled || request == null || request.prompt() == null) {
            return request;
        }
        UserMessage original = request.prompt().getUserMessage();
        if (original == null || original.getText() == null || original.getText().isEmpty()) {
            return request;
        }

        BankingPiiRedactor.RedactionResult result = BankingPiiRedactor.redact(original.getText());
        if (result.totalRedactions() == 0) {
            return request;
        }

        log.info("Redacted {} PII item(s) across categories {} before LLM/memory",
                result.totalRedactions(), result.redactedCounts().keySet());

        Prompt sanitizedPrompt = request.prompt().augmentUserMessage(result.redactedText());
        Map<String, Object> updatedContext = new HashMap<>(request.context());
        updatedContext.put(CONTEXT_REDACTION_COUNTS, result.redactedCounts());

        return request.mutate()
                .prompt(sanitizedPrompt)
                .context(updatedContext)
                .build();
    }
}
