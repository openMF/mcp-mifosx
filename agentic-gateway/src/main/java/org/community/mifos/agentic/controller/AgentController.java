package org.community.mifos.agentic.controller;

import java.security.Principal;
import java.util.LinkedHashMap;
import java.util.Map;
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
    public Map<String, String> chat(
            @RequestBody Map<String, String> body,
            Principal principal) {
        String message = body.getOrDefault("message", "");
        String conversationId = body.get("conversationId");
        String verifiedCaller = verifiedPrincipalName(principal);

        // Stateful conversation memory requires a verified Principal; unauthenticated
        // requests always run statelessly so callers can never share or spoof history.
        boolean stateful = verifiedCaller != null && conversationId != null && !conversationId.isBlank();
        String reply = stateful
                ? hermesService.chatWithHistory(message, verifiedCaller, conversationId)
                : hermesService.chat(message);

        Map<String, String> response = new LinkedHashMap<>();
        response.put("reply", reply == null ? "" : reply);
        if (stateful) {
            response.put("conversationId", conversationId);
        }
        return response;
    }

    @PostMapping(value = "/chat/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public Flux<String> chatStream(
            @RequestBody Map<String, String> body,
            Principal principal) {
        String message = body.getOrDefault("message", "");
        String conversationId = body.get("conversationId");
        String verifiedCaller = verifiedPrincipalName(principal);
        return hermesService.chatStream(message, verifiedCaller, conversationId);
    }

    private static String verifiedPrincipalName(Principal principal) {
        if (principal != null && principal.getName() != null && !principal.getName().isBlank()) {
            return principal.getName().trim();
        }
        return null;
    }
}
