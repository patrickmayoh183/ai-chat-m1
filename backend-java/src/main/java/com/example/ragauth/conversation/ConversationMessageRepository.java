package com.example.ragauth.conversation;

import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface ConversationMessageRepository extends JpaRepository<ConversationMessage, Long> {
    List<ConversationMessage> findByConversationIdOrderByIdAsc(Long conversationId);
    void deleteByConversationId(Long conversationId);
}
