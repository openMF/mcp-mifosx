/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.core.convo;

import org.mifos.community.copilot.core.auth.CallContext;

/**
 * Where a finished turn is filed, so it outlives the session that had it.
 *
 * <p>{@link ConversationStore} is what the model reads, and it is gone when the gateway restarts.
 * This is the record people read: the officer coming back after signing out, and a supervisor
 * reviewing what was asked and what came back.
 *
 * <p>An implementation must not throw into the turn. The officer already has the answer by the
 * time a turn is filed, and failing to file it is not a reason to take the answer away.
 */
public interface TurnLog {

    /**
     * One turn as the officer saw it.
     *
     * @param conversationId the gateway's id for the conversation the turn belongs to
     * @param prompt         what the officer asked, or the decision they took on a card
     * @param reasoning      the model's working notes, empty when it showed none
     * @param response       what the officer was shown, including any card or error
     * @param clientId       the client on the officer's screen when they asked, if any
     */
    record Turn(String conversationId, String prompt, String reasoning, String response, Long clientId) {}

    /** File one turn under the officer whose credential is in {@code context}. */
    void record(CallContext context, Turn turn);
}
