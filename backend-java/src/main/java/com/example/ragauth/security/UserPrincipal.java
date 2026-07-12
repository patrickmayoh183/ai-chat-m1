package com.example.ragauth.security;

/** 存入 SecurityContext 的当前登录用户信息。 */
public record UserPrincipal(Long id, String username) {
}
