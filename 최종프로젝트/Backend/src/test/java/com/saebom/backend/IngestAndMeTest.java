package com.saebom.backend;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.saebom.backend.ai.AiClient;
import com.saebom.backend.entity.*;
import com.saebom.backend.repository.PositionRepository;
import com.saebom.backend.repository.TeamRepository;
import com.saebom.backend.repository.UserRepository;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 적재 중계(관리자·팀장·감사, 올린 사람 = 로그인 계정) + 비밀번호 변경 */
@SpringBootTest
@AutoConfigureMockMvc
class IngestAndMeTest {

    @Autowired MockMvc mvc;
    @Autowired ObjectMapper om;
    @Autowired UserRepository users;
    @Autowired TeamRepository teams;
    @Autowired PositionRepository positions;
    @Autowired PasswordEncoder enc;
    @Autowired com.saebom.backend.repository.AdminAuditLogRepository auditLog;
    @MockitoBean AiClient ai;

    private String token(String email, String pw) throws Exception {
        String body = send(post("/api/auth/login"), Map.of("email", email, "password", pw), null)
                .andReturn().getResponse().getContentAsString();
        return om.readTree(body).get("token").asText();
    }

    private ResultActions send(org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder b,
                               Object body, String token) throws Exception {
        b.contentType(MediaType.APPLICATION_JSON).content(om.writeValueAsString(body));
        return mvc.perform(token == null ? b : b.header("Authorization", "Bearer " + token));
    }

    private void staff(String email) {
        staff(email, Role.STAFF);
    }

    private void staff(String email, Role role) {
        if (users.findByEmail(email).isPresent()) return;
        Team t = teams.findByName("적재팀").orElseGet(() -> teams.save(Team.builder().name("적재팀").build()));
        users.save(User.builder().email(email).pw(enc.encode("password123")).name("직원").team(t)
                .position(positions.findByName("대리").orElseThrow()).empId("E7" + Math.abs(email.hashCode() % 10000)).role(role).status(UserStatus.ACTIVE).build());
    }

    @Test
    void leadIngestsOnlyAndAuditorAlsoSeesStats() throws Exception {
        staff("lead@ingest.test", Role.LEAD);
        staff("auditor@ingest.test", Role.AUDITOR);
        String lead = token("lead@ingest.test", "password123");
        String auditor = token("auditor@ingest.test", "password123");
        when(ai.getJson(eq("/ingest/jobs"), any())).thenReturn(om.readTree("[]"));
        when(ai.getJson(eq("/stats"), any())).thenReturn(om.readTree("{}"));

        for (String t : new String[]{lead, auditor})
            mvc.perform(get("/api/ingest/jobs").header("Authorization", "Bearer " + t)).andExpect(status().isOk());
        mvc.perform(get("/api/admin/stats").header("Authorization", "Bearer " + lead)).andExpect(status().isForbidden());
        mvc.perform(get("/api/admin/stats").header("Authorization", "Bearer " + auditor)).andExpect(status().isOk());
        for (String t : new String[]{lead, auditor})
            mvc.perform(get("/api/admin/users").header("Authorization", "Bearer " + t)).andExpect(status().isForbidden());
    }

