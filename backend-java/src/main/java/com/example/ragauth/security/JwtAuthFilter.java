package com.example.ragauth.security;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.lang.NonNull;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.AuthorityUtils;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;

@Component
public class JwtAuthFilter extends OncePerRequestFilter {

    private final JwtService jwtService;
    private final SecurityContextRepository securityContextRepository;

    public JwtAuthFilter(JwtService jwtService, SecurityContextRepository securityContextRepository) {
        this.jwtService = jwtService;
        this.securityContextRepository = securityContextRepository;
    }

    @Override
    protected void doFilterInternal(
            @NonNull HttpServletRequest request,
            @NonNull HttpServletResponse response,
            @NonNull FilterChain filterChain) throws ServletException, IOException {

        String header = request.getHeader("Authorization");
        if (header != null && header.startsWith("Bearer ")) {
            String token = header.substring(7);
            UserPrincipal principal;
            try {
                principal = jwtService.parse(token);
            } catch (Exception ignored) {
                // token 非法/过期：不设置认证，后续按未登录处理
                filterChain.doFilter(request, response);
                return;
            }
            var auth = new UsernamePasswordAuthenticationToken(
                    principal, null, AuthorityUtils.NO_AUTHORITIES);
            var context = SecurityContextHolder.createEmptyContext();
            context.setAuthentication(auth);
            SecurityContextHolder.setContext(context);
            // SecurityContextHolderFilter 只加载、不自动保存。流式响应结束后
            // 的 ASYNC/ERROR 派发需从当前请求恢复身份，否则会再次鉴权失败。
            securityContextRepository.saveContext(context, request, response);
        }
        filterChain.doFilter(request, response);
    }
}
