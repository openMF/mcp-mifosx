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

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mifos.community.ai.mcp.client.MifosXClient;

/**
 * newSavingsAccountApplication always sent an empty externalId, so the external ID the agent gave was lost. It also
 * read the interest rate of the product with asInt(), so a product at 2.5 percent opened an account at 2 percent.
 * The fields that are not set still go to Fineract as "", without changing the external ID.
 */
class NewSavingsAccountApplicationTest {

    // The parts of GET savingsaccounts/template that the tool reads, for a product at 2.5 percent.
    private static final String TEMPLATE = """
            {"nominalAnnualInterestRate": 2.5,
             "interestCompoundingPeriodType": {"id": 1}, "interestPostingPeriodType": {"id": 4},
             "interestCalculationType": {"id": 1}, "interestCalculationDaysInYearType": {"id": 365},
             "withdrawalFeeForTransfers": false, "allowOverdraft": false, "enforceMinRequiredBalance": false,
             "charges": []}
            """;

    private final List<String> sent = new ArrayList<>();

    private JsonNode apply(String externalId) throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        JsonNode template = mapper.readTree(TEMPLATE);
        MifosXServer server = new MifosXServer();
        server.mapper = mapper;
        server.mifosXClient = (MifosXClient) Proxy.newProxyInstance(MifosXClient.class.getClassLoader(),
                new Class<?>[] {MifosXClient.class}, (proxy, method, args) -> switch (method.getName()) {
                    case "getTemplateSavingsAccount" -> template;
                    case "newSavingAccountApplication" -> {
                        sent.add((String) args[0]);
                        yield mapper.readTree("{\"savingsId\": 26}");
                    }
                    default -> throw new UnsupportedOperationException(method.getName());
                });
        server.newSavingsAccountApplication(5, 7, externalId);
        return mapper.readTree(sent.get(0));
    }

    @Test
    void sendsTheExternalIdThatIsGiven() throws Exception {
        assertEquals("MCP-SAV-1", apply("MCP-SAV-1").get("externalId").asText());
    }

    @Test
    void sendsAnEmptyExternalIdWhenNoneIsGiven() throws Exception {
        assertEquals("", apply(null).get("externalId").asText());
    }

    @Test
    void keepsAnExternalIdWithNullInIt() throws Exception {
        assertEquals("MCP:null-1", apply("MCP:null-1").get("externalId").asText());
    }

    @Test
    void sendsAnEmptyStringForAFieldThatIsNotSet() throws Exception {
        assertEquals("\"\"", apply(null).get("fieldOfficerId").toString());
    }

    @Test
    void keepsTheDecimalsOfTheInterestRate() throws Exception {
        assertEquals(2.5, apply(null).get("nominalAnnualInterestRate").asDouble());
    }
}
