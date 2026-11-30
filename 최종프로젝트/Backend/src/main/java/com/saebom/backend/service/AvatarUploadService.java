package com.saebom.backend.service;

import com.saebom.backend.entity.User;
import com.saebom.backend.entity.UserAvatarUpload;
import com.saebom.backend.exception.ApiException;
import com.saebom.backend.repository.UserAvatarUploadRepository;
import com.saebom.backend.repository.UserRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

import javax.imageio.IIOImage;
import javax.imageio.ImageIO;
import javax.imageio.ImageReader;
import javax.imageio.ImageWriteParam;
import javax.imageio.ImageWriter;
import javax.imageio.stream.ImageInputStream;
import javax.imageio.stream.ImageOutputStream;
import java.awt.Color;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.security.SecureRandom;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.Optional;
import java.util.regex.Pattern;

/**
 * 프로필 사진 직접 올리기 (S3 없이 DB 저장).
 * - 받은 파일을 이미지로 열어 보고(확장자·Content-Type 은 믿지 않음), 긴 변 512px 이하 JPEG 로 다시 인코딩해 저장
 *   → 사진 속 위치 정보(EXIF) 같은 메타데이터와 이미지에 숨긴 다른 데이터는 남지 않음
 * - 화면은 브라우저에서 미리 줄여서 보내지만, 서버도 같은 제한을 다시 검사
 */
@Service
@RequiredArgsConstructor
public class AvatarUploadService {

    public static final long MAX_BYTES = 5L * 1024 * 1024;   // 올리는 파일 5MB 까지
    static final int MAX_INPUT_SIDE = 8000;                   // 너무 큰 그림(메모리 폭탄) 거부
    static final int OUT_SIDE = 512;                          // 저장하는 긴 변
    static final float JPEG_QUALITY = 0.85f;
    /** u_ + 18자리 16진수 (users.avatar 20자 안) */
    public static final Pattern TOKEN = Pattern.compile("u_[0-9a-f]{18}");

    private static final SecureRandom RANDOM = new SecureRandom();

    private final UserAvatarUploadRepository uploads;
    private final UserRepository users;

    /** 올리고 새 토큰을 돌려줌. 지금 쓰는 사진이 예전에 올린 사진이면 새 사진으로 바꿔 끼움(확대·위치는 처음대로) */
    @Transactional
    public String upload(Long userId, MultipartFile file) {
        if (file == null || file.isEmpty()) throw ApiException.badRequest("사진 파일을 골라 주세요.");
        if (file.getSize() > MAX_BYTES) throw ApiException.badRequest("사진은 5MB 까지 올릴 수 있어요.");
        byte[] jpeg;
        try {
            jpeg = toJpeg(file.getBytes());
        } catch (IOException e) {
            throw ApiException.badRequest("사진을 읽지 못했어요.");
        }
        String token = newToken();
        UserAvatarUpload row = uploads.findById(userId).orElse(null);
        String oldToken = row == null ? null : row.getToken();
        if (row == null) row = UserAvatarUpload.builder().userId(userId).build();
        row.setToken(token);
        row.setContentType("image/jpeg");
        row.setData(jpeg);
        uploads.save(row);

        User u = users.findById(userId).orElseThrow(() -> ApiException.notFound("사용자 없음"));
        if (oldToken != null && oldToken.equals(u.getAvatar())) {
            u.setAvatar(token);
            u.setAvatarZoom(null);
            u.setAvatarX(null);
            u.setAvatarY(null);
        }
        return token;
    }

    /**
     * 내가 올린 사진 지우기 (미리 넣어 둔 8장은 파일이라 여기서 지울 수 없음).
     * 지금 프로필로 쓰는 중이면 기본(이름 첫 글자)으로 되돌림. 올린 사진이 없으면 404
     */
    @Transactional
    public User delete(Long userId) {
        UserAvatarUpload row = uploads.findById(userId).orElseThrow(() -> ApiException.notFound("지울 사진이 없어요."));
        User u = users.findById(userId).orElseThrow(() -> ApiException.notFound("사용자 없음"));
        if (row.getToken().equals(u.getAvatar())) {
            u.setAvatar(null);
            u.setAvatarZoom(null);
            u.setAvatarX(null);
            u.setAvatarY(null);
        }
        uploads.delete(row);
        return u;
    }

    /** 내가 올려 둔 사진의 토큰 (없으면 null) */
    @Transactional(readOnly = true)
    public String myToken(Long userId) {
        return uploads.findById(userId).map(UserAvatarUpload::getToken).orElse(null);
    }

    @Transactional(readOnly = true)
    public Optional<UserAvatarUpload> image(String token) {
        if (token == null || !TOKEN.matcher(token).matches()) return Optional.empty();
        return uploads.findByToken(token);
    }

    private static String newToken() {
        byte[] b = new byte[9];
        RANDOM.nextBytes(b);
        return "u_" + HexFormat.of().formatHex(b);
    }

    /** 이미지로 열리는지 확인 → 긴 변 OUT_SIDE 이하로 줄여 흰 바탕 JPEG 로 */
    static byte[] toJpeg(byte[] bytes) throws IOException {
        BufferedImage src;
        try (ImageInputStream in = ImageIO.createImageInputStream(new ByteArrayInputStream(bytes))) {
            Iterator<ImageReader> readers = in == null ? null : ImageIO.getImageReaders(in);
            if (readers == null || !readers.hasNext()) throw ApiException.badRequest("JPG·PNG·GIF 사진만 올릴 수 있어요.");
            ImageReader reader = readers.next();
            try {
                reader.setInput(in, true, true);
                int w = reader.getWidth(0), h = reader.getHeight(0);
                if (w <= 0 || h <= 0 || w > MAX_INPUT_SIDE || h > MAX_INPUT_SIDE) {
                    throw ApiException.badRequest("사진 크기는 가로·세로 " + MAX_INPUT_SIDE + "px 까지예요.");
                }
                src = reader.read(0);
            } finally {
                reader.dispose();
            }
        } catch (ApiException e) {
            throw e;
        } catch (IOException | RuntimeException e) {
            throw ApiException.badRequest("사진을 읽지 못했어요. 다른 파일로 시도해 주세요.");
        }

        double scale = Math.min(1.0, (double) OUT_SIDE / Math.max(src.getWidth(), src.getHeight()));
        int w = Math.max(1, (int) Math.round(src.getWidth() * scale));
        int h = Math.max(1, (int) Math.round(src.getHeight() * scale));
        BufferedImage out = new BufferedImage(w, h, BufferedImage.TYPE_INT_RGB);
        Graphics2D g = out.createGraphics();
        try {
            g.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BICUBIC);
            g.setRenderingHint(RenderingHints.KEY_RENDERING, RenderingHints.VALUE_RENDER_QUALITY);
            g.setColor(Color.WHITE); // PNG 투명 부분은 흰 바탕
            g.fillRect(0, 0, w, h);
            g.drawImage(src, 0, 0, w, h, null);
        } finally {
            g.dispose();
        }

        ImageWriter writer = ImageIO.getImageWritersByFormatName("jpeg").next();
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        try (ImageOutputStream os = ImageIO.createImageOutputStream(buf)) {
            writer.setOutput(os);
            ImageWriteParam p = writer.getDefaultWriteParam();
            p.setCompressionMode(ImageWriteParam.MODE_EXPLICIT);
            p.setCompressionQuality(JPEG_QUALITY);
            writer.write(null, new IIOImage(out, null, null), p);
        } finally {
            writer.dispose();
        }
        return buf.toByteArray();
    }
}
