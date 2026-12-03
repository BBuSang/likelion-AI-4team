package com.saebom.backend.controller;

import com.fasterxml.jackson.databind.JsonNode;
import com.saebom.backend.ai.AiClient;
import com.saebom.backend.dto.AuthDtos.ApiResponse;
import com.saebom.backend.dto.AuthDtos.UserResponse;
import com.saebom.backend.security.UD;
import com.saebom.backend.service.AvatarUploadService;
import com.saebom.backend.service.UserService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.RequiredArgsConstructor;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.security.core.annotation.AuthenticationPrincipal;

import java.util.Map;

/** 마이페이지 (본인 것만) + 관리자 통계 */
@RestController
@RequiredArgsConstructor
public class MeController {

    private final UserService userService;
    private final AvatarUploadService avatarUploads;
    private final AiClient ai;

    public record PasswordRequest(@NotBlank String currentPassword,
                                  @NotBlank @Size(min = 8, max = 72) String newPassword) {}

    /** 비밀번호 변경: 로그인 + 현재 비밀번호 확인 필수 (이전 프로젝트의 문제 5-3 고침) */
    @PutMapping("/api/me/password")
    public ApiResponse password(@AuthenticationPrincipal UD me, @Valid @RequestBody PasswordRequest req) {
        userService.changePassword(me.getUser().getId(), req.currentPassword(), req.newPassword());
        return new ApiResponse(true, "비밀번호를 바꿨어요.");
    }

    /**
     * avatar: 미리 넣어 둔 이미지 파일명 (UserService.AVATARS), null 이면 기본(이름 첫 글자).
     * zoom: 확대 % (100~300), x·y: 보이는 위치 % (0~100). 셋 다 비워도 됨
     */
    public record AvatarRequest(String avatar,
                                @Min(100) @Max(300) Integer zoom,
                                @Min(0) @Max(100) Integer x,
                                @Min(0) @Max(100) Integer y) {}

    /** 프로필 이미지 고르기 + 확대·위치 (본인 것만) */
    @PutMapping("/api/me/avatar")
    public UserResponse avatar(@AuthenticationPrincipal UD me, @Valid @RequestBody AvatarRequest req) {
        return UserResponse.of(userService.changeAvatar(me.getUser().getId(), req.avatar(), req.zoom(), req.x(), req.y()));
    }

    /** token: 내가 올려 둔 사진 (없으면 null). 이 값을 /api/me/avatar 의 avatar 로 보내면 프로필로 씀 */
    public record UploadResponse(String token) {}

    /** 프로필 사진 직접 올리기 (본인 것만, 5MB 까지). 서버에서 다시 인코딩해 DB 에 저장 */
    @PostMapping(value = "/api/me/avatar/upload", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public UploadResponse uploadAvatar(@AuthenticationPrincipal UD me, @RequestParam("file") MultipartFile file) {
        return new UploadResponse(avatarUploads.upload(me.getUser().getId(), file));
    }

    /** 내가 올려 둔 사진 (선택창에 보여 주려고) */
    @GetMapping("/api/me/avatar/upload")
    public UploadResponse myUpload(@AuthenticationPrincipal UD me) {
        return new UploadResponse(avatarUploads.myToken(me.getUser().getId()));
    }

    /** 내가 올린 사진 지우기 (본인 것만). 프로필로 쓰던 중이면 기본(이름 첫 글자)으로 → 바뀐 내 정보를 돌려줌 */
    @DeleteMapping("/api/me/avatar/upload")
    public UserResponse deleteUpload(@AuthenticationPrincipal UD me) {
        return UserResponse.of(avatarUploads.delete(me.getUser().getId()));
    }

    /** 내 실명 보기 기록 (개수만, 실명·토큰 없음) */
    @GetMapping("/api/me/restore-log")
    public JsonNode myRestoreLog(@AuthenticationPrincipal UD me) {
        return ai.getJson("/restore-log", Map.of("actor", me.getEmail(), "limit", 50));
    }

    /** 통계 (관리자만, SecurityConfig /api/admin/**) */
    @GetMapping("/api/admin/stats")
    public JsonNode stats(@RequestParam(defaultValue = "14") int days) {
        return ai.getJson("/stats", Map.of("days", days));
    }

    /** 전체 실명 보기 기록 (관리자만) */
    @GetMapping("/api/admin/restore-log")
    public JsonNode restoreLog(@RequestParam(defaultValue = "100") int limit) {
        return ai.getJson("/restore-log", Map.of("limit", limit));
    }

    /** 이상 접근 탐지 결과 (관리자만) — 실명 보기 기록 기반 규칙 경고 */
    @GetMapping("/api/admin/anomalies")
    public JsonNode anomalies(@RequestParam(defaultValue = "14") int days) {
        return ai.getJson("/audit/anomalies", Map.of("days", days));
    }
}
