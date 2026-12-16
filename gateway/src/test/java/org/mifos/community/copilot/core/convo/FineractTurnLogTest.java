/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.core.convo;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mifos.community.copilot.core.auth.CallContext;

/**
 * Filing a turn in Fineract: under whom, where, and what happens when Fineract will not take it.
 *
 * <p>The officer's identity is the part that matters most. It must come from Fineract's own
 * answer to their credential and never from anything a caller sent, and a turn must never be
 * filed somewhere the configuration did not say.
 */
class FineractTurnLogTest {

    /** Fineract user ids by username, so each officer's sign-in answers with their own id. */
    private static final java.util.Map<String, Integer> USER_IDS = java.util.Map.of("priya", 5, "amara", 8);

    private final ObjectMapper mapper = new ObjectMapper();
    private HttpServer server;
    private String baseUrl;

    private final List<String> paths = new ArrayList<>();
    private final List<String> rows = new ArrayList<>();
    private final List<String> authorizations = new ArrayList<>();
    private final List<String> tenants = new ArrayList<>();
    private final List<String> signIns = new ArrayList<>();
    private final List<String> correlations = new ArrayList<>();
    /** Replaces the sign-in answer when set, for a Fineract that answers oddly. */
    private String signInBody;
    /** How long the stub takes over a row, for a Fineract that is slow. */
    private long rowDelayMillis;

    private int signInStatus = 200;
    private int rowStatus = 200;
    private int officeId = 4;
    private String redirectRowsTo;

    private final CallContext officer = new CallContext("Basic "
            + Base64.getEncoder().encodeToString("priya:secret".getBytes(StandardCharsets.UTF_8)),
            "default", "corr-1");

