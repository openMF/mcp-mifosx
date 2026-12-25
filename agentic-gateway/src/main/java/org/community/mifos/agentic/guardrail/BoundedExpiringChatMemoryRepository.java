package org.community.mifos.agentic.guardrail;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.ai.chat.memory.ChatMemoryRepository;
import org.springframework.ai.chat.messages.Message;

/**
 * Heap-bounded, TTL-expiring, LRU-evicting {@link ChatMemoryRepository}.
 *
 * <p>Caps total retained conversation IDs and expires idle conversations so
 * distinct conversation keys cannot accumulate indefinitely and exhaust JVM heap.
 */
public class BoundedExpiringChatMemoryRepository implements ChatMemoryRepository {

    private final int maxConversations;
    private final Duration ttl;
    private final Clock clock;
    private final LinkedHashMap<String, Entry> store;

    private record Entry(List<Message> messages, Instant expiresAt) {}

    public BoundedExpiringChatMemoryRepository(int maxConversations, Duration ttl) {
        this(maxConversations, ttl, Clock.systemUTC());
    }

    public BoundedExpiringChatMemoryRepository(int maxConversations, Duration ttl, Clock clock) {
        if (maxConversations < 1) {
            throw new IllegalArgumentException("maxConversations must be >= 1");
        }
        if (ttl == null || ttl.isNegative() || ttl.isZero()) {
            throw new IllegalArgumentException("ttl must be positive");
        }
        this.maxConversations = maxConversations;
        this.ttl = ttl;
        this.clock = clock;
        // accessOrder=true maintains LRU order
        this.store = new LinkedHashMap<>(16, 0.75f, true);
    }

    @Override
    public synchronized List<String> findConversationIds() {
        evictExpired();
        return new ArrayList<>(store.keySet());
    }

    @Override
    public synchronized List<Message> findByConversationId(String conversationId) {
        if (conversationId == null) {
            return List.of();
        }
        Entry entry = store.get(conversationId);
        if (entry == null) {
            return List.of();
        }
        if (clock.instant().isAfter(entry.expiresAt())) {
            store.remove(conversationId);
            return List.of();
        }
        return new ArrayList<>(entry.messages());
    }

    @Override
    public synchronized void saveAll(String conversationId, List<Message> messages) {
        if (conversationId == null || conversationId.isBlank()) {
            return;
        }
        Instant now = clock.instant();
        evictExpired(now);
        store.put(conversationId, new Entry(List.copyOf(messages), now.plus(ttl)));
        while (store.size() > maxConversations) {
            Iterator<String> it = store.keySet().iterator();
            if (it.hasNext()) {
                it.next();
                it.remove();
            }
        }
    }

    @Override
    public synchronized void deleteByConversationId(String conversationId) {
        if (conversationId != null) {
            store.remove(conversationId);
        }
    }

    private void evictExpired() {
        evictExpired(clock.instant());
    }

    private void evictExpired(Instant now) {
        Iterator<Map.Entry<String, Entry>> it = store.entrySet().iterator();
        while (it.hasNext()) {
            if (now.isAfter(it.next().getValue().expiresAt())) {
                it.remove();
            }
        }
    }
}
