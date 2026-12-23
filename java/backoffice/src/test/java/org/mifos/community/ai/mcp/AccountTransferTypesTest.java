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

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.Method;
import java.lang.reflect.Parameter;

import org.junit.jupiter.api.Test;

import io.quarkiverse.mcp.server.ToolArg;

/**
 * transferFunds told the model that 1 was savings and 2 was a loan. Fineract's
 * PortfolioAccountType is the other way around, and the tool description already said so.
 */
class AccountTransferTypesTest {

    @Test
    void acceptsLoanAndSavingsInEitherDirection() {
        assertDoesNotThrow(() -> AccountTransferTypes.check("1", 2));
        assertDoesNotThrow(() -> AccountTransferTypes.check("2", 1));
    }

    @Test
    void rejectsASourceTypeThatIsNotAPortfolioAccount() {
        IllegalArgumentException error = assertThrows(IllegalArgumentException.class,
                () -> AccountTransferTypes.check("savings", 2));
        assertTrue(error.getMessage().contains("fromAccountType"), error.getMessage());
        assertTrue(error.getMessage().contains("loan"), error.getMessage());
    }

    @Test
    void rejectsAMissingOrUnknownDestinationType() {
        assertThrows(IllegalArgumentException.class, () -> AccountTransferTypes.check("1", null));
        IllegalArgumentException error = assertThrows(IllegalArgumentException.class,
                () -> AccountTransferTypes.check("2", 3));
        assertTrue(error.getMessage().contains("toAccountType"), error.getMessage());
    }

    @Test
    void argumentTextMatchesFineractNotTheOldSwap() throws Exception {
        Method method = MifosXServer.class.getDeclaredMethod("transferFunds", Integer.class, Integer.class,
                String.class, String.class, Integer.class, Integer.class, Integer.class, Integer.class, Double.class,
                String.class);
        Parameter[] parameters = method.getParameters();
        String from = parameters[2].getAnnotation(ToolArg.class).description();
        String to = parameters[6].getAnnotation(ToolArg.class).description();

        assertTrue(from.contains("\"1\" for a loan"), from);
        assertTrue(from.contains("\"2\" for a savings account"), from);
        assertFalse(from.contains("for savings, \"2\" for loans"), from);

        assertTrue(to.contains("1 for a loan"), to);
        assertTrue(to.contains("2 for a savings account"), to);
        assertFalse(to.contains("1 for savings"), to);
    }
}
