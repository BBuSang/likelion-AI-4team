package com.saebom.backend.controller;

import com.saebom.backend.service.AvatarUploadService;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

/**
 * 사용자가 올린 프로필 사진 내려 주기. <img src> 가 부르므로 로그인 없이 열림 (SecurityConfig).
 * 토큰은 올릴 때마다 새로 만들어져 내용이 바뀌지 않으므로 브라우저가 오래 캐시해도 됨
 */
@RestController
@RequiredArgsConstructor
public class AvatarController {

    private final AvatarUploadService avatarUploads;

    @GetMapping("/api/avatars/{token}")
    public ResponseEntity<byte[]> image(@PathVariable String token) {
        return avatarUploads.image(token)
                .map(r -> ResponseEntity.ok()
                        .contentType(MediaType.parseMediaType(r.getContentType()))
                        .header(HttpHeaders.CACHE_CONTROL, "public, max-age=31536000, immutable")
                        .body(r.getData()))
                .orElseGet(() -> ResponseEntity.notFound().build());
    }
}
