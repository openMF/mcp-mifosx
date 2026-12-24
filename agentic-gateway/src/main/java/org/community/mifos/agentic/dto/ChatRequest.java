package org.community.mifos.agentic.dto;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/**
 * Validated request payload for {@code POST /api/hermes/chat} and {@code /chat/stream}.
 */
public record ChatRequest(
        @NotBlank(message = "message must not be blank")
        @Size(max = 8000, message = "message must not exceed 8000 characters")
        String message,

        @Pattern(
                regexp = "^[a-zA-Z0-9_-]{1,64}$",
                message = "conversationId must be 1-64 alphanumeric, underscore, or hyphen characters")
        String conversationId
) {
    /**
     * Rejects ASCII control characters (except tab, CR, LF) to prevent log/protocol injection.
     */
    @AssertTrue(message = "message must not contain control characters")
    public boolean isControlCharacterFree() {
        if (message == null) {
            return true;
        }
        for (int i = 0; i < message.length(); i++) {
            char c = message.charAt(i);
            if (c < 0x20 && c != '\n' && c != '\r' && c != '\t') {
                return false;
            }
            if (c == 0x7F) {
                return false;
            }
        }
        return true;
    }
}
