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
 * Unless required by applicable law or agreed to in writing,
 * software distributed under the License is distributed on an
 * "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 * KIND, either express or implied. See the License for the
 * specific language governing permissions and limitations
 * under the License.
 */
package org.mifos.community.ai.mcp;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mifos.community.ai.mcp.client.MifosXClient;

class LoanRepaymentTest {
    private final ObjectMapper mapper = new ObjectMapper();
    private final List<String> calls = new ArrayList<>();

    private RuntimeException lookupFailure;

    private JsonNode repay(String accountNo, String lookup) throws Exception {
        MifosXServer server = new MifosXServer();
        server.mifosXClient = (MifosXClient) Proxy.newProxyInstance(
                MifosXClient.class.getClassLoader(), new Class<?>[]{MifosXClient.class},
                (proxy, method, args) -> {
                    calls.add(method.getName() + ":" + args[0]);
                    return switch (method.getName()) {
                        case "findLoansByAccountNo" -> {
                            if (lookupFailure != null) {
                                throw lookupFailure;
                            }
                            yield lookup == null ? null : mapper.readTree(lookup);
                        }
                        case "getLoanRepaymentTemplate" -> mapper.readTree("""
                                {"paymentTypeOptions":[{"id":3,"name":"Cash"}]}
                                """);
                        case "loanRepayment" -> {
                            assertEquals("repayment", args[1]);
                            yield mapper.readTree((String) args[2]);
                        }
                        default -> throw new AssertionError(method.getName());
                    };
                });
        return server.makeLoanRepayment(accountNo, "Cash", 25.0, "10 March 2026",
                null, null, null, null, null, null, null);
    }

    @ParameterizedTest
    @ValueSource(strings = {"000042", "LN-42"})
    void usesResolvedIdForTemplateAndPayment(String accountNo) throws Exception {
        JsonNode payment = repay(accountNo, """
                {"totalFilteredRecords":1,"pageItems":[{"accountNo":"%s","id":187}]}
                """.formatted(accountNo));

        assertEquals(List.of("findLoansByAccountNo:" + accountNo,
                "getLoanRepaymentTemplate:187", "loanRepayment:187"), calls);
        assertEquals(25.0, payment.get("transactionAmount").doubleValue());
        assertEquals(3, payment.get("paymentTypeId").intValue());
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = "  ")
    void requiresAnAccountNumberBeforeLookup(String accountNo) {
        assertThrows(IllegalArgumentException.class, () -> repay(accountNo, null));
        assertEquals(List.of(), calls);
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "{\"totalFilteredRecords\":0,\"pageItems\":[]}",
        "{\"totalFilteredRecords\":1,\"pageItems\":[{\"accountNo\":\"42\",\"id\":187}]}",
        "{\"totalFilteredRecords\":2,\"pageItems\":[{\"accountNo\":\"000042\",\"id\":187}]}",
        "{\"totalFilteredRecords\":2,\"pageItems\":[{\"id\":1},{\"id\":2}]}"
    })
    void rejectsMissingOrAmbiguousMatches(String lookup) {
        assertThrows(IllegalArgumentException.class, () -> repay("000042", lookup));
        assertEquals(List.of("findLoansByAccountNo:000042"), calls);
    }

    @Test
    void rejectsMissingLoanId() {
        assertThrows(IllegalStateException.class, () -> repay("000042", """
                {"totalFilteredRecords":1,"pageItems":[{"accountNo":"000042"}]}
                """));
        assertEquals(List.of("findLoansByAccountNo:000042"), calls);
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {
        "{}",
        "{\"pageItems\":null}",
        "{\"pageItems\":{}}",
        "{\"pageItems\":[{\"accountNo\":\"000042\",\"id\":187}]}",
        "{\"totalFilteredRecords\":\"1\",\"pageItems\":[{}]}",
        "{\"totalFilteredRecords\":-1,\"pageItems\":[]}",
        "{\"totalFilteredRecords\":1,\"pageItems\":[]}",
        "{\"totalFilteredRecords\":0,\"pageItems\":[{}]}",
        "{\"totalFilteredRecords\":1,\"pageItems\":[null]}",
        "{\"totalFilteredRecords\":1,\"pageItems\":[{\"id\":187}]}"
    })
    void rejectsMalformedLookup(String lookup) {
        assertThrows(IllegalStateException.class, () -> repay("000042", lookup));
        assertEquals(List.of("findLoansByAccountNo:000042"), calls);
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "-1", "1.5", "9223372036854775808"})
    void rejectsInvalidLoanIds(String id) {
        assertThrows(IllegalStateException.class, () -> repay("000042", """
                {"totalFilteredRecords":1,"pageItems":[{"accountNo":"000042","id":%s}]}
                """.formatted(id)));
        assertEquals(List.of("findLoansByAccountNo:000042"), calls);
    }

    @Test
    void preservesLoanIdsBeyondIntegerRange() throws Exception {
        repay("000042", """
                {"totalFilteredRecords":1,"pageItems":[{"accountNo":"000042","id":2147483648}]}
                """);
        assertEquals(List.of("findLoansByAccountNo:000042",
                "getLoanRepaymentTemplate:2147483648", "loanRepayment:2147483648"), calls);
    }

    @Test
    void stopsWhenLookupFails() {
        lookupFailure = new jakarta.ws.rs.ProcessingException("Lookup timed out");
        assertSame(lookupFailure, assertThrows(jakarta.ws.rs.ProcessingException.class,
                () -> repay("000042", null)));
        assertEquals(List.of("findLoansByAccountNo:000042"), calls);
    }
}
