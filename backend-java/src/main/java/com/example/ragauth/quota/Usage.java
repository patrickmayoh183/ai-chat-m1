package com.example.ragauth.quota;

import jakarta.persistence.*;
import java.time.Instant;

/** 一次计费动作一行（如一次提问），用于统计每日用量。 */
@Entity
@Table(name = "usage_log", indexes = @Index(columnList = "userId, createdAt"))
public class Usage {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long userId;

    @Column(nullable = false)
    private String action;

    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public Usage() {}

    public Usage(Long userId, String action) {
        this.userId = userId;
        this.action = action;
    }

    public Long getId() { return id; }
    public Long getUserId() { return userId; }
    public String getAction() { return action; }
    public Instant getCreatedAt() { return createdAt; }
}
