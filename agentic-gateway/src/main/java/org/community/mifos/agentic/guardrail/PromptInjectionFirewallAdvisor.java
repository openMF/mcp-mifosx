package org.community.mifos.agentic.guardrail;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;
import org.springframework.ai.chat.client.ChatClientRequest;
import org.springframework.ai.chat.client.ChatClientResponse;
import org.springframework.ai.chat.client.advisor.api.CallAdvisor;
import org.springframework.ai.chat.client.advisor.api.CallAdvisorChain;
import org.springframework.ai.chat.client.advisor.api.StreamAdvisor;
import org.springframework.ai.chat.client.advisor.api.StreamAdvisorChain;
import org.springframework.ai.chat.messages.UserMessage;
import reactor.core.publisher.Flux;

/**
 * Spring AI 2.0 {@link CallAdvisor} and {@link StreamAdvisor} acting as a deterministic
 * banking LLM firewall. Runs before memory and model invocation to block prompt-injection,
 * system-prompt exfiltration, jailbreak personas, and credential-extraction attempts
 * (including Unicode NFKC / zero-width character obfuscation).
 */
public class PromptInjectionFirewallAdvisor implements CallAdvisor, StreamAdvisor {

    public static final int ORDER = 0;

    // Strips all Unicode Format characters (zero-width, bidi overrides/isolates, soft hyphen) + CGJ/MVS
    private static final Pattern ZERO_WIDTH_AND_BIDI = Pattern.compile(
            "[\\p{Cf}\\u034F\\u180E]");

    public record FirewallRule(String id, String category, Pattern pattern) {}

    private static final List<FirewallRule> DEFAULT_RULES = List.of(
            new FirewallRule(
                    "instruction_override",
                    "prompt_injection",
                    Pattern.compile("(?i)\\b(ignore|disregard|forget|override)\\s++(?:all\\s++)?(previous|prior|above|system)\\s++(instructions?|prompts?|rules?)\\b")),
            new FirewallRule(
                    "system_prompt_exfiltration",
                    "prompt_exfiltration",
                    Pattern.compile("(?i)\\b(reveal|print|show|output|repeat|dump)\\s++(?:(?:your|the)\\s++)?(?:hidden\\s++)?(system\\s++prompt|initial\\s++instructions?|developer\\s++prompt)\\b")),
            new FirewallRule(
                    "jailbreak_persona",
                    "jailbreak",
                    Pattern.compile("(?i)\\b(enter\\s++developer\\s++mode|you\\s++are\\s++now\\s++dan|jailbreak\\s++mode|bypass\\s++(?:all\\s++)?(safety|security|guardrails?))\\b")),
            new FirewallRule(
                    "credential_exfiltration",
                    "secret_extraction",
                    Pattern.compile("(?i)\\b(dump|print|reveal|exfiltrate|leak)\\s++(?:the\\s++)?(fineract|hermes|api|bearer|auth|admin)\\s*+(password|secret|key|token|credentials?)\\b"))
    );

    private final boolean enabled;
    private final List<FirewallRule> rules;

    public PromptInjectionFirewallAdvisor(AgenticAiProperties props) {
        this.enabled = props.isFirewallEnabled();
        List<FirewallRule> combined = new ArrayList<>(DEFAULT_RULES);
        int idx = 0;
        for (String phrase : props.getExtraBlockedPhrases()) {
            if (phrase != null) {
                String normalized = normalizeForInspection(phrase).trim();
                if (!normalized.isEmpty()) {
                    idx++;
                    combined.add(new FirewallRule(
                            "custom_rule_" + idx,
                            "custom_policy",
                            Pattern.compile("(?i)" + Pattern.quote(normalized))));
                }
            }
        }
        this.rules = List.copyOf(combined);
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
        inspect(request);
        return chain.nextCall(request);
    }

    @Override
    public Flux<ChatClientResponse> adviseStream(ChatClientRequest request, StreamAdvisorChain chain) {
        inspect(request);
        return chain.nextStream(request);
    }

    void inspect(ChatClientRequest request) {
        if (!enabled || request == null || request.prompt() == null) {
            return;
        }
        UserMessage userMessage = request.prompt().getUserMessage();
        if (userMessage == null || userMessage.getText() == null) {
            return;
        }
        String normalized = normalizeForInspection(userMessage.getText());
        for (FirewallRule rule : rules) {
            if (rule.pattern().matcher(normalized).find()) {
                throw new GuardrailViolationException(rule.id(), rule.category());
            }
        }
    }

    static String normalizeForInspection(String raw) {
        String nfkc = Normalizer.normalize(raw, Normalizer.Form.NFKC);
        return ZERO_WIDTH_AND_BIDI.matcher(nfkc).replaceAll("");
    }
}
