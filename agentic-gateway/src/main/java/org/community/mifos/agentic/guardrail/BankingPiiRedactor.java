package org.community.mifos.agentic.guardrail;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic, self-hosted banking PII detector and tokenizer.
 *
 * <p>Replaces sensitive values with typed per-request placeholders
 * ({@code [CURP_1]}, {@code [CARD_1]}, {@code [IBAN_1]}, {@code [EMAIL_1]},
 * {@code [PHONE_1]}, {@code [SECRET_REDACTED]}) before prompts reach external LLMs
 * or {@code ChatMemory}. Payment card candidates require a valid Luhn checksum to
 * avoid false positives on ordinary loan/account IDs.
 */
public final class BankingPiiRedactor {

    private static final Pattern AUTH_SECRET = Pattern.compile(
            "(?i)\\b(Bearer|Basic)\\s++[A-Za-z0-9._~+/=-]{8,}+");

    private static final Pattern CURP = Pattern.compile(
            "\\b[A-Z]{4}\\d{6}[HM][A-Z]{5}[0-9A-Z]\\d\\b");

    private static final Pattern RFC = Pattern.compile(
            "\\b[A-Z&Ñ]{3,4}\\d{6}[A-Z0-9]{3}\\b");

    private static final Pattern IBAN = Pattern.compile(
            "\\b[A-Z]{2}\\d{2}[A-Z0-9]{11,30}\\b");

    // Complete digit-group sequence with internal space/hyphen separators only (never consumes trailing separator)
    private static final Pattern DIGIT_SEQUENCE = Pattern.compile(
            "(?<!\\d)\\d++(?:[ -]\\d++)*(?!\\d)");

    // International / Mexican phone numbers (e.g., +52 55 1234-5678, +1-415-555-0199)
    private static final Pattern PHONE = Pattern.compile(
            "(?<!\\w)\\+\\d{1,3}[\\s.-]?(?:\\(\\d{2,4}\\)|\\d{2,4})[\\s.-]?\\d{3,4}[\\s.-]?\\d{3,4}\\b");

    private BankingPiiRedactor() {}

    /**
     * Redaction result carrying the sanitized text and non-PII category counts.
     */
    public record RedactionResult(String redactedText, Map<String, Integer> redactedCounts) {
        public int totalRedactions() {
            return redactedCounts.values().stream().mapToInt(Integer::intValue).sum();
        }
    }

    public static RedactionResult redact(String input) {
        if (input == null || input.isEmpty()) {
            return new RedactionResult(input == null ? "" : input, Map.of());
        }

        Map<String, Integer> counts = new LinkedHashMap<>();
        String text = input;

        // 1. Credentials (strictly one-way)
        text = replacePattern(text, AUTH_SECRET, "SECRET", true, counts);
        // 2. Payment card PANs (Luhn-verified on complete digit-group boundaries)
        text = replaceLuhnCards(text, counts);
        // 3. National / banking identifiers
        text = replacePattern(text, CURP, "CURP", false, counts);
        text = replacePattern(text, IBAN, "IBAN", false, counts);
        text = replacePattern(text, RFC, "RFC", false, counts);
        // 4. Contact PII (linear-time email scanner + phone)
        text = replaceEmailsLinear(text, counts);
        text = replacePattern(text, PHONE, "PHONE", false, counts);

        return new RedactionResult(text, Map.copyOf(counts));
    }

    private static String replacePattern(
            String text,
            Pattern pattern,
            String label,
            boolean oneWayFixedToken,
            Map<String, Integer> counts) {
        Matcher matcher = pattern.matcher(text);
        StringBuilder sb = new StringBuilder();
        int idx = 0;
        while (matcher.find()) {
            idx++;
            String replacement = oneWayFixedToken
                    ? "[" + label + "_REDACTED]"
                    : "[" + label + "_" + idx + "]";
            matcher.appendReplacement(sb, Matcher.quoteReplacement(replacement));
        }
        matcher.appendTail(sb);
        if (idx > 0) {
            counts.merge(label, idx, Integer::sum);
        }
        return sb.toString();
    }

    /**
     * Evaluates complete digit-group sequences for Luhn-valid PANs (13-19 digits).
     * Never consumes trailing separators, never matches arbitrary substrings of an
     * invalid contiguous reference number, and does not let a following separate
     * number (such as an amount) absorb and suppress a valid grouped card number.
     */
    private static String replaceLuhnCards(String text, Map<String, Integer> counts) {
        Matcher matcher = DIGIT_SEQUENCE.matcher(text);
        StringBuilder sb = new StringBuilder();
        int[] cardIdx = {0};

        while (matcher.find()) {
            String raw = matcher.group();
            String replaced = redactDigitSequence(raw, cardIdx);
            matcher.appendReplacement(sb, Matcher.quoteReplacement(replaced));
        }
        matcher.appendTail(sb);
        if (cardIdx[0] > 0) {
            counts.merge("CARD", cardIdx[0], Integer::sum);
        }
        return sb.toString();
    }

