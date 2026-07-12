package com.example.ragauth.conversation;

import jakarta.persistence.*;
import java.time.Instant;

/** 对话中的一条消息（user / assistant）。 */
@Entity
@Table(name = "conv_messages", indexes = @Index(columnList = "conversationId, id"))
public class ConversationMessage {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long conversationId;

    @Column(nullable = false, length = 16)
    private String role;   // user | assistant

    @Column(nullable = false, columnDefinition = "text")
    private String content;

    // 助手消息的来源，存 JSON 字符串；可空
    @Column(columnDefinition = "text")
    private String sources;

    // 追问改写后的问题；可空
    @Column(length = 500)
    private String rewritten;

    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public Long getId() { return id; }
    public Long getConversationId() { return conversationId; }
    public void setConversationId(Long conversationId) { this.conversationId = conversationId; }
    public String getRole() { return role; }
    public void setRole(String role) { this.role = role; }
    public String getContent() { return content; }
    public void setContent(String content) { this.content = content; }
    public String getSources() { return sources; }
    public void setSources(String sources) { this.sources = sources; }
    public String getRewritten() { return rewritten; }
    public void setRewritten(String rewritten) { this.rewritten = rewritten; }
    public Instant getCreatedAt() { return createdAt; }
    public void setCreatedAt(Instant createdAt) { this.createdAt = createdAt; }
}