    @Test
    void leadSeesOnlyOwnUploads() throws Exception {
        staff("lead2@ingest.test", Role.LEAD);
        staff("auditor2@ingest.test", Role.AUDITOR);
        String lead = token("lead2@ingest.test", "password123");
        when(ai.getJson(anyString(), any())).thenReturn(om.readTree("{}"));
        when(ai.postJson(anyString(), any())).thenReturn(om.readTree("{}"));
        for (String key : new String[]{"job_id", "staging_id"}) {
            when(ai.getJson("/ingest/owner", Map.of(key, 1L))).thenReturn(om.readTree("{\"uploader\":\"lead2@ingest.test\"}"));
            when(ai.getJson("/ingest/owner", Map.of(key, 2L))).thenReturn(om.readTree("{\"uploader\":\"other@ingest.test\"}"));
        }
        // 목록은 본인 것만 달라고 함
        mvc.perform(get("/api/ingest/jobs").header("Authorization", "Bearer " + lead)).andExpect(status().isOk());
        verify(ai).getJson("/ingest/jobs", Map.of("limit", 50, "uploader", "lead2@ingest.test"));

        Map<String, Object> review = Map.of("action", "reject"), text = Map.of("text", "글"), preview = Map.of();
        for (String who : new String[]{"lead2@ingest.test", "auditor2@ingest.test"}) {
            String t = token(who, "password123");
            for (int id = 1; id <= 2; id++) {
                boolean ok = id == 1 || who.startsWith("auditor");   // 남의 업로드는 감사만
                var want = ok ? status().isOk() : status().isNotFound();
                for (String path : new String[]{"/jobs/" + id, "/jobs/" + id + "/docs", "/docs/" + id})
                    mvc.perform(get("/api/ingest" + path).header("Authorization", "Bearer " + t)).andExpect(want);
                send(post("/api/ingest/jobs/" + id + "/cancel"), Map.of(), t).andExpect(want);
                send(post("/api/ingest/docs/" + id + "/review"), review, t).andExpect(want);
                send(post("/api/ingest/docs/" + id + "/text"), text, t).andExpect(want);
                send(post("/api/ingest/docs/" + id + "/preview-links"), preview, t).andExpect(want);
                send(post("/api/ingest/docs/" + id + "/reopen"), Map.of(), t).andExpect(want);
            }
            if (who.startsWith("lead")) {    // 막힌 요청은 AI 로 안 감
                verify(ai, never()).postJson(startsWith("/ingest/jobs/2"), any());
                verify(ai, never()).postJson(startsWith("/ingest/docs/2"), any());
                verify(ai, never()).getJson(startsWith("/ingest/docs/2"), any());
            }
        }
    }

    @Test
    void ingestIsAdminOnlyAndUsesAccountEmail() throws Exception {
        staff("worker@ingest.test");
        String worker = token("worker@ingest.test", "password123");
        send(post("/api/ingest/jobs"), Map.of("source", "text", "content", "글"), worker).andExpect(status().isForbidden());

        String admin = token("admin@saebom.test", "admin-password-123");
        when(ai.postJson(eq("/ingest/jobs"), any())).thenReturn(om.readTree("{\"job_id\":1,\"total\":1}"));
        send(post("/api/ingest/jobs"), Map.of("source", "text", "content", "본문", "uploader", "someone@else"), admin)
                .andExpect(status().isAccepted()).andExpect(jsonPath("$.job_id").value(1));
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> cap = ArgumentCaptor.forClass(Map.class);
        verify(ai).postJson(eq("/ingest/jobs"), cap.capture());
        assertThat(cap.getValue()).containsEntry("uploader", "admin@saebom.test").containsEntry("source", "text");

        send(post("/api/ingest/jobs"), Map.of("source", "csv", "content", "x"), admin).andExpect(status().isBadRequest());

        when(ai.getJson(eq("/ingest/docs/5"), any())).thenReturn(om.readTree("{\"id\":5}"));
        mvc.perform(get("/api/ingest/docs/5").header("Authorization", "Bearer " + admin)).andExpect(status().isOk());
        verify(ai).getJson("/ingest/docs/5", Map.of("actor", "admin@saebom.test"));
    }

    @Test
    void deleteDocIsAdminOnlyAndLogged() throws Exception {
        staff("del@ingest.test");
        String worker = token("del@ingest.test", "password123");
        send(post("/api/admin/docs/H0001/delete"), Map.of("reason", "x"), worker).andExpect(status().isForbidden());
        String admin = token("admin@saebom.test", "admin-password-123");
        send(post("/api/admin/docs/H0001/delete"), Map.of("reason", " "), admin).andExpect(status().isBadRequest());
        send(post("/api/admin/docs/H0001.x/delete"), Map.of("reason", "x"), admin).andExpect(status().isBadRequest());
        when(ai.postJson(eq("/docs/H0001/delete"), any())).thenReturn(om.readTree("{\"doc_id\":\"H0001\",\"chunks\":2}"));
        send(post("/api/admin/docs/H0001/delete"), Map.of("reason", "잘못 적재"), admin)
                .andExpect(status().isOk()).andExpect(jsonPath("$.chunks").value(2));
        verify(ai).postJson("/docs/H0001/delete", Map.of("actor", "admin@saebom.test", "reason", "잘못 적재"));
        assertThat(auditLog.findAll()).anyMatch(a -> a.getAction().equals("delete_doc") && a.getChanges().contains("H0001"));
    }

