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

import org.junit.jupiter.api.Test;

class FamilyMemberFlagsTest {

    @Test
    void omittedDependentIsFalseInsteadOfCrashing() {
        assertEquals("false", FamilyMemberFlags.dependent(null));
        assertEquals("false", FamilyMemberFlags.dependent(""));
    }

    @Test
    void recognizesTheTwoAcceptedWords() {
        assertEquals("true", FamilyMemberFlags.dependent("dependent"));
        assertEquals("true", FamilyMemberFlags.dependent("Dependent"));
        assertEquals("true", FamilyMemberFlags.dependent("is dependent"));
        assertEquals("true", FamilyMemberFlags.dependent("IS DEPENDENT"));
    }

    @Test
    void otherWordsStayFalse() {
        assertEquals("false", FamilyMemberFlags.dependent("true"));
        assertEquals("false", FamilyMemberFlags.dependent("no"));
        assertEquals("false", FamilyMemberFlags.dependent("spouse"));
    }
}
