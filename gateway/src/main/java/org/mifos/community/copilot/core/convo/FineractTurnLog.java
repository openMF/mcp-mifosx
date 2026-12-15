/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.core.convo;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.mifos.community.copilot.core.auth.CallContext;
import org.mifos.community.copilot.core.tools.FineractRestToolExecutor;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;

/**
 * Files each turn as a row of a Fineract datatable, written with the officer's own credential.
 *
 * <p>A datatable entry goes through Fineract's command pipeline like any other write, so
 * Fineract itself records who wrote it, when, and the whole row, in the audit that the web app's
 * Audit Trails page searches. The officer is never a value this class chooses: the user id and
 * office come from Fineract's answer to the officer's own sign-in, never from the browser, and
 * the maker on the audit entry is whoever the credential belongs to whatever the row says.
 *
 * <p>The datatable is set up once per tenant by an administrator; the gateway README has the
 * definition. Until it exists every turn is refused by Fineract and a warning says so.
 *
 * <p>Turns are filed on one background thread, in the order they finished. The officer's stream
 * closes as soon as the answer is complete, rather than waiting on Fineract, and a card is
 * always filed before the decision taken on it.
 *
 * <p>A turn Fineract cannot take is logged and not kept for later. Filing it later would mean
 * storing the officer's password next to it.
 */
public final class FineractTurnLog implements TurnLog, AutoCloseable {

    /**
     * What Fineract keeps of a write, the whole row included, sits in a TEXT column. On MySQL and
     * MariaDB that holds 65,535 bytes, and Fineract refuses a longer command outright, which would
     * leave the turn off the record altogether. This leaves room for the rest of the audit row.
     */
    static final int MAX_ROW_BYTES = 60_000;

    /** Appended where a field had to be shortened, so a reader knows the record is not whole. */
    static final String SHORTENED = " [shortened to fit the audit record]";

    /** Fineract's own rule for a datatable name, without the spaces, which a path cannot carry. */
    private static final Pattern DATATABLE_NAME = Pattern.compile("[a-zA-Z][a-zA-Z0-9_-]{0,48}[a-zA-Z0-9]");

    private static final Duration TIMEOUT = Duration.ofSeconds(15);

    /**
     * Turns waiting to be filed. Past this many, the next turn waits for a free place rather than
     * being dropped, held in an unbounded backlog, or filed out of order on its own thread.
     */
    private static final int QUEUE = 1_000;

    /** How long a stopping gateway waits for queued turns before giving up on them. */
    private static final Duration DRAIN = Duration.ofSeconds(30);

    private final HttpClient http;
    private final ObjectMapper mapper = new ObjectMapper();
    private final String apiRoot;
    private final String datatable;
    private final String model;
    private final String provider;
    private final Executor filer;

    /**
     * Who each credential belongs to, keyed by fingerprint. Only answers Fineract gave are kept,
     * and only until it refuses a row, since the officer may have moved to another office.
     */
    private final Map<String, Officer> officers = new ConcurrentHashMap<>();

    private record Officer(long userId, long officeId) {}

