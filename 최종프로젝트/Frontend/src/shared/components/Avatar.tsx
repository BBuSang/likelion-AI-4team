// 원형 프로필: 고른 이미지(public/avatars/{파일명})가 있으면 이미지, 없으면 이름 첫 글자
// zoom(확대 %)·x·y(보이는 위치 %)는 사람마다 마이페이지에서 맞춘 값
import type { CSSProperties } from 'react';
import { avatarSrc } from '@/shared/utils/avatar';

interface Props {
  name: string;
  avatar?: string | null;
  zoom?: number | null;
  x?: number | null;
  y?: number | null;
  size?: number;
  style?: CSSProperties;
}

export default function Avatar({ name, avatar, zoom, x, y, size, style }: Props) {
  const box: CSSProperties = size ? { width: size, height: size, fontSize: Math.round(size * 0.4), ...style } : { ...style };
  const src = avatarSrc(avatar);
  const pos = `${x ?? 50}% ${y ?? 50}%`;
  const img: CSSProperties = { objectPosition: pos, transformOrigin: pos, transform: `scale(${(zoom ?? 100) / 100})` };
  return (
    <span className="avatar" style={box}>
      {src ? <img src={src} alt="" style={img} draggable={false} /> : name.slice(0, 1)}
    </span>
  );
}
