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
        assertEquals(1, ((Integer) captured.accountId).intValue());
        JsonNode payloadJson = MAPPER.readTree(captured.payload);
        String capturedEndpoint = "loans/" + captured.accountId + "/transactions?command=" + captured.command;
        List<String> violations = contractViolations(
                operationsNode.get("loan.repayment"),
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
        List<String> violations = contractViolations(
                operationsNode.get("charge.create"),
                "charges",
                payloadJson,
                Map.of());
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
        assertEquals(8, ((Integer) captured.accountId).intValue());
        JsonNode payloadJson = MAPPER.readTree(captured.payload);
        String capturedEndpoint = "savingsaccounts/" + captured.accountId + "/transactions?command=" + captured.command;
        List<String> violations = contractViolations(
                operationsNode.get(operationName),
                capturedEndpoint,
                payloadJson,
                Map.of("paymentTypeId", 4));
        assertTrue(violations.isEmpty(), "Violations found: " + violations);
    }

    // --- The evaluator must report bad payloads, or the checks above prove nothing ---

    @Test
    @DisplayName("evaluator: a loan charge without chargePaymentMode is reported once")
    void testLoanChargeWithoutPaymentModeIsReported() {
        ObjectNode charge = chargePayload(1, 2, 1);
        assertEquals(List.of("chargePaymentMode: required by Fineract, not sent"), chargeViolations(charge));

        charge.putNull("chargePaymentMode");
        assertEquals(List.of("chargePaymentMode: required by Fineract, not sent"), chargeViolations(charge));

        charge.put("chargePaymentMode", 0);
        assertEquals(List.of(), chargeViolations(charge));
    }

    @Test
    @DisplayName("evaluator: wrong codes, unknown fields, and blank required fields are reported")
    void testBadChargeFieldsAreReported() {
        assertEquals(
                List.of("chargeTimeType=8: Fineract only accepts [2,3,4,5,6,7,10,11,16]"),
                chargeViolations(chargePayload(2, 8, 1)));
        assertEquals(
                List.of("dueDate: not a parameter Fineract accepts here"),
                chargeViolations(chargePayload(2, 5, 1).put("dueDate", "10 June 2025")));
        assertEquals(
                List.of("name: required by Fineract, not sent"),
                chargeViolations(chargePayload(2, 5, 1).put("name", "  ")));
    }

    @Test
    @DisplayName("evaluator: a wrong endpoint and tenant ids the user did not choose are reported")
    void testWrongEndpointAndTenantIdsAreReported() {
        ObjectNode deposit = MAPPER.createObjectNode();
        deposit.put("transactionDate", "10 June 2025");
        deposit.put("transactionAmount", 50);
        deposit.put("paymentTypeId", 1);
        JsonNode operation = operationsNode.get("savings.deposit");
        String endpoint = "savingsaccounts/8/transactions?command=deposit";

        assertEquals(List.of(), contractViolations(operation, endpoint, deposit, Map.of("paymentTypeId", 1)));
        assertEquals(1, contractViolations(operation, endpoint, deposit, Map.of("paymentTypeId", 4)).size());
        assertEquals(1, contractViolations(operation, endpoint, deposit, Map.of()).size());
        assertEquals(1, contractViolations(
                operation, endpoint.replace("deposit", "withdrawal"), deposit, Map.of("paymentTypeId", 1)).size());
    }

    @Test
    @DisplayName("evaluator: a forbidden_when field may be blank but not set")
    void testForbiddenWhenAllowsBlank() throws Exception {
        JsonNode operation = MAPPER.readTree("""
                {"path": "charges", "allowed": ["chargeTimeType", "feeOnMonthDay"],
                 "forbidden_when": [{"if": {"chargeTimeType": 11}, "field": "feeOnMonthDay", "message": "must be blank"}]}""");
        ObjectNode weekly = MAPPER.createObjectNode().put("chargeTimeType", 11);

        assertEquals(List.of(), contractViolations(operation, "charges", weekly, Map.of()));
        assertEquals(List.of(), contractViolations(operation, "charges", weekly.put("feeOnMonthDay", "  "), Map.of()));
        assertEquals(
                List.of("must be blank"),
                contractViolations(operation, "charges", weekly.put("feeOnMonthDay", "01 January"), Map.of()));
    }

    private static ObjectNode chargePayload(int appliesTo, int timeType, int calcType) {
        ObjectNode node = MAPPER.createObjectNode();
        node.put("name", "Contract fee");
        node.put("amount", 10);
        node.put("currencyCode", "USD");
        node.put("chargeAppliesTo", appliesTo);
        node.put("chargeTimeType", timeType);
        node.put("chargeCalculationType", calcType);
        return node;
    }

    private static List<String> chargeViolations(JsonNode payload) {
        return contractViolations(operationsNode.get("charge.create"), "charges", payload, Map.of());
    }

    // --- Shared contract evaluator, based on python/tests/test_fineract_contract.py ---

    private static List<String> contractViolations(
            JsonNode operation, String endpoint, JsonNode payload, Map<String, Object> chosenTenantIds) {
        assertNotNull(operation, "operation must be present in write_contract.json");
        List<String> violations = new ArrayList<>();
        checkEndpoint(operation, endpoint, violations);
        checkAllowedAndForbidden(operation, payload, violations);
        checkForbiddenWhen(operation, payload, violations);
        checkRequired(operation, payload, violations);
        checkOneOfWhen(operation, payload, violations);
        checkTenantIds(operation, payload, chosenTenantIds, violations);
        return violations;
    }

    private static void checkEndpoint(JsonNode operation, String endpoint, List<String> violations) {
        String expected = operation.path("path").asText();
        if (operation.has("command")) {
            expected += "?command=" + operation.path("command").asText();
        }
        String regex = Pattern.quote(expected).replace("{id}", "\\E\\d+\\Q");
        if (!Pattern.matches(regex, endpoint)) {
            violations.add("posted to '" + endpoint + "', expected '" + expected + "'");
        }
    }

    private static void checkAllowedAndForbidden(JsonNode operation, JsonNode payload, List<String> violations) {
        Set<String> allowed = new HashSet<>();
        operation.path("allowed").forEach(field -> allowed.add(field.asText()));
        payload.fieldNames().forEachRemaining(field -> {
            if (!allowed.contains(field)) {
                violations.add(field + ": not a parameter Fineract accepts here");
            }
        });
        operation.path("forbidden").fields().forEachRemaining(entry -> {
            if (payload.has(entry.getKey())) {
                violations.add(entry.getKey() + ": " + entry.getValue().asText());
            }
        });
    }

    private static void checkForbiddenWhen(JsonNode operation, JsonNode payload, List<String> violations) {
        for (JsonNode rule : operation.path("forbidden_when")) {
            String field = rule.path("field").asText();
            if (matchesCondition(rule.get("if"), payload) && !isMissingOrBlank(payload.get(field))) {
                violations.add(rule.path("message").asText(field + ": forbidden when " + rule.get("if")));
            }
        }
    }

    private static void checkRequired(JsonNode operation, JsonNode payload, List<String> violations) {
        for (JsonNode rule : operation.path("required_when")) {
            if (matchesCondition(rule.get("if"), payload)) {
                List<String> missing = missingFields(rule.path("then"), payload);
                if (!missing.isEmpty() && rule.hasNonNull("message")) {
                    missing = List.of(rule.get("message").asText());
                }
                violations.addAll(missing);
            }
        }
        violations.addAll(missingFields(operation.path("required"), payload));
    }

    private static List<String> missingFields(JsonNode fields, JsonNode payload) {
        List<String> missing = new ArrayList<>();
        for (JsonNode field : fields) {
            if (isMissingOrBlank(payload.get(field.asText()))) {
                missing.add(field.asText() + ": required by Fineract, not sent");
            }
        }
        return missing;
    }

    private static void checkOneOfWhen(JsonNode operation, JsonNode payload, List<String> violations) {
        for (JsonNode rule : operation.path("one_of_when")) {
            String field = rule.path("field").asText();
            // A null is left to the required rules, so it is not reported twice
            if (matchesCondition(rule.get("if"), payload) && payload.hasNonNull(field)
                    && !isInArray(payload.get(field), rule.path("in"))) {
                violations.add(field + "=" + payload.get(field) + ": Fineract only accepts " + rule.path("in"));
            }
        }
    }

    private static void checkTenantIds(
            JsonNode operation, JsonNode payload, Map<String, Object> chosenTenantIds, List<String> violations) {
        for (JsonNode tenantId : operation.path("tenant_ids")) {
            String field = tenantId.asText();
            Object chosen = chosenTenantIds.get(field);
            if (chosen == null && payload.has(field)) {
                violations.add(field + "=" + payload.get(field) + ": a tenant-specific id the user never chose");
            } else if (chosen != null && !payload.hasNonNull(field)) {
                violations.add(field + ": selected tenant id '" + chosen + "' was omitted from payload");
            } else if (chosen != null && !payload.get(field).asText().equals(String.valueOf(chosen))) {
                violations.add(field + "=" + payload.get(field) + ": the user chose '" + chosen + "'");
            }
        }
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
