/**
 * Copyright since 2026 Mifos Initiative
 *
 * <p>Zero-trust document preparation for the OpenFn vision job.
 *
 * <p>Enforces canonicalized base-directory containment (rejecting path traversal
 * and symlinks), file size limits before reading, byte-level magic-byte sniffing,
 * pre-decode image/PDF pixel-bomb guards, SHA-256 content addressing, and sanitized
 * error reporting so internal filesystem paths never leak to callers or webhooks.
 */
package org.community.mifos.agentic.loan.document;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import javax.imageio.ImageIO;
import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.rendering.ImageType;
import org.apache.pdfbox.rendering.PDFRenderer;
import org.community.mifos.agentic.loan.config.DocumentSecurityProperties;
import org.community.mifos.agentic.loan.document.DocumentSniffer.DetectedMedia;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class DocumentImages {

    private static final Logger log = LoggerFactory.getLogger(DocumentImages.class);

    private DocumentImages() {}

    /**
     * Prepares local document paths using the supplied {@link DocumentSecurityProperties}.
     * Local reads are denied unless {@code policy.getAllowedBaseDir()} is configured to
     * an existing directory and each candidate resolves strictly inside it without symlinks.
     */
    public static List<Map<String, Object>> prepare(
            List<String> paths, float renderDpi, DocumentSecurityProperties policy) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (paths == null || paths.isEmpty()) {
            return out;
        }
        DocumentSecurityProperties effective = policy == null ? new DocumentSecurityProperties() : policy;
        int limit = Math.min(paths.size(), effective.getMaxFilesPerRequest());

        Path realBaseDir = resolveBaseDir(effective.getAllowedBaseDir());

        for (int i = 0; i < limit; i++) {
            String rawPath = paths.get(i);
            String safeName = sanitizeFilename(rawPath);
            Map<String, Object> doc = new LinkedHashMap<>();
            doc.put("name", safeName);
            doc.put("docType", inferDocType(safeName));

            if (realBaseDir == null) {
                log.warn("Rejected local document read (no allowedBaseDir configured)");
                doc.put("error", "local_path_reads_disabled");
                out.add(doc);
                continue;
            }

            try {
                Path safePath = resolveContainedFile(realBaseDir, rawPath);
                long size = Files.size(safePath);
                if (size <= 0 || size > effective.getMaxFileBytes()) {
                    throw new IllegalArgumentException("document_too_large");
                }
                byte[] bytes = Files.readAllBytes(safePath);
                populatePreparedDocument(doc, bytes, renderDpi, effective);
            } catch (DocumentSecurityException e) {
                log.warn("Rejected document {}: {}", safeName, e.getCode());
                doc.put("error", e.getCode());
            } catch (IllegalArgumentException e) {
                log.warn("Rejected document {}: {}", safeName, e.getMessage());
                doc.put("error", sanitizeErrorCode(e.getMessage()));
            } catch (Exception e) {
                log.warn("Could not prepare document {}: {}", safeName, e.getClass().getSimpleName());
                doc.put("error", "document_unreadable");
            }
            out.add(doc);
        }
        return out;
    }

    /**
     * Prepares a single uploaded document directly from raw bytes (zero filesystem access).
     *
     * @throws IllegalArgumentException with a safe error code if the file is invalid or exceeds bounds
     */
    public static Map<String, Object> prepareBytes(
            String originalFilename, byte[] bytes, float renderDpi, DocumentSecurityProperties policy) {
        DocumentSecurityProperties effective = policy == null ? new DocumentSecurityProperties() : policy;
        if (bytes == null || bytes.length == 0) {
            throw new IllegalArgumentException("empty_document");
        }
        if (bytes.length > effective.getMaxFileBytes()) {
            throw new IllegalArgumentException("document_too_large");
        }
        String safeName = sanitizeFilename(originalFilename);
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("name", safeName);
        doc.put("docType", inferDocType(safeName));
        try {
            populatePreparedDocument(doc, bytes, renderDpi, effective);
        } catch (IOException e) {
            throw new IllegalArgumentException("document_unreadable", e);
        }
        return doc;
    }

    private static void populatePreparedDocument(
            Map<String, Object> doc,
            byte[] bytes,
            float renderDpi,
            DocumentSecurityProperties policy) throws IOException {

        DetectedMedia media = DocumentSniffer.inspect(
                bytes, policy.getMaxImageDimension(), policy.getMaxImagePixels());

        byte[] outputImage = switch (media) {
            case DetectedMedia.Pdf ignored -> renderFirstPageToPng(bytes, renderDpi, policy);
            case DetectedMedia.Png ignored -> bytes;
            case DetectedMedia.Jpeg ignored -> bytes;
        };

        doc.put("mediaType", media.mediaType());
        doc.put("byteSize", bytes.length);
        doc.put("sha256", DocumentSniffer.sha256Hex(bytes));
        doc.put("imageBase64", Base64.getEncoder().encodeToString(outputImage));
    }

    private static Path resolveBaseDir(String configured) {
        if (configured == null || configured.isBlank()) {
            return null;
        }
        try {
            Path p = Path.of(configured);
            if (Files.isSymbolicLink(p) || !Files.isDirectory(p, LinkOption.NOFOLLOW_LINKS)) {
                return null;
            }
            return p.toRealPath(LinkOption.NOFOLLOW_LINKS);
        } catch (Exception e) {
            return null;
        }
    }

    private static Path resolveContainedFile(Path realBaseDir, String rawPath) throws IOException {
        if (rawPath == null || rawPath.isBlank() || rawPath.indexOf('\0') >= 0) {
            throw new DocumentSecurityException("path_not_allowed");
        }
        Path candidate = Path.of(rawPath);
        Path normalized = candidate.isAbsolute()
                ? candidate.normalize()
                : realBaseDir.resolve(candidate).normalize();

        if (!normalized.startsWith(realBaseDir)) {
            throw new DocumentSecurityException("path_traversal_blocked");
        }
        if (!Files.exists(normalized, LinkOption.NOFOLLOW_LINKS)) {
            throw new DocumentSecurityException("document_not_found");
        }
        // Reject symlinks anywhere along the relative subpath under realBaseDir
        Path cursor = realBaseDir;
        for (Path part : realBaseDir.relativize(normalized)) {
            cursor = cursor.resolve(part);
            if (Files.isSymbolicLink(cursor)) {
                throw new DocumentSecurityException("symlink_not_allowed");
            }
        }
        if (!Files.isRegularFile(normalized, LinkOption.NOFOLLOW_LINKS)) {
            throw new DocumentSecurityException("path_not_allowed");
        }
        Path realFile = normalized.toRealPath(LinkOption.NOFOLLOW_LINKS);
        if (!realFile.startsWith(realBaseDir)) {
            throw new DocumentSecurityException("path_traversal_blocked");
        }
        return realFile;
    }

    static String sanitizeFilename(String rawPath) {
        if (rawPath == null || rawPath.isBlank()) {
            return "document";
        }
        try {
            Path fileName = Path.of(rawPath.replace('\0', '_')).getFileName();
            if (fileName == null) {
                return "document";
            }
            String cleaned = fileName.toString().replaceAll("[^a-zA-Z0-9._-]", "_");
            return cleaned.isBlank() ? "document" : cleaned;
        } catch (Exception e) {
            return "document";
        }
    }

    static String inferDocType(String filename) {
        return filename.toLowerCase(Locale.ROOT).contains("curp") ? "CURP" : "GENERIC";
    }

    static byte[] renderFirstPageToPng(
            byte[] pdfBytes, float dpi, DocumentSecurityProperties policy) throws IOException {
        try (PDDocument document = Loader.loadPDF(pdfBytes)) {
            int pages = document.getNumberOfPages();
            if (pages == 0) {
                throw new IllegalArgumentException("empty_pdf");
            }
            if (pages > policy.getMaxPdfPages()) {
                throw new IllegalArgumentException("pdf_page_limit_exceeded");
            }
            PDRectangle mediaBox = document.getPage(0).getMediaBox();
            if (mediaBox != null) {
                double scale = dpi / 72.0;
                long estW = Math.round(mediaBox.getWidth() * scale);
                long estH = Math.round(mediaBox.getHeight() * scale);
                if (estW <= 0 || estH <= 0
                        || estW > policy.getMaxImageDimension()
                        || estH > policy.getMaxImageDimension()
                        || estW * estH > policy.getMaxImagePixels()) {
                    throw new IllegalArgumentException("image_dimensions_exceeded");
                }
            }
            BufferedImage image = new PDFRenderer(document).renderImageWithDPI(0, dpi, ImageType.RGB);
            ByteArrayOutputStream png = new ByteArrayOutputStream();
            ImageIO.write(image, "png", png);
            return png.toByteArray();
        }
    }

    private static String sanitizeErrorCode(String msg) {
        if (msg != null && msg.matches("^[a-z0-9_]{3,64}$")) {
            return msg;
        }
        return "document_unreadable";
    }

    private static final class DocumentSecurityException extends RuntimeException {
        private final String code;

        DocumentSecurityException(String code) {
            super(code);
            this.code = code;
        }

        String getCode() {
            return code;
        }
    }
}
