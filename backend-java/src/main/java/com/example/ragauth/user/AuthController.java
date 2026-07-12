package com.example.ragauth.user;

import com.example.ragauth.quota.QuotaService;
import com.example.ragauth.security.UserPrincipal;
import com.example.ragauth.user.dto.AuthDtos.*;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api")
public class AuthController {

    private final AuthService authService;
    private final UserRepository userRepository;
    private final QuotaService quotaService;

    public AuthController(AuthService authService,
                         UserRepository userRepository,
                         QuotaService quotaService) {
        this.authService = authService;
        this.userRepository = userRepository;
        this.quotaService = quotaService;
    }

    @PostMapping("/auth/register")
    public AuthResponse register(@Valid @RequestBody RegisterRequest req) {
        return authService.register(req);
    }

    @PostMapping("/auth/login")
    public AuthResponse login(@Valid @RequestBody LoginRequest req) {
        return authService.login(req);
    }

    /** 当前用户信息 + 今日配额使用情况。 */
    @GetMapping("/user/me")
    public MeResponse me(@AuthenticationPrincipal UserPrincipal principal) {
        User user = userRepository.findById(principal.id())
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.UNAUTHORIZED, "用户不存在"));
        int limit = quotaService.limitFor(user);
        long used = quotaService.usedToday(user.getId());
        return new MeResponse(user.getUsername(), limit, used, Math.max(0, limit - used));
    }
}
