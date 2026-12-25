package org.community.mifos.agentic.guardrail;

/**
 * Thrown by {@link PromptInjectionFirewallAdvisor} when a user prompt violates
 * banking LLM firewall rules before reaching the upstream model.
 */
public class GuardrailViolationException extends RuntimeException {

    private final String ruleId;
    private final String category;

    public GuardrailViolationException(String ruleId, String category) {
        super("Prompt blocked by guardrail rule: " + ruleId);
        this.ruleId = ruleId;
        this.category = category;
    }

    public String getRuleId() {
        return ruleId;
    }

    public String getCategory() {
        return category;
    }
}
