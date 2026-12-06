/*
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
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mifos.community.ai.mcp.client.MifosXClient;

/**
 * Validates Java backoffice MCP write tool payloads against the shared
 * {@code contract/fineract/write_contract.json} contract.
 */
public class FineractContractTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static JsonNode operationsNode;

    @BeforeAll
    static void setUp() throws Exception {
        Path contractPath = resolveContractPath();
        JsonNode root = MAPPER.readTree(Files.readString(contractPath));
        operationsNode = root.get("operations");
        assertNotNull(operationsNode, "operations field must be present in write_contract.json");
    }

    private static Path resolveContractPath() {
        Path dir = Paths.get("").toAbsolutePath().normalize();
        while (dir != null) {
            Path candidate = dir.resolve("contract").resolve("fineract").resolve("write_contract.json");
            if (Files.isRegularFile(candidate)) {
                return candidate;
            }
            dir = dir.getParent();
        }
        throw new IllegalStateException("Could not locate contract/fineract/write_contract.json from working directory");
    }

    @Test
    @DisplayName("Shared Fineract write contract JSON loads with expected operations")
    void testContractLoads() {
        assertTrue(operationsNode.has("charge.create"));
        assertTrue(operationsNode.has("client.close"));
        assertTrue(operationsNode.has("loan.repayment"));
        assertTrue(operationsNode.has("savings.deposit"));
        assertTrue(operationsNode.has("savings.withdrawal"));
    }

    @Test
    @DisplayName("loan.repayment: makeLoanRepayment payload conforms to shared contract")
    void testMakeLoanRepaymentContract() throws Exception {
        CapturedCall captured = new CapturedCall();

        ObjectNode templateNode = MAPPER.createObjectNode();
        templateNode.put("date", "10 June 2025");
        templateNode.put("amount", 100.0);
        ArrayNode options = templateNode.putArray("paymentTypeOptions");
        ObjectNode option = options.addObject();
        option.put("id", 4);
        option.put("name", "Money Transfer");

        MifosXServer server = new MifosXServer();
        server.mifosXClient = createMockClient(templateNode, captured);

        server.makeLoanRepayment(
                1,
                "Money Transfer",
                100.0,
                "10 June 2025",
                "EXT-001",
                "Test Note",
                null,
                null,
                null,
                null,
                null);

        assertNotNull(captured.payload, "Payload must be captured");
        assertEquals("loanRepayment", captured.methodName);
        JsonNode payloadJson = MAPPER.readTree(captured.payload);
        String capturedEndpoint = "loans/" + captured.accountId + "/transactions?command=" + captured.command;
        List<String> violations = checkContractViolations(
                "loan.repayment",
                capturedEndpoint,
                payloadJson,
                Map.of("paymentTypeId", 4));
        assertTrue(violations.isEmpty(), "Violations found: " + violations);
    }

    @Test
    @DisplayName("charge.create: createCharge savings payload conforms to shared contract")
    void testCreateChargeSavingsContract() throws Exception {
        CapturedCall captured = new CapturedCall();
        MifosXServer server = new MifosXServer();
        server.mifosXClient = createMockClient(MAPPER.createObjectNode(), captured);

        server.createCharge(
                "Withdrawal fee",
                "2.0",
                "USD",
                2,
                5,
                1,
                "false",
                "true");

        assertNotNull(captured.payload, "Payload must be captured");
        JsonNode payloadJson = MAPPER.readTree(captured.payload);
        List<String> violations = checkContractViolations(
                "charge.create",
                "charges",
                payloadJson,
                Collections.emptyMap());
        assertTrue(violations.isEmpty(), "Violations found: " + violations);
    }

    @Test
    @DisplayName("savings.deposit: newSavingsTransaction deposit conforms to shared contract")
    void testSavingsDepositContract() throws Exception {
        verifySavingsTransaction("deposit", "savings.deposit");
    }

    @Test
    @DisplayName("savings.withdrawal: newSavingsTransaction withdrawal conforms to shared contract")
    void testSavingsWithdrawalContract() throws Exception {
        verifySavingsTransaction("withdrawal", "savings.withdrawal");
    }

    private static void verifySavingsTransaction(String command, String operationName) throws Exception {
        CapturedCall captured = new CapturedCall();

        ObjectNode templateNode = MAPPER.createObjectNode();
        templateNode.put("date", "10 June 2025");
        ArrayNode options = templateNode.putArray("paymentTypeOptions");
        ObjectNode transfer = options.addObject();
        transfer.put("id", 4);
        transfer.put("name", "Money Transfer");

        MifosXServer server = new MifosXServer();
        server.mifosXClient = createMockClient(templateNode, captured);

        server.newSavingsTransaction(8, command, "Note", "Money Transfer", 50.0, "10 June 2025");

        assertNotNull(captured.payload, "Payload must be captured");
        assertEquals("newSavingsTransaction", captured.methodName);
        assertEquals(command, captured.command);
        JsonNode payloadJson = MAPPER.readTree(captured.payload);
        String capturedEndpoint = "savingsaccounts/" + captured.accountId + "/transactions?command=" + captured.command;
        List<String> violations = checkContractViolations(
                operationName,
                capturedEndpoint,
                payloadJson,
                Map.of("paymentTypeId", 4));
        assertTrue(violations.isEmpty(), "Violations found: " + violations);
    }

    private static ObjectNode baseChargePayload(int appliesTo, int timeType, int calcType) {
        ObjectNode node = MAPPER.createObjectNode();
        node.put("name", "Contract fee");
        node.put("amount", 10);
        node.put("currencyCode", "USD");
        node.put("chargeAppliesTo", appliesTo);
        node.put("chargeTimeType", timeType);
        node.put("chargeCalculationType", calcType);
        return node;
    }

    // --- Shared contract evaluator ------------------------------------------

    private static List<String> checkContractViolations(
            String operationName,
            String endpoint,
            JsonNode payload,
            Map<String, Object> chosenTenantIds) {
        List<String> violations = new ArrayList<>();
        JsonNode op = operationsNode.get(operationName);
        if (op == null) {
            violations.add("Unknown operation: " + operationName);
            return violations;
        }

        String pathRegex = Pattern.quote(op.path("path").asText()).replace("{id}", "\\E\\d+\\Q");
        if (op.has("command")) {
            pathRegex += Pattern.quote("?command=" + op.path("command").asText());
        }
        if (!Pattern.compile(pathRegex).matcher(endpoint).matches()) {
            violations.add("Endpoint mismatch: got '" + endpoint + "', expected '" + op.path("path").asText() + "'");
        }

        Set<String> allowed = new HashSet<>();
        for (JsonNode field : op.path("allowed")) {
            allowed.add(field.asText());
        }
        Iterator<String> fieldNames = payload.fieldNames();
        while (fieldNames.hasNext()) {
            String field = fieldNames.next();
            if (!allowed.contains(field)) {
                violations.add("Field not allowed by Fineract: " + field);
            }
        }

        op.path("forbidden").fields().forEachRemaining(entry -> {
            if (payload.has(entry.getKey())) {
                violations.add(entry.getKey() + ": " + entry.getValue().asText());
            }
        });

        for (JsonNode rule : op.path("forbidden_when")) {
            if (matchesCondition(rule.get("if"), payload)) {
                String field = rule.path("field").asText();
                if (payload.has(field)) {
                    JsonNode val = payload.get(field);
                    boolean allowBlank = rule.path("allow_blank").asBoolean(false);
                    boolean forbidden = allowBlank ? !isMissingOrBlank(val) : !val.isNull();
                    if (forbidden) {
                        String msg = rule.hasNonNull("message")
                                ? rule.get("message").asText()
                                : field + ": forbidden for condition";
                        violations.add(msg);
                    }
                }
            }
        }

        for (JsonNode rule : op.path("required_when")) {
            if (matchesCondition(rule.get("if"), payload)) {
                List<String> missing = new ArrayList<>();
                for (JsonNode thenField : rule.path("then")) {
                    String name = thenField.asText();
                    if (isMissingOrBlank(payload.get(name))) {
                        missing.add(name);
                    }
                }
                if (!missing.isEmpty()) {
                    if (rule.hasNonNull("message")) {
                        violations.add(rule.get("message").asText());
                    } else {
                        for (String name : missing) {
                            violations.add(name + ": required by Fineract, not sent");
                        }
                    }
                }
            }
        }

        for (JsonNode req : op.path("required")) {
            String reqField = req.asText();
            if (isMissingOrBlank(payload.get(reqField))) {
                violations.add(reqField + ": required by Fineract, not sent");
            }
        }

        op.path("one_of").fields().forEachRemaining(entry -> {
            String name = entry.getKey();
            if (payload.has(name) && !isInArray(payload.get(name), entry.getValue())) {
                violations.add(name + "=" + payload.get(name) + ": Fineract only accepts " + entry.getValue());
            }
        });

        for (JsonNode rule : op.path("one_of_when")) {
            if (matchesCondition(rule.get("if"), payload)) {
                String field = rule.path("field").asText();
                if (payload.has(field) && !isInArray(payload.get(field), rule.path("in"))) {
                    violations.add(field + "=" + payload.get(field) + ": Fineract only accepts " + rule.path("in"));
                }
            }
        }

        for (JsonNode tenantIdNode : op.path("tenant_ids")) {
            String field = tenantIdNode.asText();
            if (chosenTenantIds.containsKey(field)) {
                Object chosen = chosenTenantIds.get(field);
                if (!payload.has(field) || payload.get(field).isNull()) {
                    violations.add(field + ": selected tenant id '" + chosen + "' omitted from payload");
                } else if (!payload.get(field).asText().equals(String.valueOf(chosen))) {
                    violations.add(field + "=" + payload.get(field) + ": user chose '" + chosen + "'");
                }
            } else if (payload.has(field)) {
                violations.add(field + "=" + payload.get(field) + ": tenant-specific id not chosen by user");
            }
        }

        return violations;
    }

    private static boolean isMissingOrBlank(JsonNode node) {
        if (node == null || node.isNull()) {
            return true;
        }
        return node.isTextual() && node.asText().trim().isEmpty();
    }

    private static boolean isInArray(JsonNode candidate, JsonNode allowedArray) {
        for (JsonNode item : allowedArray) {
            if (candidate.equals(item) || candidate.asText().equals(item.asText())) {
                return true;
            }
        }
        return false;
    }

    private static boolean matchesCondition(JsonNode condition, JsonNode payload) {
        if (condition == null) {
            return false;
        }
        Iterator<Map.Entry<String, JsonNode>> fields = condition.fields();
        while (fields.hasNext()) {
            Map.Entry<String, JsonNode> entry = fields.next();
            String key = entry.getKey();
            JsonNode expected = entry.getValue();
            if (expected.isBoolean() && expected.booleanValue()) {
                JsonNode actual = payload.get(key);
                if (actual == null || actual.isNull()
                        || (actual.isBoolean() && !actual.booleanValue())
                        || (actual.isTextual() && actual.asText().trim().isEmpty())) {
                    return false;
                }
            } else if (!payload.has(key) || !payload.get(key).asText().equals(expected.asText())) {
                return false;
            }
        }
        return true;
    }

    private static class CapturedCall {
        String methodName;
        Object accountId;
        String command;
        String payload;
    }

    private static MifosXClient createMockClient(JsonNode templateResponse, CapturedCall captured) {
        return (MifosXClient) Proxy.newProxyInstance(
                MifosXClient.class.getClassLoader(),
                new Class<?>[] { MifosXClient.class },
                (proxy, method, args) -> {
                    String methodName = method.getName();
                    if ("getLoanRepaymentTemplate".equals(methodName)
                            || "getSavingsTransactionTemplate".equals(methodName)) {
                        return templateResponse;
                    }
                    if ("loanRepayment".equals(methodName) || "newSavingsTransaction".equals(methodName)) {
                        captured.methodName = methodName;
                        captured.accountId = args[0];
                        captured.command = (String) args[1];
                        captured.payload = (String) args[2];
                        return MAPPER.createObjectNode().put("resourceId", 1);
                    }
                    if ("createCharge".equals(methodName)) {
                        captured.methodName = methodName;
                        captured.payload = (String) args[0];
                        return MAPPER.createObjectNode().put("resourceId", 10);
                    }
                    return MAPPER.createObjectNode();
                });
    }
}
