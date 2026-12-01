/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.gateway.config;

import org.mifos.community.copilot.core.agent.AgentLoop;
import org.mifos.community.copilot.core.approval.ApprovalStore;
import org.mifos.community.copilot.core.audit.FileActionAudit;
import org.springframework.beans.factory.annotation.Value;
import org.mifos.community.copilot.core.convo.ConversationStore;
import org.mifos.community.copilot.core.convo.FineractTurnLog;
import org.mifos.community.copilot.core.convo.TurnLog;
import org.mifos.community.copilot.core.llm.LlmClient;
import org.mifos.community.copilot.core.llm.OpenAiCompatibleLlmClient;
import org.mifos.community.copilot.core.llm.ScriptedLlmClient;
import org.mifos.community.copilot.core.tools.FineractRestToolExecutor;
import org.mifos.community.copilot.core.tools.ToolExecutor;
import org.mifos.community.copilot.core.tools.ToolManifest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.reactive.CorsWebFilter;
import org.springframework.web.cors.reactive.UrlBasedCorsConfigurationSource;

import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.util.List;
import java.util.Locale;

/** Builds the framework-free core from configuration and exposes it as Spring beans. */
@Configuration
public class CoreWiring {

    private static final Logger log = LoggerFactory.getLogger(CoreWiring.class);

    @Bean
    ToolManifest toolManifest() throws IOException {
        try (InputStream yaml = getClass().getResourceAsStream("/tools.yaml")) {
            ToolManifest manifest = ToolManifest.load(yaml);
            log.info("Loaded {} tools from the default-deny manifest", manifest.size());
            return manifest;
        }
    }

    @Bean
    LlmClient llmClient(GatewayProperties properties) {
        GatewayProperties.Llm llm = properties.llm();
        if (isMock(llm)) {
            log.warn("LLM provider = mock (no API key configured). Tools still execute for real; "
                    + "set COPILOT_LLM_PROVIDER=groq|openai|ollama for a real model.");
            return new ScriptedLlmClient();
        }
        String baseUrl = resolveBaseUrl(llm.provider(), llm.baseUrl());
        log.info("LLM provider = {} ({}), model = {}, data-residency = {}", llm.provider(), baseUrl, llm.model(),
                llm.dataResidency());
        return new OpenAiCompatibleLlmClient(baseUrl, llm.apiKey(), llm.model());
    }

    /**
     * Endpoint for a provider name. Known providers get theirs for free; anything else that is
     * OpenAI-compatible (Azure OpenAI, vLLM, OpenRouter, a private gateway) supplies its own via
     * {@code COPILOT_LLM_BASE_URL}, which also overrides a known provider's default.
     *
     * <p>Lower-casing is pinned to {@link Locale#ROOT}: under a Turkish locale the default rules
     * turn {@code OPENAI} into {@code openaı}, which would miss the branch and leave the endpoint
     * unset.
     */
    static String resolveBaseUrl(String provider, String configuredBaseUrl) {
        boolean explicit = configuredBaseUrl != null && !configuredBaseUrl.isBlank();
        if (explicit) {
            return configuredBaseUrl;
        }
        return switch (provider == null ? "" : provider.trim().toLowerCase(Locale.ROOT)) {
            case "groq" -> "https://api.groq.com/openai/v1";
            case "openai" -> "https://api.openai.com/v1";
            case "ollama" -> "http://localhost:11434/v1";
            default -> configuredBaseUrl;
        };
    }

    @Bean
    ToolExecutor toolExecutor(GatewayProperties properties) {
        log.info("Tool executor = direct Fineract REST at {}{} (officer credential passthrough)",
                properties.fineract().baseUrl(), properties.fineract().apiPath());
        return new FineractRestToolExecutor(properties.fineract().baseUrl(), properties.fineract().apiPath());
    }

    @Bean
    FileActionAudit actionAudit(@Value("${MCP_CREATE_CLIENT_AUDIT_PATH:./data/create-client-audit.jsonl}") String path) {
        return new FileActionAudit(java.nio.file.Path.of(path));
    }

    @Bean
    ApprovalStore approvalStore(GatewayProperties properties, FileActionAudit audit) {
        return new ApprovalStore(Duration.ofSeconds(properties.approval().ttlSeconds()), audit);
    }

    @Bean
    ConversationStore conversationStore() {
        return new ConversationStore();
    }

    private static boolean isMock(GatewayProperties.Llm llm) {
        return llm.provider() == null || llm.provider().isBlank() || "mock".equalsIgnoreCase(llm.provider());
    }

    @Bean
    TurnLog turnLog(GatewayProperties properties) {
        GatewayProperties.Llm llm = properties.llm();
        log.info("Copilot turns are filed in the Fineract datatable {}", properties.history().datatable());
        // The scripted stand-in is not the configured model, so the record must not claim it was.
        return new FineractTurnLog(properties.fineract().baseUrl(), properties.fineract().apiPath(),
                properties.history().datatable(), isMock(llm) ? null : llm.model(),
                isMock(llm) ? "mock" : llm.provider());
    }

    @Bean
    AgentLoop agentLoop(LlmClient llm, ToolManifest manifest, ToolExecutor executor, ApprovalStore approvals,
            ConversationStore conversations, TurnLog turnLog) {
        return new AgentLoop(llm, manifest, executor, approvals, conversations, turnLog);
    }

    /** Same-philosophy-as-Fineract CORS: explicit origin allow-list, credentialed headers allowed. */
    @Bean
    CorsWebFilter corsWebFilter(GatewayProperties properties) {
        CorsConfiguration config = new CorsConfiguration();
        config.setAllowedOrigins(properties.cors().allowedOrigins());
        config.setAllowedMethods(List.of("GET", "POST", "OPTIONS"));
        config.setAllowedHeaders(List.of("Authorization", "Fineract-Platform-TenantId", "X-Correlation-Id",
                "Content-Type", "Accept", "X-MCP-Session-Id"));
        config.setMaxAge(3600L);
        UrlBasedCorsConfigurationSource source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration("/copilot/**", config);
        return new CorsWebFilter(source);
    }
}
