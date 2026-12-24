/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.config;

import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/**
 * Zero-trust document ingestion limits and filesystem containment settings
 * ({@code gateway.documents.*}).
 *
 * <p>When {@code allowedBaseDir} is blank (the default), local filesystem path
 * reads are denied; callers must either upload documents via multipart HTTP or
 * an operator must explicitly configure a dedicated sandboxed directory.
 */
@ConfigurationProperties(prefix = "gateway.documents")
@Validated
public class DocumentSecurityProperties {

    private String allowedBaseDir = "";

    @Min(1024)
    private long maxFileBytes = 5L * 1024 * 1024; // 5 MiB

    @Min(1)
    private int maxFilesPerRequest = 5;

    @Min(1)
    private int maxPdfPages = 10;

    @Min(1024)
    private long maxImagePixels = 16_777_216L; // 16 MP

    @Min(64)
    private int maxImageDimension = 8192;

    public String getAllowedBaseDir() { return allowedBaseDir; }
    public void setAllowedBaseDir(String allowedBaseDir) {
        this.allowedBaseDir = allowedBaseDir == null ? "" : allowedBaseDir.trim();
    }

    public long getMaxFileBytes() { return maxFileBytes; }
    public void setMaxFileBytes(long maxFileBytes) { this.maxFileBytes = maxFileBytes; }

    public int getMaxFilesPerRequest() { return maxFilesPerRequest; }
    public void setMaxFilesPerRequest(int maxFilesPerRequest) { this.maxFilesPerRequest = maxFilesPerRequest; }

    public int getMaxPdfPages() { return maxPdfPages; }
    public void setMaxPdfPages(int maxPdfPages) { this.maxPdfPages = maxPdfPages; }

    public long getMaxImagePixels() { return maxImagePixels; }
    public void setMaxImagePixels(long maxImagePixels) { this.maxImagePixels = maxImagePixels; }

    public int getMaxImageDimension() { return maxImageDimension; }
    public void setMaxImageDimension(int maxImageDimension) { this.maxImageDimension = maxImageDimension; }
}
