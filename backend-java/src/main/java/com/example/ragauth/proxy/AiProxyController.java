package com.example.ragauth.proxy;

import com.example.ragauth.quota.QuotaService;
import com.example.ragauth.security.UserPrincipal;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;

/**
 * AI 网关：鉴权 + 配额校验后，把请求转发给 FastAPI(AI 服务)。
 * 前端只跟本服务(8080)打交道，AI 服务(8000)对外不暴露。
 */
@RestController
@RequestMapping("/api")
public class AiProxyController {

    private final QuotaService quotaService;
    private final String aiBaseUrl;
    // 强制 HTTP/1.1：默认的 HTTP/2 会先发 h2c 升级握手，uvicorn 不支持，
    // 会导致带 body 的 POST(如 multipart 上传)请求体损坏 → FastAPI 收不到 file。
    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .build();

    public AiProxyController(QuotaService quotaService,
                            @Value("${app.ai-service.base-url}") String aiBaseUrl) {
        this.quotaService = quotaService;
        this.aiBaseUrl = aiBaseUrl;
    }

    // ---------- 问答：流式转发 + 消耗配额 ----------
    @PostMapping(value = "/chat/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public ResponseEntity<StreamingResponseBody> chatStream(
            @RequestBody String body,
            @AuthenticationPrincipal UserPrincipal principal) {

        quotaService.checkQuota(principal.id());     // 超额直接 429
        quotaService.consume(principal.id(), "chat"); // 记一次用量

        StreamingResponseBody stream = output -> {
            HttpRequest req = HttpRequest.newBuilder(URI.create(aiBaseUrl + "/api/chat/stream"))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8))
                    .build();
            try {
                HttpResponse<InputStream> resp =
                        http.send(req, HttpResponse.BodyHandlers.ofInputStream());
                try (InputStream in = resp.body()) {
                    byte[] buf = new byte[1024];
                    int n;
                    while ((n = in.read(buf)) != -1) {
                        output.write(buf, 0, n);
                        output.flush(); // 及时把 SSE 分片推给前端
                    }
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IOException(e);
            }
        };
        return ResponseEntity.ok()
                .contentType(MediaType.TEXT_EVENT_STREAM)
                .body(stream);
    }

    // ---------- 文档：列表 ----------
    @GetMapping("/documents")
    public ResponseEntity<String> listDocuments() throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(aiBaseUrl + "/api/documents"))
                .GET().build();
        HttpResponse<String> resp = http.send(req, HttpResponse.BodyHandlers.ofString());
        return jsonResponse(resp.statusCode(), resp.body());
    }

    // ---------- 文档：删除 ----------
    @DeleteMapping("/documents/{id}")
    public ResponseEntity<String> deleteDocument(@PathVariable("id") long id)
            throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(aiBaseUrl + "/api/documents/" + id))
                .DELETE().build();
        HttpResponse<String> resp = http.send(req, HttpResponse.BodyHandlers.ofString());
        return jsonResponse(resp.statusCode(), resp.body());
    }

    // ---------- 文档：上传（转发 multipart） ----------
    @PostMapping("/documents")
    public ResponseEntity<String> uploadDocument(@RequestParam("file") MultipartFile file)
            throws IOException, InterruptedException {
        String boundary = "----RagBoundary" + System.currentTimeMillis();
        byte[] multipart = buildMultipart(boundary, "file",
                file.getOriginalFilename() == null ? "unnamed" : file.getOriginalFilename(),
                file.getBytes());
        HttpRequest req = HttpRequest.newBuilder(URI.create(aiBaseUrl + "/api/documents"))
                .header("Content-Type", "multipart/form-data; boundary=" + boundary)
                .POST(HttpRequest.BodyPublishers.ofByteArray(multipart))
                .build();
        HttpResponse<String> resp = http.send(req, HttpResponse.BodyHandlers.ofString());
        return jsonResponse(resp.statusCode(), resp.body());
    }

    // ---------- helpers ----------
    private ResponseEntity<String> jsonResponse(int status, String body) {
        return ResponseEntity.status(status)
                .contentType(MediaType.APPLICATION_JSON)
                .body(body);
    }

    private byte[] buildMultipart(String boundary, String field, String filename, byte[] content)
            throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        String head = "--" + boundary + "\r\n"
                + "Content-Disposition: form-data; name=\"" + field + "\"; filename=\"" + filename + "\"\r\n"
                + "Content-Type: application/octet-stream\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.UTF_8));
        out.write(content);
        out.write(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        return out.toByteArray();
    }
}
