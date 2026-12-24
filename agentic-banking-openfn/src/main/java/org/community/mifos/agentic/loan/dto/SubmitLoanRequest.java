/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.dto;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

public class SubmitLoanRequest {

    @NotBlank
    @Size(max = 128)
    private String applicantId;

    @NotBlank
    @Size(max = 200)
    private String fullName;

    @Size(max = 254)
    private String email;

    @Size(max = 32)
    private String phone;

    @NotNull
    @Min(1000)
    @DecimalMax("100000000")
    private BigDecimal requestedAmount;

    @Min(1)
    @Max(360)
    private Integer termMonths = 12;

    @Size(max = 500)
    private String purpose;

    @Size(max = 5)
    private List<@NotBlank @Size(max = 512) String> documentPaths;

    private Map<String, Object> metadata;

    public String getApplicantId() { return applicantId; }
    public void setApplicantId(String applicantId) { this.applicantId = applicantId; }

    public String getFullName() { return fullName; }
    public void setFullName(String fullName) { this.fullName = fullName; }

    public String getEmail() { return email; }
    public void setEmail(String email) { this.email = email; }

    public String getPhone() { return phone; }
    public void setPhone(String phone) { this.phone = phone; }

    public BigDecimal getRequestedAmount() { return requestedAmount; }
    public void setRequestedAmount(BigDecimal requestedAmount) { this.requestedAmount = requestedAmount; }

    public Integer getTermMonths() { return termMonths; }
    public void setTermMonths(Integer termMonths) { this.termMonths = termMonths; }

    public String getPurpose() { return purpose; }
    public void setPurpose(String purpose) { this.purpose = purpose; }

    public List<String> getDocumentPaths() { return documentPaths; }
    public void setDocumentPaths(List<String> documentPaths) { this.documentPaths = documentPaths; }

    public Map<String, Object> getMetadata() { return metadata; }
    public void setMetadata(Map<String, Object> metadata) { this.metadata = metadata; }
}
