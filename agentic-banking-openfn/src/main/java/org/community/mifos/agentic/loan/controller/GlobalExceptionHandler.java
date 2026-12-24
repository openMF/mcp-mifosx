/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.controller;

import java.net.URI;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.multipart.support.MissingServletRequestPartException;

/**
 * Global RFC 9457 {@link ProblemDetail} error sanitizer. Ensures stack traces,
 * filesystem paths, class names, and internal hostnames never leak in HTTP responses.
 */
@RestControllerAdvice
public class GlobalExceptionHandler {

    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    private static final Set<String> SAFE_DOCUMENT_ERRORS = Set.of(
            "empty_document",
            "document_too_large",
            "unsupported_document_type",
            "malformed_image_header",
            "image_dimensions_exceeded",
            "empty_pdf",
            "pdf_page_limit_exceeded",
            "document_unreadable");

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ProblemDetail handleValidation(MethodArgumentNotValidException ex) {
        ProblemDetail pd = ProblemDetail.forStatusAndDetail(
                HttpStatus.BAD_REQUEST, "Request validation failed");
        pd.setType(URI.create("urn:mifos:error:validation-failed"));
        pd.setTitle("Validation Failed");
        List<Map<String, String>> errors = ex.getBindingResult().getFieldErrors().stream()
                .map(fe -> Map.of(
                        "field", fe.getField(),
                        "message", fe.getDefaultMessage() == null ? "invalid value" : fe.getDefaultMessage()))
                .toList();
        pd.setProperty("errors", errors);
        pd.setProperty("timestamp", Instant.now().toString());
        return pd;
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MissingServletRequestPartException.class})
    public ProblemDetail handleMalformedRequest(Exception ex) {
        ProblemDetail pd = ProblemDetail.forStatusAndDetail(
                HttpStatus.BAD_REQUEST, "Malformed or incomplete request payload");
        pd.setType(URI.create("urn:mifos:error:malformed-request"));
        pd.setTitle("Bad Request");
        pd.setProperty("timestamp", Instant.now().toString());
        return pd;
    }

    @ExceptionHandler(MaxUploadSizeExceededException.class)
    public ProblemDetail handleUploadTooLarge(MaxUploadSizeExceededException ex) {
        ProblemDetail pd = ProblemDetail.forStatusAndDetail(
                HttpStatus.PAYLOAD_TOO_LARGE, "Uploaded document exceeds maximum allowed size");
        pd.setType(URI.create("urn:mifos:error:document-too-large"));
        pd.setTitle("Payload Too Large");
        pd.setProperty("code", "document_too_large");
        pd.setProperty("timestamp", Instant.now().toString());
        return pd;
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public ProblemDetail handleIllegalArgument(IllegalArgumentException ex) {
        String msg = ex.getMessage();
        if (msg != null && SAFE_DOCUMENT_ERRORS.contains(msg)) {
            HttpStatus status = "document_too_large".equals(msg)
                    ? HttpStatus.PAYLOAD_TOO_LARGE
                    : HttpStatus.BAD_REQUEST;
            ProblemDetail pd = ProblemDetail.forStatusAndDetail(status, "Document rejected: " + msg);
            pd.setType(URI.create("urn:mifos:error:document-rejected"));
            pd.setTitle(status.getReasonPhrase());
            pd.setProperty("code", msg);
            pd.setProperty("timestamp", Instant.now().toString());
            return pd;
        }
        if (msg != null && msg.startsWith("Unknown workflow")) {
            ProblemDetail pd = ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, "Workflow not found");
            pd.setType(URI.create("urn:mifos:error:not-found"));
            pd.setTitle("Not Found");
            pd.setProperty("timestamp", Instant.now().toString());
            return pd;
        }
        ProblemDetail pd = ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "Invalid request parameter");
        pd.setType(URI.create("urn:mifos:error:invalid-argument"));
        pd.setTitle("Bad Request");
        pd.setProperty("timestamp", Instant.now().toString());
        return pd;
    }

    @ExceptionHandler(Exception.class)
    public ProblemDetail handleUnexpected(Exception ex) {
        log.error("Unhandled gateway exception: {}", ex.getClass().getSimpleName(), ex);
        ProblemDetail pd = ProblemDetail.forStatusAndDetail(
                HttpStatus.INTERNAL_SERVER_ERROR, "An internal error occurred");
        pd.setType(URI.create("urn:mifos:error:internal"));
        pd.setTitle("Internal Server Error");
        pd.setProperty("timestamp", Instant.now().toString());
        return pd;
    }
}
