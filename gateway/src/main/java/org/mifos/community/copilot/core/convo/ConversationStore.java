/**
 * Copyright since 2026 Mifos Initiative
 *
 * This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
 * If a copy of the MPL was not distributed with this file, You can obtain one at
 * http://mozilla.org/MPL/2.0/.
 */
package org.mifos.community.copilot.core.convo;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * In-memory conversation state, namespaced by the caller's security fingerprint so no user or
 * tenant can ever read another's turns (the cross-user thread-bleed failure mode is designed out).
 * Retains up to {@link #MAX_MESSAGES} OpenAI-style messages per conversation,
 * keeping assistant tool calls and their results together at the eviction boundary.
 *
 * <p>This is what the model reads, and it does not survive a restart. The durable record of each
 * turn, which people read, is filed through {@link TurnLog}.
 */
public final class ConversationStore {

    private static final int MAX_MESSAGES = 40;
    // A batch needs one assistant message and one result per tool call.
    public static final int MAX_TOOL_CALLS_PER_BATCH = MAX_MESSAGES - 1;
    private static final int MAX_CONVERSATIONS_PER_USER = 20;

    /** fingerprint -> conversationId -> messages */
    private final Map<String, Map<String, List<Map<String, Object>>>> store = new ConcurrentHashMap<>();

    /** Returns the existing conversation or starts one; never crosses fingerprints. */
    public String resolve(String fingerprint, String conversationId) {
        Map<String, List<Map<String, Object>>> conversations = userStore(fingerprint);
        // The inner LinkedHashMap is NOT thread-safe; the same officer can run concurrent
        // turns (two tabs, chat + decision), so every access locks the per-user map.
        synchronized (conversations) {
            if (conversationId != null && conversations.containsKey(conversationId)) {
                return conversationId;
            }
            String id = "conv-" + UUID.randomUUID();
            conversations.put(id, new ArrayList<>());
            if (conversations.size() > MAX_CONVERSATIONS_PER_USER) {
                String oldest = conversations.keySet().iterator().next();
                conversations.remove(oldest);
            }
            return id;
        }
    }

    /**
     * The conversation so far, as a snapshot.
     *
     * <p>Copy under the same lock used by {@link #append} so a reader sees a stable
     * list while another turn adds messages and evicts older ones.
     */
    public List<Map<String, Object>> messages(String fingerprint, String conversationId) {
        Map<String, List<Map<String, Object>>> conversations = userStore(fingerprint);
        List<Map<String, Object>> messages;
        synchronized (conversations) {
            messages = conversations.get(conversationId);
        }
        if (messages == null) {
            return new ArrayList<>();
        }
        synchronized (messages) {
            return new ArrayList<>(messages);
        }
    }

    public void append(String fingerprint, String conversationId, Map<String, Object> message) {
        append(fingerprint, conversationId, message, false);
    }

    /** Record a decision, updating the existing result if the officer retried the same card. */
    public void recordApprovalResult(String fingerprint, String conversationId, Map<String, Object> message) {
        append(fingerprint, conversationId, message, true);
    }

    private void append(String fingerprint, String conversationId, Map<String, Object> message,
            boolean approvalResult) {
        Map<String, List<Map<String, Object>>> conversations = userStore(fingerprint);
        List<Map<String, Object>> messages;
        synchronized (conversations) {
            messages = conversations.computeIfAbsent(conversationId, (id) -> new ArrayList<>());
        }
        synchronized (messages) {
            if (approvalResult) {
                Object callId = message.get("tool_call_id");
                int previousResult = -1;
                boolean hasCall = false;
                for (int i = messages.size() - 1; i >= 0; i--) {
                    Map<String, Object> entry = messages.get(i);
                    if (entry.get("tool_calls") instanceof List<?> calls) {
                        hasCall = calls.stream().anyMatch(call ->
                                call instanceof Map<?, ?> fields && callId.equals(fields.get("id")));
                        break;
                    }
                    if (callId.equals(entry.get("tool_call_id"))) {
                        previousResult = i;
                    }
                }
                if (!hasCall) {
                    return; // The original call is no longer in history.
                }
                if (previousResult >= 0) {
                    messages.set(previousResult, message);
                    return;
                }
            }
            messages.add(message);
            int cutoff = messages.size() - MAX_MESSAGES;
            if (cutoff > 0) {
                // Results directly follow their assistant tool_calls message. If the
                // cutoff falls inside the results, remove the rest of that batch too.
                while (cutoff < messages.size() && "tool".equals(messages.get(cutoff).get("role"))) {
                    cutoff++;
                }
                messages.subList(0, cutoff).clear();
            }
        }
    }

    private Map<String, List<Map<String, Object>>> userStore(String fingerprint) {
        return store.computeIfAbsent(fingerprint, (key) -> new LinkedHashMap<>());
    }
}
