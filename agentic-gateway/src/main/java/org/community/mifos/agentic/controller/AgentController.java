package org.community.mifos.agentic.controller;

import jakarta.validation.Valid;
import org.community.mifos.agentic.dto.ChatRequest;
import org.community.mifos.agentic.dto.ChatResponse;
import org.community.mifos.agentic.service.AgentService;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Flux;

@RestController
@RequestMapping("/api/hermes")
public class AgentController {

    private final AgentService hermesService;

    public AgentController(AgentService hermesService) {
        this.hermesService = hermesService;
    }

    @PostMapping("/chat")
    public ChatResponse chat(@Valid @RequestBody ChatRequest request) {
        String reply = hermesService.chat(request.message());
        return new ChatResponse(reply, request.conversationId());
    }

    @PostMapping(value = "/chat/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public Flux<String> chatStream(@Valid @RequestBody ChatRequest request) {
        return hermesService.chatStream(request.message());
    }
}
