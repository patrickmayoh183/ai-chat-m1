package com.example.ragauth.security;

import com.example.ragauth.proxy.AiProxyController;
import com.example.ragauth.quota.QuotaService;
import com.sun.net.httpserver.HttpServer;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.Filter;
import jakarta.servlet.RequestDispatcher;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration;
import org.springframework.boot.autoconfigure.orm.jpa.HibernateJpaAutoConfiguration;
import org.springframework.boot.autoconfigure.data.jpa.JpaRepositoriesAutoConfiguration;
import org.springframework.boot.autoconfigure.security.servlet.UserDetailsServiceAutoConfiguration;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.boot.web.servlet.error.ErrorController;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.EnumSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;

/**
 * Uses real HTTP and embedded Tomcat: MockMvc's asyncDispatch alone does not
 * reproduce the container's final ASYNC/ERROR security-filter dispatches.
 * All upstream traffic stays on loopback; no database or model API is used.
 */
@SpringBootTest(classes = StreamingSecurityIntegrationTest.TestApplication.class,
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {
                "app.jwt.secret=" + StreamingSecurityIntegrationTest.TEST_JWT_SECRET,
                "app.jwt.expiration-ms=60000",
                "spring.security.filter.dispatcher-types=request,async,error"
        })
class StreamingSecurityIntegrationTest {

    static final String TEST_JWT_SECRET =
            "integration-test-only-signing-key-not-for-production-2026";
    private static final long USER_ID = 73L;
    private static final String USERNAME = "stream-integration-test";
    private static final String TRACE_HEADER = "X-Test-Dispatch-Trace";
    private static final String SSE_BODY =
            "data: {\"delta\":\"test-answer\"}\n\ndata: [DONE]\n\n";
    private static final AtomicInteger UPSTREAM_CALLS = new AtomicInteger();
    private static final HttpServer UPSTREAM = startUpstream();

    @LocalServerPort
    private int port;

    @Autowired
    private JwtService jwtService;

    @Autowired
    private DispatchProbe probe;

    @MockBean
    private QuotaService quotaService;

    private final HttpClient client = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();

    @DynamicPropertySource
    static void upstreamProperties(DynamicPropertyRegistry registry) {
        registry.add("app.ai-service.base-url",
                () -> "http://127.0.0.1:" + UPSTREAM.getAddress().getPort());
    }

    @AfterAll
    static void stopUpstream() {
        UPSTREAM.stop(0);
    }

    @Test
    void authenticatedStreamCompletesFinalAsyncDispatchWithoutLosingIdentity() throws Exception {
        RequestTrace trace = probe.begin();
        int callsBefore = UPSTREAM_CALLS.get();

        HttpResponse<String> response = client.send(request("/api/chat/stream", trace)
                .header("Authorization", bearerToken())
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{\"question\":\"local-test\"}"))
                .build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

        assertThat(response.statusCode()).isEqualTo(200);
        assertThat(response.headers().firstValue("Content-Type").orElse(""))
                .startsWith("text/event-stream");
        assertThat(response.body()).isEqualTo(SSE_BODY);
        // Receiving [DONE] does not mean Tomcat's final redispatch has finished.
        assertThat(trace.asyncCompleted.await(10, TimeUnit.SECONDS))
                .as("the real Tomcat ASYNC dispatch completed").isTrue();
        assertThat(trace.failures).as("no AccessDenied or other filter exception").isEmpty();
        assertAuthenticatedDispatch(trace, DispatcherType.REQUEST);
        assertAuthenticatedDispatch(trace, DispatcherType.ASYNC);
        assertThat(UPSTREAM_CALLS.get()).isEqualTo(callsBefore + 1);
        verify(quotaService, times(1)).checkQuota(USER_ID);
        verify(quotaService, times(1)).consume(USER_ID, "chat");
        verifyNoMoreInteractions(quotaService);
        assertStateless(response, trace);
    }

