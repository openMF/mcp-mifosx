/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy
 * of the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
 */
package org.community.mifos.agentic.loan.agent;

import org.community.mifos.agentic.loan.document.CurpDocument;
import org.junit.jupiter.api.Test;
import org.springframework.web.reactive.function.client.WebClient;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * How the vision model's answer decides the CURP's civil registry certification.
 * Runs offline: only the answer's text is read, no model is called.
 */
class CurpDocumentAgentTest {

    // The model's answer may quote both phrases back from the prompt
    private static final String BOTH_PHRASES =
            "The prompt asks for \"CURP Certificada\" and \"verificada con el Registro Civil\".";

    private final CurpDocumentAgent agent =
            new CurpDocumentAgent(WebClient.builder(), "http://localhost:11434", "test-model", 30, 120f);

    private boolean certified(String visionRaw) {
        CurpDocument doc = new CurpDocument();
        agent.mergeExtraction(doc, visionRaw);
        return doc.isCivilRegistryVerified();
    }

    @Test
    void theModelsFalseStandsWhenItsAnswerQuotesBothPhrases() {
        assertFalse(certified("{\"curpClave\": \"ROMV800101HDFMRC09\", \"civilRegistryVerified\": false}\n"
                + BOTH_PHRASES));
    }

    @Test
    void theModelsTrueStands() {
        assertTrue(certified("{\"curpClave\": \"ROMV800101HDFMRC09\", \"civilRegistryVerified\": true}"));
    }

    @Test
    void withoutAnAnswerBothPhrasesCertify() {
        assertTrue(certified("{\"curpClave\": \"ROMV800101HDFMRC09\"}\n"
                + "CURP Certificada: verificada con el Registro Civil"));
    }

    @Test
    void withoutAnAnswerOnePhraseDoesNotCertify() {
        assertFalse(certified("{\"curpClave\": \"ROMV800101HDFMRC09\"}\nCURP Certificada"));
    }

    @Test
    void aNullAnswerIsNoAnswer() {
        assertTrue(certified("{\"curpClave\": \"ROMV800101HDFMRC09\", \"civilRegistryVerified\": null}\n"
                + "CURP Certificada: verificada con el Registro Civil"));
    }
}
