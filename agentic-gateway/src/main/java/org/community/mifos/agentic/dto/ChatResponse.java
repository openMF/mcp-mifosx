package org.community.mifos.agentic.dto;

import com.fasterxml.jackson.annotation.JsonInclude;

/**
 * Typed response payload for {@code POST /api/hermes/chat}.
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record ChatResponse(String reply, String conversationId) {}