    @Test
    void missingMalformedAndExpiredTokensCannotReachStreamingController() throws Exception {
        int callsBefore = UPSTREAM_CALLS.get();
        String expired = new JwtService(TEST_JWT_SECRET, -60_000)
                .generateToken(USER_ID, USERNAME);

        for (String authorization : List.of("", "Bearer not-a-valid-jwt", "Bearer " + expired)) {
            RequestTrace trace = probe.begin();
            HttpRequest.Builder builder = request("/api/chat/stream", trace)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"question\":\"denied\"}"));
            if (!authorization.isEmpty()) {
                builder.header("Authorization", authorization);
            }
            HttpResponse<String> response = client.send(builder.build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

            assertThat(response.statusCode()).isIn(401, 403);
            assertThat(response.body()).doesNotContain("test-answer", "[DONE]");
            assertStateless(response, trace);
        }

        assertThat(UPSTREAM_CALLS.get()).isEqualTo(callsBefore);
        verifyNoInteractions(quotaService);
    }

    @Test
    void authenticatedErrorDispatchRetainsIdentityAndOriginalErrorStatus() throws Exception {
        RequestTrace trace = probe.begin();
        HttpResponse<String> response = client.send(request("/api/test/send-error", trace)
                .header("Authorization", bearerToken())
                .GET().build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

        assertThat(trace.errorCompleted.await(10, TimeUnit.SECONDS))
                .as("the real Tomcat ERROR dispatch completed").isTrue();
        assertThat(response.statusCode()).isEqualTo(418);
        assertThat(response.body()).contains("\"userId\":73", "\"dispatcher\":\"ERROR\"",
                "\"originalStatus\":418");
        assertThat(trace.failures).isEmpty();
        assertAuthenticatedDispatch(trace, DispatcherType.REQUEST);
        assertAuthenticatedDispatch(trace, DispatcherType.ERROR);
        verifyNoInteractions(quotaService);
        assertStateless(response, trace);
    }

    @Test
    void errorPathIsNotPublicForAnOrdinaryUnauthenticatedRequest() throws Exception {
        RequestTrace trace = probe.begin();
        HttpResponse<String> response = client.send(request("/error", trace)
                .GET().build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));

        assertThat(response.statusCode()).isIn(401, 403);
        assertThat(response.body()).doesNotContain("\"userId\":73");
        verifyNoInteractions(quotaService);
        assertStateless(response, trace);
    }

    private String bearerToken() {
        return "Bearer " + jwtService.generateToken(USER_ID, USERNAME);
    }

    private HttpRequest.Builder request(String path, RequestTrace trace) {
        return HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(15))
                .header(TRACE_HEADER, trace.id);
    }

    private static void assertAuthenticatedDispatch(RequestTrace trace, DispatcherType type) {
        List<DispatchSnapshot> snapshots = trace.securitySnapshots.stream()
                .filter(snapshot -> snapshot.dispatcherType() == type).toList();
        assertThat(snapshots).as("authenticated " + type + " reached the servlet chain")
                .isNotEmpty();
        assertThat(snapshots).allSatisfy(snapshot ->
                assertThat(snapshot.principal()).isEqualTo(new UserPrincipal(USER_ID, USERNAME)));
    }

    private static void assertStateless(HttpResponse<?> response, RequestTrace trace) {
        assertThat(response.headers().allValues("Set-Cookie"))
                .noneMatch(value -> value.toLowerCase(java.util.Locale.ROOT).contains("jsessionid"));
        assertThat(trace.sessionCreated).as("no servlet session was created").isFalse();
    }

    private static HttpServer startUpstream() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/api/chat/stream", exchange -> {
                try {
                    exchange.getRequestBody().readAllBytes();
                    UPSTREAM_CALLS.incrementAndGet();
                    exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
                    exchange.sendResponseHeaders(200, 0);
                    byte[] body = SSE_BODY.getBytes(StandardCharsets.UTF_8);
                    exchange.getResponseBody().write(body);
                    exchange.getResponseBody().flush();
                } finally {
                    exchange.close();
                }
            });
            server.start();
            return server;
        } catch (IOException failure) {
            throw new ExceptionInInitializerError(failure);
        }
    }

    @SpringBootConfiguration
    @EnableAutoConfiguration(exclude = {DataSourceAutoConfiguration.class,
            HibernateJpaAutoConfiguration.class, JpaRepositoriesAutoConfiguration.class,
            UserDetailsServiceAutoConfiguration.class})
    @Import({SecurityConfig.class, JwtAuthFilter.class, JwtService.class, AiProxyController.class,
            TestEndpoints.class})
    static class TestApplication {
        @Bean
        DispatchProbe dispatchProbe() {
            return new DispatchProbe();
        }

        @Bean
        FilterRegistrationBean<Filter> outerDispatchProbe(DispatchProbe probe) {
            Filter filter = (request, response, chain) -> {
                HttpServletRequest httpRequest = (HttpServletRequest) request;
                RequestTrace trace = probe.find(httpRequest);
                try {
                    chain.doFilter(request, response);
                } catch (IOException | ServletException | RuntimeException | Error failure) {
                    if (trace != null) {
                        trace.failures.add(failure);
                    }
                    throw failure;
                } finally {
                    if (trace != null) {
                        trace.sessionCreated |= httpRequest.getSession(false) != null;
                        if (request.getDispatcherType() == DispatcherType.ASYNC) {
                            trace.asyncCompleted.countDown();
                        } else if (request.getDispatcherType() == DispatcherType.ERROR) {
                            trace.errorCompleted.countDown();
                        }
                    }
                }
            };
            // Before Spring Security (-100): catches authorization errors too.
            return registerProbe(filter, -110);
        }

        @Bean
        FilterRegistrationBean<Filter> authenticatedDispatchProbe(DispatchProbe probe) {
            Filter filter = (request, response, chain) -> {
                RequestTrace trace = probe.find((HttpServletRequest) request);
                if (trace != null) {
                    Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
                    trace.securitySnapshots.add(new DispatchSnapshot(request.getDispatcherType(),
                            authentication == null ? null : authentication.getPrincipal()));
                }
                chain.doFilter(request, response);
            };
            // After Spring Security, but while its loaded context is still active.
            return registerProbe(filter, -90);
        }

        private FilterRegistrationBean<Filter> registerProbe(Filter filter, int order) {
            FilterRegistrationBean<Filter> registration = new FilterRegistrationBean<>(filter);
            registration.setOrder(order);
            registration.setAsyncSupported(true);
            registration.setDispatcherTypes(EnumSet.of(DispatcherType.REQUEST,
                    DispatcherType.ASYNC, DispatcherType.ERROR));
            return registration;
        }
    }

    @RestController
    static class TestEndpoints implements ErrorController {
        @GetMapping("/api/test/send-error")
        void sendError(HttpServletResponse response) throws IOException {
            response.sendError(418, "intentional integration-test error");
        }

        @RequestMapping("/error")
        ResponseEntity<Map<String, Object>> error(HttpServletRequest request,
                                                 @AuthenticationPrincipal UserPrincipal principal) {
            Object originalStatus = request.getAttribute(RequestDispatcher.ERROR_STATUS_CODE);
            int status = originalStatus instanceof Integer value ? value : 500;
            return ResponseEntity.status(status).body(Map.of(
                    "userId", principal == null ? -1L : principal.id(),
                    "dispatcher", request.getDispatcherType().name(),
                    "originalStatus", status));
        }
    }

    static class DispatchProbe {
        private final Map<String, RequestTrace> requests = new ConcurrentHashMap<>();

        RequestTrace begin() {
            RequestTrace trace = new RequestTrace();
            requests.put(trace.id, trace);
            return trace;
        }

        RequestTrace find(HttpServletRequest request) {
            String id = request.getHeader(TRACE_HEADER);
            return id == null ? null : requests.get(id);
        }
    }

    static class RequestTrace {
        final String id = UUID.randomUUID().toString();
        final CountDownLatch asyncCompleted = new CountDownLatch(1);
        final CountDownLatch errorCompleted = new CountDownLatch(1);
        final List<Throwable> failures = new CopyOnWriteArrayList<>();
        final List<DispatchSnapshot> securitySnapshots = new CopyOnWriteArrayList<>();
        volatile boolean sessionCreated;
    }

    record DispatchSnapshot(DispatcherType dispatcherType, Object principal) {
    }
}
