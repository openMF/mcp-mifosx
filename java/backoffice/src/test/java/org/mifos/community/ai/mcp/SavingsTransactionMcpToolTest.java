/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements. See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership. The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.mifos.community.ai.mcp;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.quarkus.test.common.http.TestHTTPResource;
import io.quarkus.test.junit.QuarkusMock;
import io.quarkus.test.junit.QuarkusTest;
import java.lang.reflect.Proxy;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.concurrent.atomic.AtomicReference;
import org.eclipse.microprofile.rest.client.inject.RestClient;
import org.junit.jupiter.api.Test;
import org.mifos.community.ai.mcp.client.MifosXClient;

@QuarkusTest
class SavingsTransactionMcpToolTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    @TestHTTPResource("/mcp")
    URI mcpEndpoint;

    @Test
    void newSavingsTransactionToolReturnsMcpErrorWithAvailablePaymentTypes() throws Exception {
        ObjectNode template = MAPPER.createObjectNode();
        template.put("date", "10 June 2025");
        ArrayNode options = template.putArray("paymentTypeOptions");
        options.addObject().put("id", 4).put("name", "Cash");

        AtomicReference<String> capturedPost = new AtomicReference<>();
        MifosXClient mockClient = (MifosXClient) Proxy.newProxyInstance(
                MifosXClient.class.getClassLoader(),
                new Class<?>[] { MifosXClient.class },
                (proxy, method, args) -> {
                    if ("getSavingsTransactionTemplate".equals(method.getName())) {
                        return template;
                    }
                    if ("newSavingsTransaction".equals(method.getName())) {
                        capturedPost.set((String) args[2]);
                        return MAPPER.createObjectNode().put("resourceId", 1);
                    }
                    return MAPPER.createObjectNode();
                });

        QuarkusMock.installMockForType(mockClient, MifosXClient.class, RestClient.LITERAL);

        HttpClient http = HttpClient.newHttpClient();

        // 1. Initialize MCP Streamable HTTP session
        String initBody = """
                {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test-client","version":"1.0"}}}""";
        HttpResponse<String> initResp = http.send(
                HttpRequest.newBuilder(mcpEndpoint)
                        .header("Content-Type", "application/json")
                        .header("Accept", "application/json, text/event-stream")
                        .POST(HttpRequest.BodyPublishers.ofString(initBody))
                        .build(),
                HttpResponse.BodyHandlers.ofString());
        assertEquals(200, initResp.statusCode(), "MCP initialize failed: " + initResp.body());
        String sessionId = initResp.headers().firstValue("Mcp-Session-Id").orElse(null);

        // 2. Call newSavingsTransaction with an unknown paymentType
        String callBody = """
                {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"newSavingsTransaction","arguments":{"accountId":8,"transaction":"deposit","paymentType":"Bitcoin","transactionAmount":50.0}}}""";
        HttpRequest.Builder callReq = HttpRequest.newBuilder(mcpEndpoint)
                .header("Content-Type", "application/json")
                .header("Accept", "application/json, text/event-stream")
                .POST(HttpRequest.BodyPublishers.ofString(callBody));
        if (sessionId != null) {
            callReq.header("Mcp-Session-Id", sessionId);
        }
        HttpResponse<String> callResp = http.send(callReq.build(), HttpResponse.BodyHandlers.ofString());
        assertEquals(200, callResp.statusCode(), "MCP tools/call failed: " + callResp.body());

        JsonNode rpc = parseJsonRpcBody(callResp.body());
        JsonNode result = rpc.path("result");
        assertTrue(result.path("isError").asBoolean(false), "Expected MCP tool result isError=true, got: " + callResp.body());
        String text = result.path("content").toString();
        assertTrue(text.contains("Cash"), "Expected available payment type 'Cash' in MCP error content, got: " + text);
        assertNull(capturedPost.get(), "Expected no POST when paymentType is invalid");
    }

    private static JsonNode parseJsonRpcBody(String body) throws Exception {
        for (String line : body.split("\n")) {
            String trimmed = line.trim();
            if (trimmed.startsWith("data:")) {
                return MAPPER.readTree(trimmed.substring("data:".length()).trim());
            }
        }
        return MAPPER.readTree(body);
    }
}
