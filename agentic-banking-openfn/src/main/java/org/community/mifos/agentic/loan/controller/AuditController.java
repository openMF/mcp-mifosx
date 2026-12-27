/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.controller;

import java.util.List;
import org.community.mifos.agentic.loan.service.TamperEvidentAuditService;
import org.community.mifos.agentic.loan.service.TamperEvidentAuditService.AuditEvent;
import org.community.mifos.agentic.loan.service.TamperEvidentAuditService.AuditVerificationResult;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Exposes hash-chain integrity verification and per-workflow non-PII audit history.
 */
@RestController
@RequestMapping("/api/audit")
public class AuditController {

    private final TamperEvidentAuditService auditService;

    public AuditController(TamperEvidentAuditService auditService) {
        this.auditService = auditService;
    }

    @GetMapping("/verify")
    public ResponseEntity<AuditVerificationResult> verify() {
        AuditVerificationResult result = auditService.verifyChain();
        return result.valid()
                ? ResponseEntity.ok(result)
                : ResponseEntity.status(HttpStatus.CONFLICT).body(result);
    }

    @GetMapping("/workflows/{workflowId}")
    public List<AuditEvent> workflowEvents(@PathVariable String workflowId) {
        return auditService.listByWorkflow(workflowId);
    }
}
