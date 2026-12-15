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

/**
 * Fineract {@code PortfolioAccountType}: 1 is a loan, 2 is a savings account.
 */
public final class AccountTransferTypes {

    private AccountTransferTypes() {
    }

    public static void check(String fromAccountType, Integer toAccountType) {
        if (!"1".equals(fromAccountType) && !"2".equals(fromAccountType)) {
            throw new IllegalArgumentException(
                    "fromAccountType must be \"1\" for a loan or \"2\" for a savings account, not \""
                            + fromAccountType + "\".");
        }
        if (toAccountType == null || (toAccountType != 1 && toAccountType != 2)) {
            throw new IllegalArgumentException(
                    "toAccountType must be 1 for a loan or 2 for a savings account, not " + toAccountType + ".");
        }
    }
}
