/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>Public REST surface – intentionally identical to the Temporal-based
 * agentic-banking-temporal API so clients can switch orchestrators without change.
 */
package org.community.mifos.agentic.loan.controller;

import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.community.mifos.agentic.loan.dto.HumanReviewRequest;
import org.community.mifos.agentic.loan.dto.SubmitLoanRequest;
import org.community.mifos.agentic.loan.model.LoanDecision;
import org.community.mifos.agentic.loan.service.IdempotencyService;
import org.community.mifos.agentic.loan.service.IdempotencyService.CachedResponse;
import org.community.mifos.agentic.loan.service.IdempotencyService.IdempotencyConflictException;
import org.community.mifos.agentic.loan.service.LoanOrchestrationService;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/loans")
public class LoanController {

    private final LoanOrchestrationService orchestration;
    private final IdempotencyService idempotencyService;

    public LoanController(
            LoanOrchestrationService orchestration,
            IdempotencyService idempotencyService) {
        this.orchestration = orchestration;
        this.idempotencyService = idempotencyService;
    }

    @PostMapping("/submit")
    public ResponseEntity<Map<String, Object>> submit(
            @RequestHeader(value = IdempotencyService.HEADER_NAME, required = false) String rawIdempotencyKey,
            @Valid @RequestBody SubmitLoanRequest req) {
        String key;
        try {
            key = idempotencyService.normalizeKey(rawIdempotencyKey);
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.badRequest().body(Map.of("error", ex.getMessage()));
        }

        String scope = "POST:/api/loans/submit";
        String reqHash = key != null ? idempotencyService.hashRequest(req) : null;
        if (key != null) {
            try {
                Optional<CachedResponse> cached = idempotencyService.findExisting(key, scope, reqHash);
                if (cached.isPresent()) {
                    return ResponseEntity.status(cached.get().httpStatus())
                            .header(IdempotencyService.REPLAYED_HEADER, "true")
                            .body(cached.get().body());
                }
            } catch (IdempotencyConflictException ex) {
                return ResponseEntity.status(HttpStatus.CONFLICT)
                        .body(Map.of("error", "idempotency_key_conflict", "message", ex.getMessage()));
            }
        }

        Map<String, Object> body = orchestration.submit(req);
        if (key != null) {
            idempotencyService.store(key, scope, reqHash, HttpStatus.ACCEPTED.value(), body);
        }
        return ResponseEntity.accepted().body(body);
    }

    @GetMapping("/{workflowId}/status")
    public ResponseEntity<Map<String, Object>> status(@PathVariable String workflowId) {
        try {
            return ResponseEntity.ok(orchestration.status(workflowId));
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        }
    }

    @GetMapping("/{workflowId}/summary")
    public ResponseEntity<LoanDecision> summary(@PathVariable String workflowId) {
        try {
            LoanDecision decision = orchestration.summary(workflowId);
            if (decision == null) {
                return ResponseEntity.notFound().build();
            }
            return ResponseEntity.ok(decision);
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        }
    }

    @PostMapping("/{workflowId}/review")
    public ResponseEntity<Map<String, Object>> review(
            @PathVariable String workflowId,
            @RequestHeader(value = IdempotencyService.HEADER_NAME, required = false) String rawIdempotencyKey,
            @Valid @RequestBody HumanReviewRequest req) {
        String key;
        try {
            key = idempotencyService.normalizeKey(rawIdempotencyKey);
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.badRequest().body(Map.of("error", ex.getMessage()));
        }

        String scope = "POST:/api/loans/" + workflowId + "/review";
        String reqHash = key != null ? idempotencyService.hashRequest(req) : null;
        if (key != null) {
            try {
                Optional<CachedResponse> cached = idempotencyService.findExisting(key, scope, reqHash);
                if (cached.isPresent()) {
                    return ResponseEntity.status(cached.get().httpStatus())
                            .header(IdempotencyService.REPLAYED_HEADER, "true")
                            .body(cached.get().body());
                }
            } catch (IdempotencyConflictException ex) {
                return ResponseEntity.status(HttpStatus.CONFLICT)
                        .body(Map.of("error", "idempotency_key_conflict", "message", ex.getMessage()));
            }
        }

        try {
            Map<String, Object> body = orchestration.humanReview(workflowId, req);
            if (key != null) {
                idempotencyService.store(key, scope, reqHash, HttpStatus.OK.value(), body);
            }
            return ResponseEntity.ok(body);
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        } catch (IllegalStateException ex) {
            return ResponseEntity.status(HttpStatus.CONFLICT).body(Map.of(
                    "workflowId", workflowId,
                    "error", ex.getMessage()
            ));
        }
    }

    @GetMapping("/{workflowId}/final")
    public ResponseEntity<LoanDecision> finalResult(@PathVariable String workflowId) {
        try {
            LoanDecision decision = orchestration.finalResult(workflowId);
            if (decision == null) {
                return ResponseEntity.notFound().build();
            }
            return ResponseEntity.ok(decision);
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        }
    }

    @PostMapping("/{workflowId}/documents")
    public ResponseEntity<Map<String, String>> documents(
            @PathVariable String workflowId,
            @RequestBody Map<String, Object> body) {
        try {
            @SuppressWarnings("unchecked")
            List<String> paths = (List<String>) body.get("paths");
            orchestration.documentsUploaded(workflowId, paths);
            return ResponseEntity.ok(Map.of("status", "documents recorded"));
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        }
    }
}
