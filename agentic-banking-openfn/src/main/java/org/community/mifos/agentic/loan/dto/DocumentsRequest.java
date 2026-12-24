/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import java.util.List;

/**
 * Typed request for attaching document path references to an existing loan case.
 */
public record DocumentsRequest(
        @NotEmpty(message = "at least one document path is required")
        @Size(max = 5, message = "at most 5 document paths may be attached per request")
        List<@NotBlank @Size(max = 512) String> paths
) {}
