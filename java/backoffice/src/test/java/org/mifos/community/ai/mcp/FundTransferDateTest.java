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
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Proxy;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import org.junit.jupiter.api.parallel.ResourceLock;
import org.junit.jupiter.api.parallel.Resources;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mifos.community.ai.mcp.client.MifosXClient;

class FundTransferDateTest {

    @ParameterizedTest
    @ValueSource(strings = {"en-US", "fr-FR", "de-DE", "ja-JP"})
    @ResourceLock(Resources.LOCALE)
    void transferDateMatchesDeclaredLocale(String languageTag) throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        MifosXServer server = new MifosXServer();
        server.mifosXClient = (MifosXClient) Proxy.newProxyInstance(
                MifosXClient.class.getClassLoader(), new Class<?>[]{MifosXClient.class},
                (proxy, method, args) -> {
                    assertEquals("transferFunds", method.getName());
                    return mapper.readTree((String) args[0]);
                });

        Locale original = Locale.getDefault(Locale.Category.FORMAT);
        LocalDate before = LocalDate.now();
        try {
            Locale.setDefault(Locale.Category.FORMAT, Locale.forLanguageTag(languageTag));
            JsonNode payload = server.transferFunds(1, 2, "1", "3", 1, 4, 1, 5, 25.0, null);

            assertEquals("en", payload.path("locale").asText());
            assertEquals("dd MMMM yyyy", payload.path("dateFormat").asText());
            DateTimeFormatter english = DateTimeFormatter.ofPattern("dd MMMM yyyy", Locale.ENGLISH);
            String date = payload.path("transferDate").asText();
            // The call can cross midnight.
            assertTrue(date.equals(before.format(english)) || date.equals(LocalDate.now().format(english)), date);
        } finally {
            Locale.setDefault(Locale.Category.FORMAT, original);
        }
    }
}
