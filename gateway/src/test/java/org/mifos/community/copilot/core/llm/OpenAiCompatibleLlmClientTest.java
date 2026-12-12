/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.core.llm;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OpenAiCompatibleLlmClientTest {

    private static final String TEXT = "data: {\"choices\":[{\"delta\":{\"content\":\"Hello\"}}]}\n\n";

    @Test
    void doneCompletesEvenWhenTheProviderKeepsTheResponseOpen() throws Exception {
        try (var worker = Executors.newSingleThreadExecutor();
                var provider = new StalledProvider(TEXT + "data: [DONE]\n\ndata: ignored after done\n\n")) {
            var result = worker.submit(() -> provider.client().complete(List.of(), List.of(), ignored -> {}, () -> false));

            assertThat(result.get(3, TimeUnit.SECONDS).text()).isEqualTo("Hello");
        }
    }

    @Test
    void cancellationStopsAReadWhileTheProviderIsSilent() throws Exception {
        try (var worker = Executors.newSingleThreadExecutor(); var provider = new StalledProvider(TEXT)) {
            var tokenReceived = new CountDownLatch(1);
            var cancelled = new AtomicBoolean();
            var result = worker.submit(() -> provider.client().complete(
                    List.of(), List.of(), ignored -> tokenReceived.countDown(), cancelled::get));

            assertThat(tokenReceived.await(3, TimeUnit.SECONDS)).isTrue();
            cancelled.set(true);

            assertThat(result.get(3, TimeUnit.SECONDS)).isEqualTo(new LlmResult("", List.of()));
        }
    }

    @Test
    void cancellationAlsoStopsARequestWaitingForHeaders() throws Exception {
        try (var worker = Executors.newSingleThreadExecutor(); var provider = new StalledProvider(null)) {
            var cancelled = new AtomicBoolean();
            var result = worker.submit(() -> provider.client().complete(
                    List.of(), List.of(), ignored -> {}, cancelled::get));

            assertThat(provider.received.await(3, TimeUnit.SECONDS)).isTrue();
            cancelled.set(true);

            assertThat(result.get(3, TimeUnit.SECONDS)).isEqualTo(new LlmResult("", List.of()));
        }
    }

    @Test
    void theDeadlineStillAppliesAfterReceivingHeadersAndText() throws Exception {
        try (var worker = Executors.newSingleThreadExecutor(); var provider = new StalledProvider(TEXT)) {
            var tokenReceived = new CountDownLatch(1);
            var client = new OpenAiCompatibleLlmClient(provider.url(), "", "test", Duration.ofSeconds(2));
            var result = worker.submit(() -> client.complete(
                    List.of(), List.of(), ignored -> tokenReceived.countDown(), () -> false));

            assertThat(tokenReceived.await(3, TimeUnit.SECONDS)).isTrue();
            assertThatThrownBy(() -> result.get(4, TimeUnit.SECONDS))
                    .isInstanceOf(ExecutionException.class)
                    .cause().isInstanceOf(LlmException.class).hasMessage("LLM response timed out");
        }
    }

    /** A null body stalls before headers. A non-null body is flushed without terminating the response. */
    private static final class StalledProvider implements AutoCloseable {
        private final HttpServer server;
        private final CountDownLatch received = new CountDownLatch(1);
        private final CountDownLatch release = new CountDownLatch(1);

        StalledProvider(String body) throws IOException {
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/chat/completions", exchange -> {
                try (exchange) {
                    exchange.getRequestBody().readAllBytes();
                    if (body != null) {
                        exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
                        exchange.sendResponseHeaders(200, 0);
                        exchange.getResponseBody().write(body.getBytes(StandardCharsets.UTF_8));
                        exchange.getResponseBody().flush();
                    }
                    received.countDown();
                    release.await();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
            server.start();
        }

        OpenAiCompatibleLlmClient client() {
            return new OpenAiCompatibleLlmClient(url(), "", "test");
        }

        String url() {
            return "http://127.0.0.1:" + server.getAddress().getPort();
        }

        @Override
        public void close() {
            release.countDown();
            server.stop(0);
        }
    }
}
