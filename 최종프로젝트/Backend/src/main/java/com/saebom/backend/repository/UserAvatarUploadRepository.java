package com.saebom.backend.repository;

import com.saebom.backend.entity.UserAvatarUpload;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface UserAvatarUploadRepository extends JpaRepository<UserAvatarUpload, Long> {
    Optional<UserAvatarUpload> findByToken(String token);
}
