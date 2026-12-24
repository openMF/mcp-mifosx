/**
 * Copyright since 2026 Mifos Initiative
 */
package org.community.mifos.agentic.loan.document;

import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

/**
 * Zero-trust byte-level media sniffer and pre-decode image-bomb guard.
 *
 * <p>Inspects raw magic bytes and image header dimensions directly from the byte
 * stream without trusting filenames, extensions, or HTTP {@code Content-Type} headers,
 * and before any full pixel decompression takes place.
 */
public final class DocumentSniffer {

    private static final byte[] PDF_MAGIC = {'%', 'P', 'D', 'F', '-'};
    private static final byte[] PNG_MAGIC = {
            (byte) 0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'
    };

    private DocumentSniffer() {}

    /** Sealed representation of verified, supported document media formats. */
    public sealed interface DetectedMedia permits DetectedMedia.Pdf, DetectedMedia.Png, DetectedMedia.Jpeg {
        String mediaType();

        record Pdf() implements DetectedMedia {
            @Override public String mediaType() { return "application/pdf"; }
        }

        record Png(int width, int height) implements DetectedMedia {
            @Override public String mediaType() { return "image/png"; }
        }

        record Jpeg(int width, int height) implements DetectedMedia {
            @Override public String mediaType() { return "image/jpeg"; }
        }
    }

    /**
     * Inspects raw bytes and returns the verified {@link DetectedMedia}, enforcing
     * image dimension and total pixel bounds on PNG/JPEG headers before decoding.
     *
     * @throws IllegalArgumentException if bytes are empty, unrecognized, malformed,
     *         or exceed dimension/pixel bounds
     */
    public static DetectedMedia inspect(byte[] bytes, int maxDimension, long maxPixels) {
        if (bytes == null || bytes.length < 8) {
            throw new IllegalArgumentException("unsupported_document_type");
        }
        if (startsWith(bytes, PDF_MAGIC)) {
            return new DetectedMedia.Pdf();
        }
        if (startsWith(bytes, PNG_MAGIC)) {
            int[] dims = readPngDimensions(bytes);
            validateDimensions(dims[0], dims[1], maxDimension, maxPixels);
            return new DetectedMedia.Png(dims[0], dims[1]);
        }
        if (bytes.length >= 3
                && (bytes[0] & 0xFF) == 0xFF
                && (bytes[1] & 0xFF) == 0xD8
                && (bytes[2] & 0xFF) == 0xFF) {
            int[] dims = readJpegDimensions(bytes);
            validateDimensions(dims[0], dims[1], maxDimension, maxPixels);
            return new DetectedMedia.Jpeg(dims[0], dims[1]);
        }
        throw new IllegalArgumentException("unsupported_document_type");
    }

    public static String sha256Hex(byte[] bytes) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(bytes);
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    private static boolean startsWith(byte[] data, byte[] prefix) {
        if (data.length < prefix.length) {
            return false;
        }
        for (int i = 0; i < prefix.length; i++) {
            if (data[i] != prefix[i]) {
                return false;
            }
        }
        return true;
    }

    /** Parses PNG IHDR chunk width (bytes 16..19) and height (bytes 20..23). */
    private static int[] readPngDimensions(byte[] bytes) {
        if (bytes.length < 24
                || bytes[12] != 'I' || bytes[13] != 'H' || bytes[14] != 'D' || bytes[15] != 'R') {
            throw new IllegalArgumentException("malformed_image_header");
        }
        ByteBuffer buf = ByteBuffer.wrap(bytes, 16, 8);
        return new int[] { buf.getInt(), buf.getInt() };
    }

    /** Scans JPEG segments for a Start-Of-Frame (SOF) marker to extract width and height. */
    private static int[] readJpegDimensions(byte[] bytes) {
        int pos = 2;
        while (pos + 4 < bytes.length) {
            if ((bytes[pos] & 0xFF) != 0xFF) {
                throw new IllegalArgumentException("malformed_image_header");
            }
            while (pos < bytes.length && (bytes[pos] & 0xFF) == 0xFF) {
                pos++;
            }
            if (pos >= bytes.length) {
                break;
            }
            int marker = bytes[pos++] & 0xFF;
            // Standalone markers without length
            if (marker == 0xD8 || marker == 0xD9 || marker == 0x01 || (marker >= 0xD0 && marker <= 0xD7)) {
                continue;
            }
            if (pos + 2 > bytes.length) {
                break;
            }
            int length = ((bytes[pos] & 0xFF) << 8) | (bytes[pos + 1] & 0xFF);
            if (length < 2 || pos + length > bytes.length) {
                throw new IllegalArgumentException("malformed_image_header");
            }
            // SOF0..SOF3, SOF5..SOF7, SOF9..SOF11, SOF13..SOF15
            if (isSofMarker(marker)) {
                if (length < 7) {
                    throw new IllegalArgumentException("malformed_image_header");
                }
                int height = ((bytes[pos + 3] & 0xFF) << 8) | (bytes[pos + 4] & 0xFF);
                int width = ((bytes[pos + 5] & 0xFF) << 8) | (bytes[pos + 6] & 0xFF);
                return new int[] { width, height };
            }
            pos += length;
        }
        throw new IllegalArgumentException("malformed_image_header");
    }

    private static boolean isSofMarker(int m) {
        return (m >= 0xC0 && m <= 0xC3)
                || (m >= 0xC5 && m <= 0xC7)
                || (m >= 0xC9 && m <= 0xCB)
                || (m >= 0xCD && m <= 0xCF);
    }

    private static void validateDimensions(int width, int height, int maxDimension, long maxPixels) {
        if (width <= 0 || height <= 0
                || width > maxDimension || height > maxDimension
                || (long) width * (long) height > maxPixels) {
            throw new IllegalArgumentException("image_dimensions_exceeded");
        }
    }
}
