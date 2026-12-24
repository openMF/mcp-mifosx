/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>Public REST surface – intentionally identical to the Temporal-based
 * agentic-banking-temporal API so clients can switch orchestrators without change.
 */
package org.community.mifos.agentic.loan.controller;

import java.io.IOException;
import java.util.Map;
import jakarta.validation.Valid;
import org.community.mifos.agentic.loan.dto.DocumentsRequest;
import org.community.mifos.agentic.loan.dto.HumanReviewRequest;
import org.community.mifos.agentic.loan.dto.SubmitLoanRequest;
import org.community.mifos.agentic.loan.model.LoanDecision;
import org.community.mifos.agentic.loan.service.LoanOrchestrationService;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

@RestController
@RequestMapping("/api/loans")
public class LoanController {

    private final LoanOrchestrationService orchestration;

    public LoanController(LoanOrchestrationService orchestration) {
        this.orchestration = orchestration;
    }

    @PostMapping("/submit")
    public ResponseEntity<Map<String, Object>> submit(@Valid @RequestBody SubmitLoanRequest req) {
        Map<String, Object> body = orchestration.submit(req);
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
            @Valid @RequestBody HumanReviewRequest req) {
        try {
            return ResponseEntity.ok(orchestration.humanReview(workflowId, req));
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
            @Valid @RequestBody DocumentsRequest body) {
        try {
            orchestration.documentsUploaded(workflowId, body.paths());
            return ResponseEntity.ok(Map.of("status", "documents recorded"));
        } catch (IllegalArgumentException ex) {
            return ResponseEntity.notFound().build();
        }
    }

    @PostMapping(value = "/{workflowId}/documents/upload", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public ResponseEntity<Map<String, Object>> uploadDocument(
            @PathVariable String workflowId,
            @RequestParam("file") MultipartFile file) throws IOException {
        if (file == null || file.isEmpty()) {
            throw new IllegalArgumentException("empty_document");
        }
        try {
            Map<String, Object> result = orchestration.uploadDocumentBytes(
                    workflowId, file.getOriginalFilename(), file.getBytes());
            return ResponseEntity.ok(result);
        } catch (IllegalStateException ex) {
            return ResponseEntity.status(HttpStatus.CONFLICT).body(Map.of(
                    "workflowId", workflowId,
                    "error", ex.getMessage()
            ));
        }
    }
}
