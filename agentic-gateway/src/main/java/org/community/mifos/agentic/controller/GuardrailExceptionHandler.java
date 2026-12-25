package org.community.mifos.agentic.controller;

import java.util.Map;
import org.community.mifos.agentic.guardrail.GuardrailViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
public class GuardrailExceptionHandler {

    @ExceptionHandler(GuardrailViolationException.class)
    public ResponseEntity<Map<String, String>> handleGuardrailViolation(GuardrailViolationException ex) {
        return ResponseEntity.status(HttpStatus.UNPROCESSABLE_CONTENT).body(Map.of(
                "error", "guardrail_violation",
                "ruleId", ex.getRuleId(),
                "category", ex.getCategory()
        ));
    }
}
