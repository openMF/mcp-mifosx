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
import static org.junit.jupiter.api.Assertions.assertFalse;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mifos.community.ai.mcp.client.MifosXClient;

/**
 * newLoanAccountApplication sent allowPartialPeriodInterestCalcualtion, which Fineract has rejected
 * as an unsupported parameter since FINERACT-2206, so every call failed. It also kept the product's
 * loan term when numberOfRepayments or repaymentEvery was given, and Fineract rejects a term that is
 * not numberOfRepayments x repaymentEvery.
 */
class NewLoanAccountApplicationTest {

    // The parts of GET loans/template that the tool reads, for a product with 4 monthly repayments.
    private static final String TEMPLATE = """
            {"product": {"id": 1, "allowAttributeOverrides": {"repaymentEvery": %s}},
             "principal": 1000.0,
             "termFrequency": 4, "termPeriodFrequencyType": {"id": 2},
             "numberOfRepayments": 4, "repaymentEvery": 1, "repaymentFrequencyType": {"id": 2},
             "interestRatePerPeriod": 1.0, "interestRateFrequencyType": {"id": 2},
             "amortizationType": {"id": 1}, "interestType": {"id": 0}, "interestCalculationPeriodType": {"id": 1},
             "isEqualAmortization": false, "isTopup": false,
             "transactionProcessingStrategyCode": "mifos-standard-strategy",
             "expectedDisbursementDate": [2026, 12, 29]}
            """;

    private final List<String> sent = new ArrayList<>();

    private MifosXServer server(boolean productAllowsOtherRepaymentEvery) throws Exception {
        ObjectMapper mapper = new ObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
        JsonNode template = mapper.readTree(TEMPLATE.formatted(productAllowsOtherRepaymentEvery));
        MifosXServer server = new MifosXServer();
        server.mapper = mapper;
        server.mifosXClient = (MifosXClient) Proxy.newProxyInstance(MifosXClient.class.getClassLoader(),
                new Class<?>[] {MifosXClient.class}, (proxy, method, args) -> switch (method.getName()) {
                    case "getLoanProductApplicationTemplate" -> template;
                    case "newLoanAccountApplication" -> {
                        sent.add((String) args[0]);
                        yield mapper.readTree("{\"loanId\": 6}");
                    }
                    default -> throw new UnsupportedOperationException(method.getName());
                });
        return server;
    }

    private JsonNode apply(Integer numberOfRepayments, Integer repaymentEvery) throws Exception {
        return apply(true, numberOfRepayments, repaymentEvery);
    }

    private JsonNode apply(boolean productAllowsOtherRepaymentEvery, Integer numberOfRepayments, Integer repaymentEvery)
            throws Exception {
        server(productAllowsOtherRepaymentEvery)
                .newLoanAccountApplication(5, "Individual", 1, null, numberOfRepayments, null, repaymentEvery);
        return new ObjectMapper().readTree(sent.get(0));
    }

    @Test
    void doesNotSendTheMisspelledPartialPeriodField() throws Exception {
        JsonNode body = apply(null, null);
        assertFalse(body.has("allowPartialPeriodInterestCalcualtion"), body.toString());
    }

    @Test
    void keepsTheProductTermWithoutTheOptionalArguments() throws Exception {
        JsonNode body = apply(null, null);
        assertEquals(4, body.get("numberOfRepayments").asInt());
        assertEquals(1, body.get("repaymentEvery").asInt());
        assertEquals(4, body.get("loanTermFrequency").asInt());
    }

    @Test
    void sendsTheTermOfTheGivenNumberOfRepayments() throws Exception {
        JsonNode body = apply(6, null);
        assertEquals(6, body.get("numberOfRepayments").asInt());
        assertEquals(6, body.get("loanTermFrequency").asInt());
    }

    @Test
    void sendsTheTermOfTheGivenRepaymentInterval() throws Exception {
        JsonNode body = apply(null, 2);
        assertEquals(2, body.get("repaymentEvery").asInt());
        assertEquals(8, body.get("loanTermFrequency").asInt());
    }

    @Test
    void keepsTheProductRepaymentIntervalWhenTheProductDoesNotAllowAnother() throws Exception {
        // Fineract uses the product's repaymentEvery then, so the term must follow it.
        JsonNode body = apply(false, null, 2);
        assertEquals(1, body.get("repaymentEvery").asInt());
        assertEquals(4, body.get("loanTermFrequency").asInt());
    }
}
