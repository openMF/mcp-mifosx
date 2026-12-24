/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.community.mifos.agentic.loan.config.DocumentSecurityProperties;
import org.community.mifos.agentic.loan.document.DocumentImages;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class DocumentImagesTest {

    private static final byte[] PNG_SIGNATURE = {(byte) 0x89, 'P', 'N', 'G'};

    private static DocumentSecurityProperties policyFor(Path baseDir) {
        DocumentSecurityProperties p = new DocumentSecurityProperties();
        p.setAllowedBaseDir(baseDir == null ? "" : baseDir.toString());
        return p;
    }

    private static byte[] minimalPngHeader(int width, int height) {
        ByteBuffer buf = ByteBuffer.allocate(24);
        buf.put(new byte[] {(byte) 0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'});
        buf.putInt(13); // IHDR length
        buf.put(new byte[] {'I', 'H', 'D', 'R'});
        buf.putInt(width);
        buf.putInt(height);
        return buf.array();
    }

    @Test
    void rendersFirstPdfPageToPngAndTagsCurp(@TempDir Path dir) throws Exception {
        Path pdf = dir.resolve("curp_TEST.pdf");
        try (PDDocument doc = new PDDocument()) {
            doc.addPage(new PDPage());
            doc.save(pdf.toFile());
        }

        List<Map<String, Object>> docs = DocumentImages.prepare(
                List.of(pdf.toString()), 72f, policyFor(dir));

        assertEquals(1, docs.size());
        assertEquals("CURP", docs.get(0).get("docType"));
        assertEquals("application/pdf", docs.get(0).get("mediaType"));
        assertEquals("curp_TEST.pdf", docs.get(0).get("name"));
        assertNotNull(docs.get(0).get("sha256"));
        assertFalse(docs.get(0).containsKey("path"));
        byte[] image = Base64.getDecoder().decode((String) docs.get(0).get("imageBase64"));
        assertArrayEquals(PNG_SIGNATURE, Arrays.copyOf(image, 4));
    }

    @Test
    void deniesLocalReadsByDefaultWhenAllowedBaseDirUnset(@TempDir Path dir) throws Exception {
        Path pdf = dir.resolve("curp_TEST.pdf");
        try (PDDocument doc = new PDDocument()) {
            doc.addPage(new PDPage());
            doc.save(pdf.toFile());
        }

        List<Map<String, Object>> docs = DocumentImages.prepare(
                List.of(pdf.toString()), 72f, new DocumentSecurityProperties());

        assertEquals(1, docs.size());
        assertEquals("local_path_reads_disabled", docs.get(0).get("error"));
        assertNull(docs.get(0).get("imageBase64"));
    }

    @Test
    void blocksPathTraversalAndSymlinkEscape(@TempDir Path root) throws Exception {
        Path sandbox = Files.createDirectory(root.resolve("uploads"));
        Path secretOutside = root.resolve("secret.png");
        Files.write(secretOutside, minimalPngHeader(100, 100));

        Path symlinkInside = sandbox.resolve("link.png");
        Files.createSymbolicLink(symlinkInside, secretOutside);

        List<Map<String, Object>> docs = DocumentImages.prepare(
                List.of("../secret.png", secretOutside.toString(), symlinkInside.toString()),
                72f,
                policyFor(sandbox));

        assertEquals("path_traversal_blocked", docs.get(0).get("error"));
        assertEquals("path_traversal_blocked", docs.get(1).get("error"));
        assertEquals("symlink_not_allowed", docs.get(2).get("error"));
        for (Map<String, Object> d : docs) {
            assertNull(d.get("imageBase64"));
            assertFalse(String.valueOf(d.get("error")).contains(root.toString()));
        }
    }

    @Test
    void rejectsSpoofedExtensionAndImageBombHeader(@TempDir Path dir) throws Exception {
        Path fakePng = dir.resolve("spoofed.png");
        Files.writeString(fakePng, "not actually a png");

        Path bombPng = dir.resolve("bomb.png");
        Files.write(bombPng, minimalPngHeader(20_000, 20_000));

        List<Map<String, Object>> docs = DocumentImages.prepare(
                List.of(fakePng.toString(), bombPng.toString(), dir.resolve("missing.pdf").toString()),
                72f,
                policyFor(dir));

        assertEquals("unsupported_document_type", docs.get(0).get("error"));
        assertEquals("image_dimensions_exceeded", docs.get(1).get("error"));
        assertEquals("document_not_found", docs.get(2).get("error"));
    }

    @Test
    void rejectsPdfExceedingPageLimitAndAcceptsValidBytes() throws Exception {
        ByteArrayOutputStream manyPages = new ByteArrayOutputStream();
        try (PDDocument doc = new PDDocument()) {
            for (int i = 0; i < 11; i++) {
                doc.addPage(new PDPage());
            }
            doc.save(manyPages);
        }

        DocumentSecurityProperties policy = new DocumentSecurityProperties();
        IllegalArgumentException ex = assertThrows(
                IllegalArgumentException.class,
                () -> DocumentImages.prepareBytes("huge.pdf", manyPages.toByteArray(), 72f, policy));
        assertEquals("pdf_page_limit_exceeded", ex.getMessage());

        Map<String, Object> ok = DocumentImages.prepareBytes(
                "curp_alice.png", minimalPngHeader(640, 480), 72f, policy);
        assertEquals("CURP", ok.get("docType"));
        assertEquals("image/png", ok.get("mediaType"));
        assertTrue(String.valueOf(ok.get("sha256")).matches("^[0-9a-f]{64}$"));
    }
}