    @Test
    void updateDocMetaChecksTeamAndLogs() throws Exception {
        String admin = token("admin@saebom.test", "admin-password-123");
        teams.findByName("적재팀").orElseGet(() -> teams.save(Team.builder().name("적재팀").build()));
        send(post("/api/admin/docs/H0002/meta"), Map.of("visibility", "team", "team", "없는팀"), admin).andExpect(status().isBadRequest());
        send(post("/api/admin/docs/H0002/meta"), Map.of("visibility", "secret"), admin).andExpect(status().isBadRequest());
        when(ai.postJson(eq("/docs/H0002/meta"), any())).thenReturn(om.readTree(
                "{\"doc_id\":\"H0002\",\"before\":{\"visibility\":\"restricted\",\"team\":null,\"owner_emp_id\":null},"
                + "\"after\":{\"visibility\":\"team\",\"team\":\"적재팀\",\"owner_emp_id\":null}}"));
        send(post("/api/admin/docs/H0002/meta"), Map.of("visibility", "team", "team", "적재팀"), admin).andExpect(status().isOk());
        assertThat(auditLog.findAll()).anyMatch(a -> a.getAction().equals("update_doc")
                && a.getChanges().contains("\"visibility\":[\"restricted\",\"team\"]"));
    }

    @Test
    void changePassword() throws Exception {
        staff("pw@ingest.test");
        String t = token("pw@ingest.test", "password123");
        send(put("/api/me/password"), Map.of("currentPassword", "wrong-one", "newPassword", "newpassword1"), t)
                .andExpect(status().isBadRequest());
        send(put("/api/me/password"), Map.of("currentPassword", "password123", "newPassword", "short"), t)
                .andExpect(status().isBadRequest());
        send(put("/api/me/password"), Map.of("currentPassword", "password123", "newPassword", "newpassword1"), t)
                .andExpect(status().isOk());
        send(post("/api/auth/login"), Map.of("email", "pw@ingest.test", "password", "password123"), null)
                .andExpect(status().isUnauthorized());
        token("pw@ingest.test", "newpassword1");
    }

    @Test
    void changeAvatar() throws Exception {
        staff("avatar@ingest.test");
        String t = token("avatar@ingest.test", "password123");
        send(put("/api/me/avatar"), Map.of("avatar", "https://evil.test/x.png"), t).andExpect(status().isBadRequest());
        send(put("/api/me/avatar"), Map.of("avatar", "../a5.svg"), t).andExpect(status().isBadRequest());
        send(put("/api/me/avatar"), Map.of("avatar", "a5.svg"), t)
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatar").value("a5.svg"));
        mvc.perform(get("/api/auth/me").header("Authorization", "Bearer " + t)).andExpect(jsonPath("$.avatar").value("a5.svg"));
        // 확대·위치: 범위 밖이면 400, 안이면 저장
        send(put("/api/me/avatar"), Map.of("avatar", "a5.svg", "zoom", 50), t).andExpect(status().isBadRequest());
        send(put("/api/me/avatar"), Map.of("avatar", "a5.svg", "x", 101), t).andExpect(status().isBadRequest());
        send(put("/api/me/avatar"), Map.of("avatar", "a5.svg", "zoom", 180, "x", 40, "y", 20), t)
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatarZoom").value(180))
                .andExpect(jsonPath("$.avatarX").value(40)).andExpect(jsonPath("$.avatarY").value(20));
        // 기본으로 되돌리면 확대·위치도 지움
        send(put("/api/me/avatar"), new java.util.HashMap<String, Object>() {{ put("avatar", null); put("zoom", 200); }}, t)
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatar").doesNotExist())
                .andExpect(jsonPath("$.avatarZoom").doesNotExist());
        send(put("/api/me/avatar"), Map.of("avatar", "a1.svg"), null).andExpect(status().isUnauthorized());
    }

    private static byte[] png(int w, int h) throws Exception {
        var img = new java.awt.image.BufferedImage(w, h, java.awt.image.BufferedImage.TYPE_INT_ARGB);
        var out = new java.io.ByteArrayOutputStream();
        javax.imageio.ImageIO.write(img, "png", out);
        return out.toByteArray();
    }

    private ResultActions upload(String token, String name, String type, byte[] bytes) throws Exception {
        var b = multipart("/api/me/avatar/upload").file(new org.springframework.mock.web.MockMultipartFile("file", name, type, bytes));
        return mvc.perform(token == null ? b : b.header("Authorization", "Bearer " + token));
    }