    /**
     * @param fineractBaseUrl scheme and host of the Fineract the tools run against
     * @param apiPath         where that Fineract publishes its API, as for the tool executor
     * @param datatable       the registered datatable turns are filed in
     * @param model           the model the gateway is configured with, or null when there is none
     * @param provider        the provider that model runs on
     */
    public FineractTurnLog(String fineractBaseUrl, String apiPath, String datatable, String model, String provider) {
        this(fineractBaseUrl, apiPath, datatable, model, provider, new ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(QUEUE), (task) -> {
                    Thread thread = new Thread(task, "copilot-turn-filer");
                    thread.setDaemon(true);
                    return thread;
                }, FineractTurnLog::waitForRoom));
    }

    /**
     * A full queue makes the turn wait for room behind the ones already queued, so every turn is
     * still filed by the one worker, in order. Running it on the caller's thread instead would let
     * it overtake them, and a decision could reach Fineract before the card it decides.
     */
    static void waitForRoom(Runnable filing, ThreadPoolExecutor filer) {
        if (filer.isShutdown()) {
            throw new RejectedExecutionException("Turn filing has stopped");
        }
        try {
            filer.getQueue().put(filing);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new RejectedExecutionException("Interrupted while waiting to file a turn", e);
        }
    }

    /** As above, filing on {@code filer}; tests pass one that runs each filing at once. */
    FineractTurnLog(String fineractBaseUrl, String apiPath, String datatable, String model, String provider,
            Executor filer) {
        if (datatable == null || !DATATABLE_NAME.matcher(datatable).matches()) {
            throw new IllegalArgumentException("Not a datatable name the gateway can use: " + datatable);
        }
        this.apiRoot = fineractBaseUrl.replaceAll("/+$", "") + FineractRestToolExecutor.normalizeApiPath(apiPath);
        this.datatable = datatable;
        this.model = model;
        this.provider = provider;
        this.filer = filer;
        this.http = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(20))
                .followRedirects(HttpClient.Redirect.NORMAL)
                .build();
    }

    @Override
    public void record(CallContext context, Turn turn) {
        if (context.hasCredential()) {
            filer.execute(() -> file(context, turn));
        }
    }

    /**
     * Files what is still queued before the gateway stops, waiting up to {@link #DRAIN}. Turns
     * still queued after that are not filed, and the warning says how many.
     */
    @Override
    public void close() throws InterruptedException {
        if (filer instanceof ExecutorService service) {
            service.shutdown();
            if (!service.awaitTermination(DRAIN.toSeconds(), TimeUnit.SECONDS)) {
                int lost = service.shutdownNow().size();
                System.getLogger(FineractTurnLog.class.getName()).log(System.Logger.Level.WARNING,
                        "{0} Copilot turns still queued at shutdown were not filed in Fineract", lost);
            }
        }
    }

    private void file(CallContext context, Turn turn) {
        try {
            Officer known = officers.get(context.fingerprint());
            Optional<Officer> officer = officer(context);
            if (officer.isEmpty()) {
                warn(context, "the officer could not be identified");
                return;
            }
            int status = post(context, turn, officer.get());
            if (status >= 400 && status < 500) {
                officers.remove(context.fingerprint());
                // Only a remembered officer can be out of date, and only a new answer is worth a retry.
                Optional<Officer> current = known == null ? officer : officer(context);
                if (current.isPresent() && !current.equals(officer)) {
                    status = post(context, turn, current.get());
                }
            }
            if (status < 200 || status >= 300) {
                warn(context, "Fineract answered " + status);
            }
        } catch (IOException | RuntimeException e) {
            warn(context, e.getClass().getSimpleName());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            warn(context, "interrupted");
        }
    }

    private int post(CallContext context, Turn turn, Officer officer) throws IOException, InterruptedException {
        return http.send(request(context, "/datatables/" + datatable + "/" + officer.officeId())
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofByteArray(row(turn, officer.userId())))
                .build(), HttpResponse.BodyHandlers.discarding()).statusCode();
    }

    /** The row to send, shortened if what Fineract stores of it would not fit the audit record. */
    byte[] row(Turn turn, long userId) throws JsonProcessingException {
        ObjectNode row = mapper.createObjectNode()
                .put("conversation_id", turn.conversationId())
                .put("user_id", userId)
                .put("prompt", storable(turn.prompt()));
        putIfPresent(row, "reasoning", storable(turn.reasoning()));
        putIfPresent(row, "response", storable(turn.response()));
        putIfPresent(row, "model", model);
        putIfPresent(row, "provider", provider);
        if (turn.clientId() != null) {
            row.put("client_id", turn.clientId());
        }
        // Reasoning gives way first: it is the officer's answer that a reviewer needs whole.
        for (String field : List.of("reasoning", "response")) {
            if (storedBytes(row) <= MAX_ROW_BYTES || !row.hasNonNull(field)) {
                continue;
            }
            // How many bytes a character costs once written varies from one to twelve, so the
            // longest start of the text that still fits is searched for rather than estimated.
            String text = row.get(field).asText();
            int fits = 0;
            int tooLong = text.length();
            while (tooLong - fits > 1) {
                int keep = (fits + tooLong) >>> 1;
                row.put(field, shortened(text, keep));
                if (storedBytes(row) <= MAX_ROW_BYTES) {
                    fits = keep;
                } else {
                    tooLong = keep;
                }
            }
            row.put(field, shortened(text, fits));
        }
        return mapper.writeValueAsBytes(row);
    }

    /**
     * The most bytes {@code row} takes once Fineract has stored it. Fineract writes the row again with
     * Gson, which turns each of the characters below into a six-byte code.
     */
    private int storedBytes(ObjectNode row) throws JsonProcessingException {
        byte[] sent = mapper.writeValueAsBytes(row);
        String json = new String(sent, StandardCharsets.UTF_8);
        int bytes = sent.length;
        for (int i = 0; i < json.length(); i++) {
            switch (json.charAt(i)) {
                case '\'', '<', '>', '&', '=' -> bytes += 5;
                case 0x2028, 0x2029 -> bytes += 3; // Line and paragraph separators, three bytes as sent.
                default -> {
                    // Sent and stored at the same size.
                }
            }
        }
        return bytes;
    }

    /** The first {@code keep} characters of {@code text}, marked as shortened. */
    static String shortened(String text, int keep) {
        if (keep > 0 && Character.isHighSurrogate(text.charAt(keep - 1))) {
            keep--; // Never cut a character in half.
        }
        return keep <= 0 ? SHORTENED.strip() : text.substring(0, keep) + SHORTENED;
    }

    /**
     * Text a database will take. PostgreSQL refuses a NUL character anywhere in a text value, and
     * Fineract then refuses the whole row, so one typed into a question would keep it off the
     * record. It is replaced rather than dropped, so the record still shows something was there.
     */
    private static String storable(String text) {
        return text == null ? null : text.replace('\u0000', '\uFFFD');
    }

    private static void putIfPresent(ObjectNode row, String field, String value) {
        if (value != null && !value.isBlank()) {
            row.put(field, value);
        }
    }

    /** Who the credential belongs to, as Fineract's sign-in reports it. */
    private Optional<Officer> officer(CallContext context) throws IOException, InterruptedException {
        Officer known = officers.get(context.fingerprint());
        if (known != null) {
            return Optional.of(known);
        }
        Optional<Officer> officer = FineractRestToolExecutor.signIn(http, mapper, apiRoot, context)
                .filter((body) -> body.path("userId").canConvertToLong() && body.path("officeId").canConvertToLong())
                .map((body) -> new Officer(body.get("userId").asLong(), body.get("officeId").asLong()));
        officer.ifPresent((found) -> officers.put(context.fingerprint(), found));
        return officer;
    }

    private HttpRequest.Builder request(CallContext context, String resourcePath) {
        return HttpRequest.newBuilder(URI.create(apiRoot + resourcePath))
                .timeout(TIMEOUT)
                .header("Accept", "application/json")
                .header("Authorization", context.authorizationHeader())
                .header("Fineract-Platform-TenantId", context.tenantId())
                .header("X-Correlation-Id", context.correlationId());
    }

    /** Says that a turn is missing from the record, and never what the turn said. */
    private static void warn(CallContext context, String reason) {
        System.getLogger(FineractTurnLog.class.getName()).log(System.Logger.Level.WARNING,
                "Copilot turn was not filed in Fineract [correlation={0}, reason={1}]",
                context.correlationId(), reason);
    }
}
