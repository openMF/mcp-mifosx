package org.community.mifos.agentic.service;

import java.time.Duration;
import java.util.concurrent.TimeoutException;
import org.community.mifos.agentic.guardrail.AgenticAiProperties;
import org.community.mifos.agentic.guardrail.CallerConversationKey;
import org.community.mifos.agentic.guardrail.GuardrailViolationException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.chat.client.ChatClient;
import org.springframework.ai.chat.client.advisor.MessageChatMemoryAdvisor;
import org.springframework.ai.chat.memory.ChatMemory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Flux;

@Service
public class AgentService {

    private static final Logger log = LoggerFactory.getLogger(AgentService.class);

    private final ChatClient chatClient;
    private final MessageChatMemoryAdvisor memoryAdvisor;
    private final AgenticAiProperties aiProps;

    public AgentService(
            @Qualifier("hermesChatClient") ChatClient hermesChatClient,
            MessageChatMemoryAdvisor memoryAdvisor,
            AgenticAiProperties aiProps) {
        this.chatClient = hermesChatClient;
        this.memoryAdvisor = memoryAdvisor;
        this.aiProps = aiProps;
    }

    /** Stateless non-streaming call through firewall and PII redaction advisors. */
    public String chat(String userMessage) {
        return chatClient.prompt()
                .user(userMessage)
                .call()
                .content();
    }

    /**
     * Multi-turn call with verified caller-scoped ChatMemory isolation.
     * Requests without a verified caller identity or conversationId run statelessly
     * so unauthenticated callers never share a conversation namespace.
     */
    public String chatWithHistory(String userMessage, String verifiedCallerId, String conversationId) {
        if (verifiedCallerId == null || verifiedCallerId.isBlank()
                || conversationId == null || conversationId.isBlank()) {
            return chat(userMessage);
        }
        String scopedId = CallerConversationKey.of(verifiedCallerId, conversationId);
        return chatClient.prompt()
                .user(userMessage)
                .advisors(memoryAdvisor)
                .advisors(spec -> spec.param(ChatMemory.CONVERSATION_ID, scopedId))
                .call()
                .content();
    }

    /** Stateless streaming call with SSE stall watchdog. */
    public Flux<String> chatStream(String userMessage) {
        return chatStream(userMessage, null, null);
    }

    /**
     * Streaming response with optional verified-caller ChatMemory, firewall, PII redaction,
     * and a mid-stream idle stall watchdog so hung upstream streams terminate cleanly.
     */
    public Flux<String> chatStream(String userMessage, String verifiedCallerId, String conversationId) {
        Duration idleTimeout = Duration.ofSeconds(aiProps.getStreamIdleTimeoutSeconds());
        return Flux.defer(() -> {
                    var promptSpec = chatClient.prompt().user(userMessage);
                    if (verifiedCallerId != null && !verifiedCallerId.isBlank()
                            && conversationId != null && !conversationId.isBlank()) {
                        String scopedId = CallerConversationKey.of(verifiedCallerId, conversationId);
                        promptSpec = promptSpec
                                .advisors(memoryAdvisor)
                                .advisors(spec -> spec.param(ChatMemory.CONVERSATION_ID, scopedId));
                    }
                    return promptSpec.stream().content();
                })
                .timeout(idleTimeout)
                .onErrorResume(TimeoutException.class, ex -> {
                    log.warn("SSE stream stalled for > {}s; terminating stream", idleTimeout.toSeconds());
                    return Flux.just("[ERROR: stream_timeout]");
                })
                .onErrorResume(GuardrailViolationException.class, ex -> {
                    log.warn("SSE stream blocked by guardrail rule {}", ex.getRuleId());
                    return Flux.just("[ERROR: guardrail_blocked:" + ex.getRuleId() + "]");
                });
    }
}
