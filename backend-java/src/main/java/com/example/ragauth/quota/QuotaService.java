package com.example.ragauth.quota;

import com.example.ragauth.user.User;
import com.example.ragauth.user.UserRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

@Service
public class QuotaService {

    private final UsageRepository usageRepository;
    private final UserRepository userRepository;
    private final int defaultDailyLimit;

    public QuotaService(UsageRepository usageRepository,
                        UserRepository userRepository,
                        @Value("${app.quota.daily-limit}") int defaultDailyLimit) {
        this.usageRepository = usageRepository;
        this.userRepository = userRepository;
        this.defaultDailyLimit = defaultDailyLimit;
    }

    private Instant startOfToday() {
        return LocalDate.now().atStartOfDay(ZoneId.systemDefault()).toInstant();
    }

    public int limitFor(User user) {
        return user.getDailyLimit() != null ? user.getDailyLimit() : defaultDailyLimit;
    }

    public long usedToday(Long userId) {
        return usageRepository.countByUserIdAndCreatedAtAfter(userId, startOfToday());
    }

    /** 校验是否超额，超额抛 429。 */
    public void checkQuota(Long userId) {
        User user = userRepository.findById(userId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.UNAUTHORIZED, "用户不存在"));
        if (usedToday(userId) >= limitFor(user)) {
            throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "今日提问配额已用完");
        }
    }

    /** 记录一次用量。 */
    public void consume(Long userId, String action) {
        usageRepository.save(new Usage(userId, action));
    }
}
