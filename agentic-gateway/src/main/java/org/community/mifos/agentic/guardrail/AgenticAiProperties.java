package org.community.mifos.agentic.guardrail;

import jakarta.validation.constraints.Min;
import java.util.ArrayList;
import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/**
 * Validated configuration properties for the Spring AI 2.0 advisor pipeline
 * (LLM firewall, banking PII redaction, bounded caller-scoped memory, and SSE stream watchdog).
 */
@ConfigurationProperties(prefix = "gateway.ai")
@Validated
public class AgenticAiProperties {

    private boolean firewallEnabled = true;
    private boolean piiRedactionEnabled = true;

    @Min(2)
    private int memoryMaxMessages = 20;

    @Min(1)
    private int memoryMaxConversations = 1000;

    @Min(1)
    private long memoryTtlMinutes = 60;

    @Min(1)
    private long streamIdleTimeoutSeconds = 60;

    private List<String> extraBlockedPhrases = new ArrayList<>();

    public boolean isFirewallEnabled() { return firewallEnabled; }
    public void setFirewallEnabled(boolean firewallEnabled) { this.firewallEnabled = firewallEnabled; }

    public boolean isPiiRedactionEnabled() { return piiRedactionEnabled; }
    public void setPiiRedactionEnabled(boolean piiRedactionEnabled) {
        this.piiRedactionEnabled = piiRedactionEnabled;
    }

    public int getMemoryMaxMessages() { return memoryMaxMessages; }
    public void setMemoryMaxMessages(int memoryMaxMessages) {
        this.memoryMaxMessages = memoryMaxMessages;
    }

    public int getMemoryMaxConversations() { return memoryMaxConversations; }
    public void setMemoryMaxConversations(int memoryMaxConversations) {
        this.memoryMaxConversations = memoryMaxConversations;
    }

    public long getMemoryTtlMinutes() { return memoryTtlMinutes; }
    public void setMemoryTtlMinutes(long memoryTtlMinutes) {
        this.memoryTtlMinutes = memoryTtlMinutes;
    }

    public long getStreamIdleTimeoutSeconds() { return streamIdleTimeoutSeconds; }
    public void setStreamIdleTimeoutSeconds(long streamIdleTimeoutSeconds) {
        this.streamIdleTimeoutSeconds = streamIdleTimeoutSeconds;
    }

    public List<String> getExtraBlockedPhrases() { return extraBlockedPhrases; }
    public void setExtraBlockedPhrases(List<String> extraBlockedPhrases) {
        this.extraBlockedPhrases = extraBlockedPhrases == null
                ? new ArrayList<>()
                : new ArrayList<>(extraBlockedPhrases);
    }
}
