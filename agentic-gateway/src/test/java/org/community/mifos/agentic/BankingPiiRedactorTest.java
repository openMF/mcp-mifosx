package org.community.mifos.agentic;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.community.mifos.agentic.guardrail.BankingPiiRedactor;
import org.junit.jupiter.api.Test;

class BankingPiiRedactorTest {

    @Test
    void redactsBankingPiiAndCredentials() {
        String input = "Client CURP LOPA800101MDFRRN09, email ana@example.com, phone +52 55 1234-5678, "
                + "card 4111-1111-1111-1111 was used, IBAN DE89370400440532013000, "
                + "auth Bearer eyJhbGciOiJIUzI1NiJ9.abc and Basic bWlmb3M6cGFzc3dvcmQ=";

        var result = BankingPiiRedactor.redact(input);
        String out = result.redactedText();

        assertFalse(out.contains("LOPA800101MDFRRN09"));
        assertFalse(out.contains("ana@example.com"));
        assertFalse(out.contains("1234-5678"));
        assertFalse(out.contains("4111-1111-1111-1111"));
        assertFalse(out.contains("DE89370400440532013000"));
        assertFalse(out.contains("eyJhbGciOiJIUzI1NiJ9"));
        assertFalse(out.contains("bWlmb3M6cGFzc3dvcmQ="));

        assertTrue(out.contains("[CURP_1]"));
        assertTrue(out.contains("[EMAIL_1]"));
        assertTrue(out.contains("[PHONE_1]"));
        // Trailing space after card number must remain preserved
        assertTrue(out.contains("card [CARD_1] was used"));
        assertTrue(out.contains("[IBAN_1]"));
        assertTrue(out.contains("[SECRET_REDACTED]"));
        assertEquals(7, result.totalRedactions());
    }

    @Test
    void followingAmountDoesNotSuppressValidGroupedPan() {
        String input = "Charge 4111 1111 1111 1111 500 MXN today";
        var result = BankingPiiRedactor.redact(input);

        assertEquals("Charge [CARD_1] 500 MXN today", result.redactedText());
        assertEquals(1, result.totalRedactions());
    }

    @Test
    void doesNotFalsePositiveOrMatchSubstringsOfInvalidContiguousReferenceNumbers() {
        // 4111111111111112 fails Luhn; 94111111111111119 embeds a valid 16-digit PAN inside an invalid 17-digit ref
        String input = "Check refs 4111111111111112 and 94111111111111119 for office 1";
        var result = BankingPiiRedactor.redact(input);

        assertEquals(input, result.redactedText());
        assertEquals(0, result.totalRedactions());
    }

    @Test
    void redactsLongLocalPartEmailsAndRunsInLinearTimeOnPathologicalInput() {
        String longEmail = "a".repeat(80) + "@example.com";
        var longResult = BankingPiiRedactor.redact("Contact " + longEmail + ".");
        assertEquals("Contact [EMAIL_1].", longResult.redactedText());

        // Pathological 100k-char input without '@' must complete in linear time (< 250ms)
        String adversarial = "a.".repeat(50_000);
        long startNs = System.nanoTime();
        var advResult = BankingPiiRedactor.redact(adversarial);
        long elapsedMs = (System.nanoTime() - startNs) / 1_000_000;

        assertEquals(0, advResult.totalRedactions());
        assertTrue(elapsedMs < 250, "Expected linear-time email scan (<250ms), took " + elapsedMs + "ms");
    }
}
