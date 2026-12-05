"""写真の取り込み: 検証 → 向きの補正 → 付加情報の除去 → 縮小。

保存するのは、ここで作り直した JPEG だけ。受け取った元のバイト列は保存しない
(位置情報や撮影機器の情報を、手元にも報告書にも残さないため)。
"""
from __future__ import annotations

import hashlib
import io
import struct
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from .config import Limits
from .errors import AppError

# 中身で判定した形式のうち、受け付けるもの。MPO は、一部のスマートフォンが出す JPEG の一種。
_ALLOWED = {"JPEG", "MPO", "PNG", "WEBP"}
_HEIC_BRANDS = (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"heim", b"heis")


@dataclass(frozen=True)
class Normalized:
    jpeg: bytes
    thumb: bytes
    width: int
    height: int
    sha256: str
    orig_sha256: str


def _encode(im: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    # 読み込んだ画像に付いていた情報を捨てる。残しておくと、JPEG のコメント欄(機器やアプリが書き込むメモ)がそのまま書き出される。
    im.info.clear()
    # exif を渡さないので、位置情報・撮影日時・機器名は付かない。optimize は同じ入力から同じバイト列を出すため固定。
    im.save(buf, format="JPEG", quality=quality, optimize=True, progressive=False)
    return buf.getvalue()


def _fit(im: Image.Image, side: int) -> Image.Image:
    if max(im.size) <= side:
        return im
    out = im.copy()
    out.thumbnail((side, side), Image.Resampling.LANCZOS)
    return out


def normalize(data: bytes, limits: Limits) -> Normalized:
    if not data:
        raise AppError("ファイルが空です。", code="empty")
    if len(data) > limits.max_file_bytes:
        raise AppError(f"ファイルが大きすぎます(上限 {limits.max_file_bytes // (1024 * 1024)}MB)。", code="too_large")
    if data[4:8] == b"ftyp" and data[8:12] in _HEIC_BRANDS:
        raise AppError("HEIC 形式は扱えません。iPhone の「設定 → カメラ → フォーマット → 互換性優先」にするか、JPEG に書き出してから追加してください。", code="heic")
    try:
        im = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError:
        # Pillow 自身の上限を超える画像は、大きさを読む前にここで止まる
        raise AppError(f"画像が大きすぎます。上限は {limits.max_pixels // 10_000:,}万画素です。", code="too_many_pixels") from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise AppError("画像として読めません。JPEG・PNG・WebP の写真を追加してください。", code="not_image") from None
    if im.format not in _ALLOWED:
        raise AppError(f"{im.format} 形式は扱えません。JPEG・PNG・WebP の写真を追加してください。", code="format")
    w, h = im.size
    # 展開する前に画素数を見る。小さなファイルに巨大な画像を詰めたもの(メモリを食いつぶす細工)を、開かずに断る。
    if w * h > limits.max_pixels:
        raise AppError(f"画像が大きすぎます({w}×{h})。上限は {limits.max_pixels // 10_000:,}万画素です。", code="too_many_pixels")
    try:
        im.load()
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            # 透明な部分は白にする(報告書の紙の色)。黒く抜けるのを防ぐ。
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.getchannel("A"))
            im = bg
        else:
            im = im.convert("RGB")
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError):
        raise AppError("画像が壊れているか、途中で切れています。元の写真を確かめてください。", code="broken") from None
    full = _fit(im, limits.long_side)
    jpeg = _encode(full, 88)
    thumb = _encode(_fit(im, limits.thumb_side), 80)
    return Normalized(jpeg, thumb, full.width, full.height,
                      hashlib.sha256(jpeg).hexdigest(), hashlib.sha256(data).hexdigest())


def rotate(jpeg: bytes, limits: Limits, *, clockwise: bool = True) -> Normalized:
    """保存済みの写しを90度回した、新しい写しを作る。元の写しは変えない(承認版が参照しているかもしれないため)。"""
    im = Image.open(io.BytesIO(jpeg))
    im.load()
    im = im.transpose(Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90)
    out = _encode(im, 88)
    thumb = _encode(_fit(im, limits.thumb_side), 80)
    return Normalized(out, thumb, im.width, im.height, hashlib.sha256(out).hexdigest(), "")
