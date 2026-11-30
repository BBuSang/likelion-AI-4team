// 고를 수 있는 프로필 이미지 파일명 (public/avatars/ 안). 백엔드 UserService.AVATARS 와 같은 목록
// 확장자까지 적으므로 svg·jpg·png 를 섞어 써도 됨. 파일명은 20자 이하
export const AVATARS: readonly string[] = [
  'a1.jpg', 'a2.jpg', 'a3.jpg', 'a4.JPG', 'a5.svg', 'a6.svg', 'a7.svg', 'a8.svg',
];

/** 목록에 있는 파일만 주소로 (목록에서 빠진 옛 값이면 null → 이름 첫 글자로 표시) */
export const avatarSrc = (file: string | null | undefined) =>
  file && AVATARS.includes(file) ? `/avatars/${file}` : null;
