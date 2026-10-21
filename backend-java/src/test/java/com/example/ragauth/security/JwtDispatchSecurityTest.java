package com.example.ragauth.security;

import jakarta.servlet.DispatcherType;
import jakarta.servlet.RequestDispatcher;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.autoconfigure.security.servlet.UserDetailsServiceAutoConfiguration;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.FilterChainProxy;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(controllers = JwtDispatchSecurityTest.ProbeController.class,
        excludeAutoConfiguration = UserDetailsServiceAutoConfiguration.class)
@Import({SecurityConfig.class, JwtAuthFilter.class, JwtService.class})
@ContextConfiguration(classes = JwtDispatchSecurityTest.ProbeController.class)
@TestPropertySource(properties = {
        "app.jwt.secret=" + JwtDispatchSecurityTest.TEST_SECRET,
        "app.jwt.expiration-ms=60000"
})
class JwtDispatchSecurityTest {

    static final String TEST_SECRET = "request-dispatch-regression-test-secret-only-2026";

    @Autowired MockMvc mvc;
    @Autowired JwtService jwtService;
    @Autowired FilterChainProxy securityFilterChain;

    @AfterEach
    void clearThreadContext() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void authenticatedStreamCompletesAsyncDispatchWithoutLosingIdentity() throws Exception {
        MvcResult initial = mvc.perform(get("/api/probe/stream")
                        .header("Authorization", bearer(1L, "alice")))
                .andExpect(request().asyncStarted())
                .andReturn();
        initial.getAsyncResult(5000);

        mvc.perform(asyncDispatch(initial))
                .andExpect(status().isOk())
                .andExpect(content().string("data: alice\n\ndata: [DONE]\n\n"))
                .andExpect(cookie().doesNotExist("JSESSIONID"));
        assertThat(initial.getRequest().getSession(false)).isNull();
        assertThat(SecurityContextHolder.getContext().getAuthentication()).isNull();
    }

    @ParameterizedTest
    @EnumSource(value = DispatcherType.class, names = {"ASYNC", "ERROR"})
    void sameRequestRestoresIdentityWithoutReparsingBearer(DispatcherType dispatcher) throws Exception {
        MockHttpServletRequest request = authenticatedRequest(11L, "alice");
        request.removeHeader("Authorization");
        request.setDispatcherType(dispatcher);
        if (dispatcher == DispatcherType.ERROR) {
            request.setAttribute(RequestDispatcher.ERROR_REQUEST_URI, request.getRequestURI());
            request.setRequestURI("/error");
            request.setServletPath("/error");
        }
        assertThat(SecurityContextHolder.getContext().getAuthentication()).isNull();

        AtomicReference<UserPrincipal> observed = new AtomicReference<>();
        MockHttpServletResponse response = new MockHttpServletResponse();
        securityFilterChain.doFilter(request, response, (req, res) -> observed.set(
                (UserPrincipal) SecurityContextHolder.getContext().getAuthentication().getPrincipal()));

        assertThat(response.getStatus()).isEqualTo(200);
        assertThat(observed.get()).isEqualTo(new UserPrincipal(11L, "alice"));
        assertThat(request.getSession(false)).isNull();
        assertThat(SecurityContextHolder.getContext().getAuthentication()).isNull();
    }

    @ParameterizedTest
    @EnumSource(value = DispatcherType.class, names = {"ASYNC", "ERROR"})
    void freshDispatchCannotBypassAuthenticationWithForgedErrorAttributes(DispatcherType dispatcher)
            throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/probe/principal");
        request.setServletPath("/api/probe/principal");
        request.setDispatcherType(dispatcher);
        request.setAttribute(RequestDispatcher.ERROR_REQUEST_URI, "/api/auth/login");
        MockHttpServletResponse response = new MockHttpServletResponse();
        AtomicReference<Boolean> controllerReached = new AtomicReference<>(false);

        securityFilterChain.doFilter(request, response, (req, res) -> controllerReached.set(true));

        assertThat(response.getStatus()).isEqualTo(403);
        assertThat(controllerReached.get()).isFalse();
        assertThat(request.getSession(false)).isNull();
    }

    @Test
    void newRequestNeverInheritsPreviousAuthentication() throws Exception {
        authenticatedRequest(1L, "alice");
        mvc.perform(get("/api/probe/principal"))
                .andExpect(status().isForbidden())
                .andExpect(cookie().doesNotExist("JSESSIONID"));
    }

    @Test
    void invalidAndExpiredTokensRemainForbidden() throws Exception {
        mvc.perform(get("/api/probe/principal").header("Authorization", "Bearer not-a-jwt"))
                .andExpect(status().isForbidden());
        String expired = new JwtService(TEST_SECRET, -1000).generateToken(1L, "alice");
        mvc.perform(get("/api/probe/principal").header("Authorization", "Bearer " + expired))
                .andExpect(status().isForbidden());
    }

    @Test
    void separateRequestsKeepDistinctUsersDuringRedispatch() throws Exception {
        MockHttpServletRequest alice = authenticatedRequest(1L, "alice");
        MockHttpServletRequest bob = authenticatedRequest(2L, "bob");
        for (MockHttpServletRequest request : new MockHttpServletRequest[]{alice, bob}) {
            request.removeHeader("Authorization");
            request.setDispatcherType(DispatcherType.ASYNC);
            AtomicReference<UserPrincipal> observed = new AtomicReference<>();
            securityFilterChain.doFilter(request, new MockHttpServletResponse(), (req, res) -> observed.set(
                    (UserPrincipal) SecurityContextHolder.getContext().getAuthentication().getPrincipal()));
            assertThat(observed.get()).isEqualTo(request == alice
                    ? new UserPrincipal(1L, "alice") : new UserPrincipal(2L, "bob"));
        }
    }

    @Test
    void errorPathIsNotPublicForNormalHttpRequests() throws Exception {
        mvc.perform(get("/error")).andExpect(status().isForbidden());
    }

    private MockHttpServletRequest authenticatedRequest(long id, String name) throws Exception {
        MvcResult result = mvc.perform(get("/api/probe/principal")
                        .header("Authorization", bearer(id, name)))
                .andExpect(status().isOk())
                .andExpect(content().string(name))
                .andExpect(cookie().doesNotExist("JSESSIONID"))
                .andReturn();
        assertThat(result.getRequest().getSession(false)).isNull();
        return result.getRequest();
    }

    private String bearer(long id, String name) {
        return "Bearer " + jwtService.generateToken(id, name);
    }

    @RestController
    static class ProbeController {
        @GetMapping("/api/probe/principal")
        String principal(@AuthenticationPrincipal UserPrincipal user) {
            return user.username();
        }

        @GetMapping(value = "/api/probe/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
        StreamingResponseBody stream(@AuthenticationPrincipal UserPrincipal user) {
            return output -> {
                output.write(("data: " + user.username() + "\n\ndata: [DONE]\n\n")
                        .getBytes(StandardCharsets.UTF_8));
                output.flush();
            };
        }
    }
}
