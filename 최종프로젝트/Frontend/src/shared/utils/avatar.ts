// 고를 수 있는 프로필 이미지 파일명 (public/avatars/ 안). 백엔드 UserService.AVATARS 와 같은 목록
// 확장자까지 적으므로 svg·jpg·png 를 섞어 써도 됨. 파일명은 20자 이하
import { BASE_URL } from '@/shared/api/client';

export const AVATARS: readonly string[] = [
  'a1.jpg', 'a2.jpg', 'a3.jpg', 'a4.JPG', 'a5.svg', 'a6.svg', 'a7.svg', 'a8.svg',
];

/** 직접 올린 사진의 토큰 (백엔드 AvatarUploadService.TOKEN) */
export const isUploadToken = (v: string | null | undefined): v is string => !!v && /^u_[0-9a-f]{18}$/.test(v);

/**
 * 이미지 주소. 목록의 파일이면 /avatars/{파일}, 직접 올린 사진이면 /api/avatars/{토큰}.
 * 그 밖의 값(목록에서 빠진 옛 값 등)은 null → 이름 첫 글자로 표시
 */
export const avatarSrc = (v: string | null | undefined) => {
  if (isUploadToken(v)) return `${BASE_URL}/api/avatars/${v}`;
  return v && AVATARS.includes(v) ? `/avatars/${v}` : null;
};

export const UPLOAD_MAX_BYTES = 10 * 1024 * 1024; // 고를 수 있는 원본 (보내기 전에 줄임)
const UPLOAD_SIDE = 1024;                          // 보낼 때 긴 변 (서버가 다시 512 로 줄임)

/** 고른 사진을 브라우저에서 긴 변 1024px JPEG 로 줄임 (휴대폰 사진의 회전 정보도 반영됨) */
export async function shrinkImage(file: File): Promise<Blob> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((ok, fail) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => fail(new Error('사진을 열지 못했어요. JPG·PNG 사진을 골라 주세요.'));
      i.src = url;
    });
    const scale = Math.min(1, UPLOAD_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.max(1, Math.round(img.naturalWidth * scale));
    const h = Math.max(1, Math.round(img.naturalHeight * scale));
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('사진을 줄이지 못했어요.');
    ctx.fillStyle = '#fff'; // PNG 투명 부분은 흰 바탕
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    return await new Promise<Blob>((ok, fail) =>
      canvas.toBlob((b) => (b ? ok(b) : fail(new Error('사진을 줄이지 못했어요.'))), 'image/jpeg', 0.9));
  } finally {
    URL.revokeObjectURL(url);
  }
}