    @BeforeEach
    void startStubFineract() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", this::respond);
        server.start();
        baseUrl = "http://127.0.0.1:" + server.getAddress().getPort();
    }

    @AfterEach
    void stopStubFineract() {
        server.stop(0);
    }

    private void respond(HttpExchange exchange) throws IOException {
        String path = exchange.getRequestURI().getPath();
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        paths.add(path);
        authorizations.add(exchange.getRequestHeaders().getFirst("Authorization"));
        tenants.add(exchange.getRequestHeaders().getFirst("Fineract-Platform-TenantId"));
        correlations.add(exchange.getRequestHeaders().getFirst("X-Correlation-Id"));
        int status;
        String answer;
        if (path.endsWith("/authentication")) {
            signIns.add(body);
            String username = mapper.readTree(body).path("username").asText();
            status = signInStatus;
            answer = signInBody != null ? signInBody
                    : "{\"username\":\"" + username + "\",\"userId\":" + USER_IDS.getOrDefault(username, 0)
                            + ",\"officeId\":" + officeId + "}";
        } else {
            if (rowDelayMillis > 0) {
                try {
                    Thread.sleep(rowDelayMillis);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
            rows.add(body);
            // Fineract answers 404 for an office the officer cannot reach.
            status = path.endsWith("/" + officeId) ? rowStatus : 404;
            answer = "{\"officeId\":4,\"resourceId\":1}";
        }
        if (redirectRowsTo != null && !path.endsWith("/authentication")) {
            exchange.getResponseHeaders().add("Location", redirectRowsTo);
            exchange.sendResponseHeaders(302, -1);
            exchange.close();
            return;
        }
        byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    /** Files each turn as soon as it is recorded, so a test can look straight away. */
    private FineractTurnLog log() {
        return new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", "copilot_conversation", "qwen/qwen3.6-27b",
                "groq", Runnable::run);
    }

    private static TurnLog.Turn turn(String reasoning, String response) {
        return new TurnLog.Turn("conv-1", "how much does client 9 owe?", reasoning, response, 9L);
    }

    @Test
    void aTurnIsFiledInTheOfficersOfficeUnderTheUserFineractNamed() throws Exception {
        log().record(officer, turn("Look it up.", "Client 9 owes 500."));

        assertThat(paths).containsExactly("/fineract-provider/api/v1/authentication",
                "/fineract-provider/api/v1/datatables/copilot_conversation/4");
        JsonNode row = mapper.readTree(rows.get(0));
        assertThat(row.get("conversation_id").asText()).isEqualTo("conv-1");
        assertThat(row.get("user_id").asLong()).isEqualTo(5);
        assertThat(row.get("prompt").asText()).isEqualTo("how much does client 9 owe?");
        assertThat(row.get("reasoning").asText()).isEqualTo("Look it up.");
        assertThat(row.get("response").asText()).isEqualTo("Client 9 owes 500.");
        assertThat(row.get("model").asText()).isEqualTo("qwen/qwen3.6-27b");
        assertThat(row.get("provider").asText()).isEqualTo("groq");
        assertThat(row.get("client_id").asLong()).isEqualTo(9);
        // Written as the officer, in their tenant, so Fineract's audit names them as the maker.
        assertThat(authorizations).last().isEqualTo(officer.authorizationHeader());
        assertThat(tenants).containsOnly("default");
        assertThat(correlations).containsOnly("corr-1");
        // The sign-in carries the officer's own username and password, read from their header.
        JsonNode signIn = mapper.readTree(signIns.get(0));
        assertThat(signIn.get("username").asText()).isEqualTo("priya");
        assertThat(signIn.get("password").asText()).isEqualTo("secret");
    }

    @Test
    void theOfficerIsAskedForOncePerCredential() {
        FineractTurnLog log = log();

        log.record(officer, turn("", "one"));
        log.record(officer, turn("", "two"));

        assertThat(paths).filteredOn((path) -> path.endsWith("/authentication")).hasSize(1);
        assertThat(rows).hasSize(2);
    }

    @Test
    void aSignInThatFailedIsAskedAgainRatherThanRemembered() {
        FineractTurnLog log = log();
        signInStatus = 500;

        log.record(officer, turn("", "one"));
        assertThat(rows).isEmpty();

        signInStatus = 200;
        log.record(officer, turn("", "two"));
        assertThat(rows).hasSize(1);
    }

    @Test
    void anotherOfficersCredentialIsNeverAnsweredFromTheFirstOnesSignIn() {
        FineractTurnLog log = log();
        CallContext colleague = new CallContext("Basic "
                + Base64.getEncoder().encodeToString("amara:other".getBytes(StandardCharsets.UTF_8)), "default",
                "corr-2");

        log.record(officer, turn("", "one"));
        log.record(colleague, turn("", "two"));

        assertThat(paths).filteredOn((path) -> path.endsWith("/authentication")).hasSize(2);
        assertThat(rows).extracting((row) -> mapper.readTree(row).get("user_id").asInt()).containsExactly(5, 8);
    }

    @Test
    void theSameCredentialInAnotherTenantIsAskedForAgain() {
        FineractTurnLog log = log();

        log.record(officer, turn("", "one"));
        log.record(new CallContext(officer.authorizationHeader(), "other-bank", "corr-3"), turn("", "two"));

        assertThat(paths).filteredOn((path) -> path.endsWith("/authentication")).hasSize(2);
        assertThat(tenants).contains("other-bank");
    }

    @ParameterizedTest
    @ValueSource(strings = { "{\"username\":\"priya\"}", "{\"userId\":\"five\",\"officeId\":4}", "not json",
            "[]" })
    void aSignInThatDoesNotSayWhoTheOfficerIsFilesNothing(String answer) {
        signInBody = answer;

        assertThatCode(() -> log().record(officer, turn("", "one"))).doesNotThrowAnyException();
        assertThat(rows).isEmpty();
    }

    /** The officer's stream must close when the answer is done, not when Fineract gets round to it. */
    @Test
    void filingDoesNotHoldTheTurnUpAndTurnsAreFiledInTheOrderTheyFinished() throws Exception {
        rowDelayMillis = 1_500;
        FineractTurnLog log = new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", "copilot_conversation",
                "m", "p");

        long started = System.nanoTime();
        log.record(officer, turn("", "first"));
        log.record(officer, turn("", "second"));
        long tookMillis = (System.nanoTime() - started) / 1_000_000;

        assertThat(tookMillis).isLessThan(500);
        log.close(); // Files what is queued before returning, as on shutdown.
        assertThat(rows).extracting((row) -> mapper.readTree(row).get("response").asText())
                .containsExactly("first", "second");
    }

    /** The officer's stream closes only after this call, so it must not wait for a place. */
    @Test
    void aTurnThatFindsTheQueueFullIsRefusedAtOnceAndTheQueuedOnesKeepTheirOrder() throws Exception {
        java.util.concurrent.ThreadPoolExecutor filer = FineractTurnLog.filer(1);
        FineractTurnLog log = new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", "copilot_conversation",
                "m", "p", filer);
        java.util.concurrent.CountDownLatch release = new java.util.concurrent.CountDownLatch(1);
        filer.execute(() -> await(release));
        log.record(officer, turn("", "queued"));

        org.junit.jupiter.api.Assertions.assertTimeoutPreemptively(java.time.Duration.ofSeconds(2),
                () -> assertThatThrownBy(() -> log.record(officer, turn("", "no room")))
                        .isInstanceOf(java.util.concurrent.RejectedExecutionException.class));

        release.countDown();
        log.close();
        assertThat(rows).singleElement().satisfies((row) -> assertThat(row).contains("queued"));
    }

    @Test
    void aTurnRecordedAfterShutdownIsRefusedRatherThanQueuedForNobody() {
        java.util.concurrent.ThreadPoolExecutor filer = FineractTurnLog.filer(1);
        filer.shutdown();

        assertThatThrownBy(() -> filer.execute(() -> { }))
                .isInstanceOf(java.util.concurrent.RejectedExecutionException.class);
    }

    private static void await(java.util.concurrent.CountDownLatch latch) {
        try {
            latch.await(5, java.util.concurrent.TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private static List<String> warningsWhile(Runnable filing) {
        List<String> logged = new ArrayList<>();
        java.util.logging.Logger jul = java.util.logging.Logger.getLogger(FineractTurnLog.class.getName());
        java.util.logging.Handler capture = new java.util.logging.Handler() {
            @Override
            public void publish(java.util.logging.LogRecord record) {
                logged.add(java.text.MessageFormat.format(record.getMessage(),
                        record.getParameters() == null ? new Object[0] : record.getParameters()));
            }

            @Override
            public void flush() {
            }

            @Override
            public void close() {
            }
        };
        jul.addHandler(capture);
        try {
            filing.run();
        } finally {
            jul.removeHandler(capture);
        }
        return logged;
    }

    /** A warning says a turn is missing from the record and never what the turn said. */
    @Test
    void aWarningNeverCarriesWhatTheTurnSaid() {
        rowStatus = 500;

        List<String> logged = warningsWhile(() -> log().record(officer,
                new TurnLog.Turn("conv-1", "secret-question-7731", "secret-notes", "secret-answer", 9L)));

        assertThat(logged).singleElement().satisfies((line) -> {
            assertThat(line).contains("corr-1", "500");
            assertThat(line).doesNotContain("secret", "priya");
        });
    }

    @ParameterizedTest
    @ValueSource(strings = { "Bearer eyJhbGciOi", "Basic not-base64!", "Basic "
            + "bm8tY29sb24=" /* "no-colon" */ })
    void aCredentialThatNamesNoUserFilesNothingAndSendsNothing(String header) {
        log().record(new CallContext(header, "default", "corr-1"), turn("", "one"));

        assertThat(paths).isEmpty();
    }

    @Test
    void noCredentialFilesNothing() {
        log().record(new CallContext(null, "default", "corr-1"), turn("", "one"));

        assertThat(paths).isEmpty();
    }

    @ParameterizedTest
    @ValueSource(ints = { 400, 401, 403, 404, 500 })
    void fineractRefusingTheRowDoesNotReachTheOfficer(int status) {
        rowStatus = status;

        assertThatCode(() -> log().record(officer, turn("", "one"))).doesNotThrowAnyException();
        assertThat(rows).hasSize(1);
    }

    /** The one filing thread must get free again, or no later turn is filed until a restart. */
    @Test
    void anAnswerThatStallsAfterItsHeadersIsGivenUpOn() {
        java.util.concurrent.CountDownLatch release = new java.util.concurrent.CountDownLatch(1);
        server.createContext("/stalled", (exchange) -> {
            exchange.sendResponseHeaders(200, 10); // Ten bytes promised, none sent.
            await(release);
            exchange.close();
        });
        java.net.http.HttpRequest request = java.net.http.HttpRequest
                .newBuilder(java.net.URI.create(baseUrl + "/stalled")).timeout(java.time.Duration.ofMillis(300)).build();

        org.junit.jupiter.api.Assertions.assertTimeoutPreemptively(java.time.Duration.ofSeconds(5),
                () -> assertThatThrownBy(() -> org.mifos.community.copilot.core.tools.FineractRestToolExecutor
                        .sendWithin(java.net.http.HttpClient.newHttpClient(), request,
                                java.net.http.HttpResponse.BodyHandlers.discarding(), java.time.Duration.ofMillis(300)))
                        .isInstanceOf(java.net.http.HttpTimeoutException.class));
        release.countDown();
    }

    @Test
    void aRedirectToAPageIsNotTakenForASavedRow() {
        server.createContext("/status", (exchange) -> {
            exchange.sendResponseHeaders(200, -1);
            exchange.close();
        });
        redirectRowsTo = "/status";
        List<String> warnings = warningsWhile(() -> log().record(officer, turn("", "one")));

        assertThat(warnings).singleElement().asString().contains("Fineract answered 302");
    }

    @Test
    void anUnreachableFineractDoesNotReachTheOfficer() {
        server.stop(0);

        assertThatCode(() -> log().record(officer, turn("", "one"))).doesNotThrowAnyException();
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = { "../clients", "copilot_conversation/1", "copilot_conversation?x=1", "1table",
            "a b", "copilot%2Fconversation", "x", "trailing_",
            "a23456789012345678901234567890123456789012345678901" })
    void aDatatableNameTheGatewayCannotUseIsRefusedAtStartup(String name) {
        assertThatThrownBy(() -> new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", name, "m", "p"))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @ParameterizedTest
    @ValueSource(strings = { "Copilot_Mixed", "copilot-dash", "c2",
            "a2345678901234567890123456789012345678901234567890" })
    void aDatatableNameFineractAcceptsIsAcceptedHere(String name) {
        new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", name, "m", "p", Runnable::run)
                .record(officer, turn("", "one"));

        assertThat(paths).last().isEqualTo("/fineract-provider/api/v1/datatables/" + name + "/4");
    }

    @Test
    void anOfficerWhoMovedOfficeIsFiledInTheNewOneWithoutARestart() {
        FineractTurnLog log = log();
        log.record(officer, turn("", "before the move"));
        officeId = 7;
        paths.clear();

        log.record(officer, turn("", "after the move"));
        log.record(officer, turn("", "and the next"));

        assertThat(paths).containsExactly("/fineract-provider/api/v1/datatables/copilot_conversation/4",
                "/fineract-provider/api/v1/authentication",
                "/fineract-provider/api/v1/datatables/copilot_conversation/7",
                "/fineract-provider/api/v1/datatables/copilot_conversation/7");
    }

    @Test
    void aRowRefusedForAnotherReasonIsNotSentAgain() {
        FineractTurnLog log = log();
        log.record(officer, turn("", "one"));
        rowStatus = 403;

        log.record(officer, turn("", "two"));

        assertThat(rows).hasSize(2);
    }

    @Test
    void aMockModelIsNotRecordedAsAModelAndEmptyNotesAreLeftOut() throws Exception {
        new FineractTurnLog(baseUrl, "/fineract-provider/api/v1", "copilot_conversation", null, "mock", Runnable::run)
                .record(officer, new TurnLog.Turn("conv-1", "hello", "", "Hi.", null));

        JsonNode row = mapper.readTree(rows.get(0));
        assertThat(row.has("model")).isFalse();
        assertThat(row.has("reasoning")).isFalse();
        assertThat(row.has("client_id")).isFalse();
        assertThat(row.get("provider").asText()).isEqualTo("mock");
    }

    @Test
    void aTurnTooLongForTheAuditRecordGivesUpReasoningFirstAndSaysSo() throws Exception {
        String reasoning = "r".repeat(50_000);
        String response = "a".repeat(30_000);

        byte[] row = log().row(turn(reasoning, response), 5);

        assertThat(row.length).isLessThanOrEqualTo(FineractTurnLog.MAX_ROW_BYTES);
        JsonNode parsed = mapper.readTree(row);
        assertThat(parsed.get("response").asText()).isEqualTo(response);
        assertThat(parsed.get("reasoning").asText()).endsWith(FineractTurnLog.SHORTENED);
    }

    @Test
    void anAnswerTooLongEvenAloneIsShortenedWithoutBreakingACharacter() throws Exception {
        // Four bytes each once written, and two Java chars each, so a careless cut would split one.
        String response = "😀".repeat(20_000);

        byte[] row = log().row(turn("r".repeat(10_000), response), 5);

        assertThat(row.length).isLessThanOrEqualTo(FineractTurnLog.MAX_ROW_BYTES);
        String kept = mapper.readTree(row).get("response").asText();
        assertThat(kept).endsWith(FineractTurnLog.SHORTENED);
        String body = kept.substring(0, kept.length() - FineractTurnLog.SHORTENED.length());
        assertThat(body.codePoints()).allMatch((codePoint) -> codePoint == "😀".codePointAt(0));
        // Keeps as much as fits, not as little as a worst-case estimate would allow.
        assertThat(row.length).isGreaterThan(FineractTurnLog.MAX_ROW_BYTES - 100);
        assertThat(mapper.readTree(row).get("reasoning").asText()).isEqualTo(FineractTurnLog.SHORTENED.strip());
    }

    @ParameterizedTest
    @ValueSource(strings = { "it's a=b; ", "<b>&</b>", "a\u2028b\u2029" })
    void charactersFineractStoresAsLongerCodesAreCountedAtTheirStoredSize(String text) throws Exception {
        FineractTurnLog log = log();

        byte[] row = log.row(turn("", text.repeat(20_000)), 5);

        // The row as Fineract keeps it in the audit, where each of these is six characters long.
        String stored = new String(row, StandardCharsets.UTF_8);
        for (String character : List.of("'", "<", ">", "&", "=", "\u2028", "\u2029")) {
            stored = stored.replace(character, "\\u%04x".formatted((int) character.charAt(0)));
        }
        assertThat(stored.getBytes(StandardCharsets.UTF_8).length)
                .isBetween(FineractTurnLog.MAX_ROW_BYTES - 100, FineractTurnLog.MAX_ROW_BYTES);
    }

    @Test
    void aCutThatWouldFallInsideACharacterKeepsTheWholeCharacterOut() {
        // Index 1 is the first half of the emoji, so keeping two chars would keep half of it.
        assertThat(FineractTurnLog.shortened("a😀b", 2)).isEqualTo("a" + FineractTurnLog.SHORTENED);
        assertThat(FineractTurnLog.shortened("a😀b", 3)).isEqualTo("a😀" + FineractTurnLog.SHORTENED);
        assertThat(FineractTurnLog.shortened("😀b", 1)).isEqualTo(FineractTurnLog.SHORTENED.strip());
    }

    @Test
    void aNulCharacterThatTheDatabaseWouldRefuseIsReplacedSoTheTurnIsStillFiled() throws Exception {
        JsonNode row = mapper.readTree(log().row(
                new TurnLog.Turn("conv-1", "evade\u0000audit", "a\u0000b", "c\u0000d", null), 5));

        assertThat(row.get("prompt").asText()).isEqualTo("evade\uFFFDaudit");
        assertThat(row.get("reasoning").asText()).isEqualTo("a\uFFFDb");
        assertThat(row.get("response").asText()).isEqualTo("c\uFFFDd");
    }

    @Test
    void aTurnThatFitsIsFiledWhole() throws Exception {
        String reasoning = "é".repeat(10_000);
        String response = "don't <b>&=</b> \"quoted\"\n".repeat(500);

        JsonNode row = mapper.readTree(log().row(turn(reasoning, response), 5));

        assertThat(row.get("reasoning").asText()).isEqualTo(reasoning);
        assertThat(row.get("response").asText()).isEqualTo(response);
    }
}
