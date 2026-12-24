/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>Inbound callbacks from OpenFn Lightning jobs (HTTP adaptor).
 * Verified over raw request bytes via HMAC-SHA256 + timestamp + replay protection
 * (see {@link CallbackSignatureVerifier}).
 */
package org.community.mifos.agentic.loan.controller;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.Map;
import java.util.function.Consumer;
import org.community.mifos.agentic.loan.security.CallbackSignatureVerifier;
import org.community.mifos.agentic.loan.service.LoanOrchestrationService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/openfn/callback")
public class OpenFnCallbackController {

    private static final Logger log = LoggerFactory.getLogger(OpenFnCallbackController.class);
    private static final TypeReference<Map<String, Object>> MAP_TYPE = new TypeReference<>() {};
    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();

    private final LoanOrchestrationService orchestration;
    private final CallbackSignatureVerifier signatureVerifier;

    public OpenFnCallbackController(
            LoanOrchestrationService orchestration,
            CallbackSignatureVerifier signatureVerifier) {
        this.orchestration = orchestration;
        this.signatureVerifier = signatureVerifier;
    }

    @PostMapping("/underwriting-complete")
    public ResponseEntity<Map<String, String>> underwritingComplete(
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_SIGNATURE, required = false) String signature,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_TIMESTAMP, required = false) String timestamp,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_NONCE, required = false) String nonce,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_LEGACY_SECRET, required = false) String legacySecret,
            @RequestBody byte[] rawBody) {
        return handleCallback(rawBody, signature, timestamp, nonce, legacySecret, body -> {
            log.info("OpenFn underwriting-complete callback: {}", body.get("workflowId"));
            orchestration.onUnderwritingComplete(body);
        });
    }

    @PostMapping("/fineract-complete")
    public ResponseEntity<Map<String, String>> fineractComplete(
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_SIGNATURE, required = false) String signature,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_TIMESTAMP, required = false) String timestamp,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_NONCE, required = false) String nonce,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_LEGACY_SECRET, required = false) String legacySecret,
            @RequestBody byte[] rawBody) {
        return handleCallback(rawBody, signature, timestamp, nonce, legacySecret, body -> {
            log.info("OpenFn fineract-complete callback: {}", body.get("workflowId"));
            orchestration.onFineractComplete(body);
        });
    }

    @PostMapping("/status")
    public ResponseEntity<Map<String, String>> statusUpdate(
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_SIGNATURE, required = false) String signature,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_TIMESTAMP, required = false) String timestamp,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_NONCE, required = false) String nonce,
            @RequestHeader(value = CallbackSignatureVerifier.HEADER_LEGACY_SECRET, required = false) String legacySecret,
            @RequestBody byte[] rawBody) {
        return handleCallback(rawBody, signature, timestamp, nonce, legacySecret, orchestration::onStatusUpdate);
    }

    private ResponseEntity<Map<String, String>> handleCallback(
            byte[] rawBody,
            String signature,
            String timestamp,
            String nonce,
            String legacySecret,
            Consumer<Map<String, Object>> handler) {
        CallbackSignatureVerifier.VerificationResult verification =
                signatureVerifier.verifyAndAcquire(rawBody, signature, timestamp, nonce, legacySecret);
        if (!verification.valid()) {
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED)
                    .body(Map.of("error", "invalid callback signature"));
        }
        Map<String, Object> body;
        try {
            body = OBJECT_MAPPER.readValue(rawBody, MAP_TYPE);
        } catch (IOException ex) {
            signatureVerifier.releaseReplay(verification.replayKey());
            return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                    .body(Map.of("error", "invalid JSON payload"));
        }
        try {
            handler.accept(body);
            return ResponseEntity.ok(Map.of("status", "accepted"));
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.status(HttpStatus.NOT_FOUND)
                    .body(Map.of("error", ex.getMessage()));
        } catch (RuntimeException ex) {
            signatureVerifier.releaseReplay(verification.replayKey());
            throw ex;
        }
    }
}
