package com.example.ragauth.conversation;

import com.example.ragauth.security.UserPrincipal;
import jakarta.transaction.Transactional;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.List;

/**
 * 对话历史：会话的增删查 + 追加消息。全部按当前登录用户隔离。
 */
@RestController
@RequestMapping("/api/conversations")
public class ConversationController {

    private final ConversationRepository convRepo;
    private final ConversationMessageRepository msgRepo;

    public ConversationController(ConversationRepository convRepo,
                                  ConversationMessageRepository msgRepo) {
        this.convRepo = convRepo;
        this.msgRepo = msgRepo;
    }

    // ---------- DTO ----------
    public record ConvSummary(Long id, String title, String updatedAt) {}
    public record MsgDto(String role, String content, String sources, String rewritten) {}
    public record ConvDetail(Long id, String title, List<MsgDto> messages) {}
    public record CreateReq(String title) {}
    public record CreatedResp(Long id) {}
    public record AppendReq(String role, String content, String sources, String rewritten) {}

    // ---------- 列表 ----------
    @GetMapping
    public List<ConvSummary> list(@AuthenticationPrincipal UserPrincipal p) {
        return convRepo.findByUserIdOrderByUpdatedAtDesc(p.id()).stream()
                .map(c -> new ConvSummary(c.getId(), c.getTitle(), c.getUpdatedAt().toString()))
                .toList();
    }

    // ---------- 新建 ----------
    @PostMapping
    public CreatedResp create(@RequestBody CreateReq req, @AuthenticationPrincipal UserPrincipal p) {
        String t = (req.title() == null || req.title().isBlank()) ? "新对话" : req.title().trim();
        if (t.length() > 40) t = t.substring(0, 40);
        Conversation c = new Conversation();
        c.setUserId(p.id());
        c.setTitle(t);
        c.setCreatedAt(Instant.now());
        c.setUpdatedAt(Instant.now());
        convRepo.save(c);
        return new CreatedResp(c.getId());
    }

    // ---------- 详情（含消息）----------
    @GetMapping("/{id}")
    public ConvDetail get(@PathVariable("id") Long id, @AuthenticationPrincipal UserPrincipal p) {
        Conversation c = requireOwned(id, p);
        List<MsgDto> msgs = msgRepo.findByConversationIdOrderByIdAsc(id).stream()
                .map(m -> new MsgDto(m.getRole(), m.getContent(), m.getSources(), m.getRewritten()))
                .toList();
        return new ConvDetail(c.getId(), c.getTitle(), msgs);
    }

    // ---------- 追加一条消息 ----------
    @PostMapping("/{id}/messages")
    public void append(@PathVariable("id") Long id,
                       @RequestBody AppendReq req,
                       @AuthenticationPrincipal UserPrincipal p) {
        Conversation c = requireOwned(id, p);
        ConversationMessage m = new ConversationMessage();
        m.setConversationId(id);
        m.setRole(req.role());
        m.setContent(req.content());
        m.setSources(req.sources());
        m.setRewritten(req.rewritten());
        m.setCreatedAt(Instant.now());
        msgRepo.save(m);
        c.setUpdatedAt(Instant.now());   // 冒泡到列表顶部
        convRepo.save(c);
    }

    // ---------- 删除 ----------
    @DeleteMapping("/{id}")
    @Transactional
    public void delete(@PathVariable("id") Long id, @AuthenticationPrincipal UserPrincipal p) {
        requireOwned(id, p);
        msgRepo.deleteByConversationId(id);
        convRepo.deleteById(id);
    }

    /** 取会话并校验归属，越权/不存在一律 404。 */
    private Conversation requireOwned(Long id, UserPrincipal p) {
        return convRepo.findById(id)
                .filter(c -> c.getUserId().equals(p.id()))
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "会话不存在"));
    }
}
