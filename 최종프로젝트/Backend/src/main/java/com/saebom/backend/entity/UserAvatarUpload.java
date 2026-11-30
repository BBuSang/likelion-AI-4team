package com.saebom.backend.entity;

import jakarta.persistence.*;
import lombok.*;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.LocalDateTime;

/**
 * 사용자가 직접 올린 프로필 사진 (한 사람당 하나, 다시 올리면 바꿈).
 * S3 없이 DB 에 저장: 서버에서 다시 인코딩한 JPEG(긴 변 512px 이하, 수십 KB)만 넣음.
 * token: 이미지 주소(/api/avatars/{token})이자 users.avatar 에 들어가는 값. 올릴 때마다 새로 만들어 브라우저 캐시가 섞이지 않게
 */
@Entity
@Table(name = "user_avatar_uploads")
@Getter
@Setter
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class UserAvatarUpload {

    @Id
    @Column(name = "user_id")
    private Long userId;

    @Column(nullable = false, unique = true, length = 20)
    private String token;

    @Column(name = "content_type", nullable = false, length = 30)
    private String contentType;

    @Column(nullable = false, length = 1_000_000)
    private byte[] data;

    @UpdateTimestamp
    @Column(name = "updated_at")
    private LocalDateTime updatedAt;
}
