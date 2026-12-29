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

import static org.junit.jupiter.api.Assertions.assertFalse;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mifos.community.ai.mcp.client.MifosXClient;

/**
 * newSavingsAccountApplication sent the lock-in as "", and Fineract uses a lock-in in the request over the lock-in of
 * the product. So an account of a product with a lock-in was opened without one. The tool now leaves the lock-in out,
 * and Fineract takes it from the product. Sending the lock-in of the template does not work: Fineract checks the
 * lock-in of the request against the range of the type (0 to 3), so a lock-in of 6 months is refused.
 */
class NewSavingsAccountLockinTest {

    // The parts of GET savingsaccounts/template that the tool reads, for a product locked for 6 months.
    private static final String TEMPLATE = """
            {"nominalAnnualInterestRate": 1.5,
             "interestCompoundingPeriodType": {"id": 1}, "interestPostingPeriodType": {"id": 4},
             "interestCalculationType": {"id": 1}, "interestCalculationDaysInYearType": {"id": 365},
             "withdrawalFeeForTransfers": false, "allowOverdraft": false, "enforceMinRequiredBalance": false,
             "lockinPeriodFrequency": 6,
             "lockinPeriodFrequencyType": {"id": 2, "code": "savings.lockin.savingsPeriodFrequencyType.months",
                                           "value": "Months"},
             "charges": []}
            """;

    private final List<String> sent = new ArrayList<>();

    @Test
    void leavesTheLockinToTheProduct() throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        JsonNode template = mapper.readTree(TEMPLATE);
        MifosXServer server = new MifosXServer();
        server.mapper = mapper;
        server.mifosXClient = (MifosXClient) Proxy.newProxyInstance(MifosXClient.class.getClassLoader(),
                new Class<?>[] {MifosXClient.class}, (proxy, method, args) -> switch (method.getName()) {
                    case "getTemplateSavingsAccount" -> template;
                    case "newSavingAccountApplication" -> {
                        sent.add((String) args[0]);
                        yield mapper.readTree("{\"savingsId\": 32}");
                    }
                    default -> throw new UnsupportedOperationException(method.getName());
                });
        server.newSavingsAccountApplication(5, 9, null);

        JsonNode body = mapper.readTree(sent.get(0));
        assertFalse(body.has("lockinPeriodFrequency"), body.toString());
        assertFalse(body.has("lockinPeriodFrequencyType"), body.toString());
    }
}