    @Test
    void uploadAvatar() throws Exception {
        staff("up1@ingest.test");
        staff("up2@ingest.test");
        String t1 = token("up1@ingest.test", "password123");
        String t2 = token("up2@ingest.test", "password123");

        // 이미지가 아니거나(확장자만 png), 비었거나, 로그인 안 했으면 거부
        upload(t1, "x.png", "image/png", "not an image".getBytes()).andExpect(status().isBadRequest());
        upload(t1, "x.png", "image/png", new byte[0]).andExpect(status().isBadRequest());
        upload(null, "x.png", "image/png", png(10, 10)).andExpect(status().isUnauthorized());

        // 큰 PNG 를 올리면 긴 변 512 이하 JPEG 로 다시 저장
        String body = upload(t1, "me.png", "image/png", png(1200, 800)).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        String tok = om.readTree(body).get("token").asText();
        assertThat(tok).matches("u_[0-9a-f]{18}");
        mvc.perform(get("/api/me/avatar/upload").header("Authorization", "Bearer " + t1)).andExpect(jsonPath("$.token").value(tok));

        // 이미지 주소는 로그인 없이 열림 (img 태그용)
        var res = mvc.perform(get("/api/avatars/" + tok)).andExpect(status().isOk()).andReturn().getResponse();
        assertThat(res.getContentType()).isEqualTo("image/jpeg");
        var saved = javax.imageio.ImageIO.read(new java.io.ByteArrayInputStream(res.getContentAsByteArray()));
        assertThat(saved.getWidth()).isEqualTo(512);
        assertThat(saved.getHeight()).isEqualTo(341);
        mvc.perform(get("/api/avatars/u_000000000000000000")).andExpect(status().isNotFound());
        mvc.perform(get("/api/avatars/a1.jpg")).andExpect(status().isNotFound());

        // 내가 올린 사진은 프로필로 고를 수 있고, 남의 사진은 못 고름
        send(put("/api/me/avatar"), Map.of("avatar", tok, "zoom", 150), t1)
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatar").value(tok));
        send(put("/api/me/avatar"), Map.of("avatar", tok), t2).andExpect(status().isBadRequest());

        // 다시 올리면 새 토큰, 지금 쓰던 사진이면 새 사진으로 바뀌고 확대·위치는 처음대로. 예전 주소는 없어짐
        String body2 = upload(t1, "me2.png", "image/png", png(100, 100)).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        String tok2 = om.readTree(body2).get("token").asText();
        assertThat(tok2).isNotEqualTo(tok);
        mvc.perform(get("/api/auth/me").header("Authorization", "Bearer " + t1))
                .andExpect(jsonPath("$.avatar").value(tok2)).andExpect(jsonPath("$.avatarZoom").doesNotExist());
        mvc.perform(get("/api/avatars/" + tok)).andExpect(status().isNotFound());

        // 지우기: 남의 사진은 못 지움(자기 것만 대상) · 프로필로 쓰던 사진이면 기본으로 · 이미지 주소도 없어짐
        mvc.perform(delete("/api/me/avatar/upload").header("Authorization", "Bearer " + t2)).andExpect(status().isNotFound());
        mvc.perform(get("/api/avatars/" + tok2)).andExpect(status().isOk());
        mvc.perform(delete("/api/me/avatar/upload").header("Authorization", "Bearer " + t1))
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatar").doesNotExist());
        mvc.perform(get("/api/avatars/" + tok2)).andExpect(status().isNotFound());
        mvc.perform(get("/api/me/avatar/upload").header("Authorization", "Bearer " + t1)).andExpect(jsonPath("$.token").doesNotExist());
        mvc.perform(delete("/api/me/avatar/upload").header("Authorization", "Bearer " + t1)).andExpect(status().isNotFound());
        mvc.perform(delete("/api/me/avatar/upload")).andExpect(status().isUnauthorized());

        // 프로필로 안 쓰는 사진을 지우면 지금 프로필(미리 넣어 둔 이미지)은 그대로
        String body3 = upload(t1, "me3.png", "image/png", png(50, 50)).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertThat(om.readTree(body3).get("token").asText()).startsWith("u_");
        send(put("/api/me/avatar"), Map.of("avatar", "a5.svg"), t1).andExpect(status().isOk());
        mvc.perform(delete("/api/me/avatar/upload").header("Authorization", "Bearer " + t1))
                .andExpect(status().isOk()).andExpect(jsonPath("$.avatar").value("a5.svg"));
    }
}