    private static String redactDigitSequence(String raw, int[] cardIdx) {
        // Parse into alternating digit groups and single-char separators
        List<String> groups = new ArrayList<>();
        List<Character> seps = new ArrayList<>();
        int start = 0;
        for (int i = 0; i < raw.length(); i++) {
            char c = raw.charAt(i);
            if (c == ' ' || c == '-') {
                groups.add(raw.substring(start, i));
                seps.add(c);
                start = i + 1;
            }
        }
        groups.add(raw.substring(start));

        // Single contiguous digit string: only match the entire string (no arbitrary substrings)
        if (groups.size() == 1) {
            String digits = groups.get(0);
            if (digits.length() >= 13 && digits.length() <= 19 && passesLuhn(digits)) {
                cardIdx[0]++;
                return "[CARD_" + cardIdx[0] + "]";
            }
            return raw;
        }

        // Multiple digit groups: evaluate complete group-aligned windows [i..j]
        StringBuilder out = new StringBuilder();
        int i = 0;
        while (i < groups.size()) {
            if (i > 0) {
                out.append(seps.get(i - 1));
            }
            int bestEnd = -1;
            StringBuilder candidate = new StringBuilder();
            for (int j = i; j < groups.size(); j++) {
                candidate.append(groups.get(j));
                int len = candidate.length();
                if (len > 19) {
                    break;
                }
                if (len >= 13 && passesLuhn(candidate.toString())) {
                    bestEnd = j;
                }
            }
            if (bestEnd >= i) {
                cardIdx[0]++;
                out.append("[CARD_").append(cardIdx[0]).append("]");
                i = bestEnd + 1;
            } else {
                out.append(groups.get(i));
                i++;
            }
        }
        return out.toString();
    }

    /**
     * Provably O(N) linear-time email redactor that scans around {@code '@'} anchors.
     * Supports arbitrary local-part lengths (including > 64 chars) with zero regex
     * backtracking on pathological inputs.
     */
    private static String replaceEmailsLinear(String text, Map<String, Integer> counts) {
        int at = text.indexOf('@');
        if (at < 0) {
            return text;
        }
        StringBuilder sb = new StringBuilder(text.length());
        int cursor = 0;
        int idx = 0;
        int len = text.length();

        while (at >= 0) {
            int localStart = at;
            while (localStart > cursor && isEmailLocalChar(text.charAt(localStart - 1))) {
                localStart--;
            }
            int domainEnd = at + 1;
            while (domainEnd < len && isEmailDomainChar(text.charAt(domainEnd))) {
                domainEnd++;
            }
            // Do not absorb trailing sentence punctuation (e.g. "ana@example.com.")
            while (domainEnd > at + 1 && text.charAt(domainEnd - 1) == '.') {
                domainEnd--;
            }

            if (localStart < at && domainEnd > at + 1
                    && isValidEmailDomain(text, at + 1, domainEnd)) {
                idx++;
                sb.append(text, cursor, localStart);
                sb.append("[EMAIL_").append(idx).append("]");
                cursor = domainEnd;
                at = text.indexOf('@', cursor);
            } else {
                at = text.indexOf('@', at + 1);
            }
        }

        if (idx == 0) {
            return text;
        }
        sb.append(text, cursor, len);
        counts.merge("EMAIL", idx, Integer::sum);
        return sb.toString();
    }

    private static boolean isEmailLocalChar(char c) {
        return (c >= 'A' && c <= 'Z')
                || (c >= 'a' && c <= 'z')
                || (c >= '0' && c <= '9')
                || c == '.' || c == '_' || c == '%' || c == '+' || c == '-';
    }

    private static boolean isEmailDomainChar(char c) {
        return (c >= 'A' && c <= 'Z')
                || (c >= 'a' && c <= 'z')
                || (c >= '0' && c <= '9')
                || c == '.' || c == '-';
    }

    private static boolean isValidEmailDomain(String text, int start, int end) {
        // Trim trailing dots if any are part of sentence punctuation
        if (text.charAt(start) == '.' || text.charAt(end - 1) == '.') {
            return false;
        }
        int lastDot = -1;
        for (int i = start; i < end; i++) {
            if (text.charAt(i) == '.') {
                if (i > start && text.charAt(i - 1) == '.') {
                    return false;
                }
                lastDot = i;
            }
        }
        if (lastDot <= start) {
            return false;
        }
        int tldLen = end - lastDot - 1;
        if (tldLen < 2) {
            return false;
        }
        for (int i = lastDot + 1; i < end; i++) {
            char c = text.charAt(i);
            if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))) {
                return false;
            }
        }
        return true;
    }

    static boolean passesLuhn(String digits) {
        int sum = 0;
        boolean alternate = false;
        for (int i = digits.length() - 1; i >= 0; i--) {
            int n = digits.charAt(i) - '0';
            if (n < 0 || n > 9) {
                return false;
            }
            if (alternate) {
                n *= 2;
                if (n > 9) {
                    n -= 9;
                }
            }
            sum += n;
            alternate = !alternate;
        }
        return sum % 10 == 0;
    }
}
