package com.example.ragauth.user.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** 认证相关的请求/响应 DTO。 */
public class AuthDtos {

    public record RegisterRequest(
            @NotBlank @Size(min = 3, max = 32) String username,
            @NotBlank @Size(min = 6, max = 64) String password) {
    }

    public record LoginRequest(
            @NotBlank String username,
            @NotBlank String password) {
    }

    public record AuthResponse(String token, String username) {
    }

    public record MeResponse(String username, int dailyLimit, long usedToday, long remaining) {
    }
}
