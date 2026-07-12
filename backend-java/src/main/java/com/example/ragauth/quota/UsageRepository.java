package com.example.ragauth.quota;

import org.springframework.data.jpa.repository.JpaRepository;
import java.time.Instant;

public interface UsageRepository extends JpaRepository<Usage, Long> {
    long countByUserIdAndCreatedAtAfter(Long userId, Instant since);
}
