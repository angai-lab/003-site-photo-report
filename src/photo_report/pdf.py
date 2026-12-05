"""報告書 PDF の組版(A4 縦)。

同じ内容からは、必ず同じバイト列を出す(invariant=1)。承認版を「固定した」と言えるようにするため。
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Callable

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .config import CATEGORIES

_FONT_DIR = Path(__file__).parent / "static" / "fonts"
_R, _B = "NotoSansJP", "NotoSansJP-Bold"

INK = (0x20 / 255, 0x24 / 255, 0x20 / 255)
GRAY = (0x64 / 255, 0x69 / 255, 0x61 / 255)
LINE = (0xC9 / 255, 0xCE / 255, 0xC4 / 255)
SAGE = (0xDC / 255, 0xE2 / 255, 0xD5 / 255)
TINT = (0xF4 / 255, 0xF5 / 255, 0xF1 / 255)
WHITE = (1, 1, 1)

W, H = A4
MX, MTOP, MBOT = 42.0, 40.0, 44.0
GAP = 14.0
# 1ページの写真数 → (列, 行, 組み方)。4枚は写真台帳の形(左に写真、右に説明)にして、説明を読みやすくする。
GRID = {2: (1, 2, "stack"), 4: (1, 4, "ledger"), 6: (2, 3, "grid")}
LABEL_H = 20.0

# 行の頭に置かない文字(句読点と閉じ括弧)。1文字だけ次の行に落ちるのを防ぐ。
_NO_HEAD = set("、。，．・：；？！）」』】〉》〕］｝ー…,.)]}!?")


def _fonts() -> None:
    if _R not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(_R, str(_FONT_DIR / "NotoSansJP-Regular.ttf")))
        pdfmetrics.registerFont(TTFont(_B, str(_FONT_DIR / "NotoSansJP-Bold.ttf")))


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """幅に収まるように1文字ずつ折り返す。改行はそのまま生かす。"""
    lines: list[str] = []
    for para in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        cur = ""
        for ch in para:
            if pdfmetrics.stringWidth(cur + ch, font, size) <= width or not cur:
                cur += ch
            elif ch in _NO_HEAD and pdfmetrics.stringWidth(cur, font, size) <= width:
                cur += ch  # はみ出しは1文字分だけ許す(句読点や長音が続いても、2文字目からは折り返す)
            else:
                lines.append(cur)
                cur = ch
        if lines and 0 < len(cur) <= 2 and len(lines[-1]) > 6 and para.endswith(cur) and lines[-1] in para:
            # 最後の行に1〜2文字だけ残ると読みにくいので、前の行から2文字連れてくる
            lines[-1], cur = lines[-1][:-2], lines[-1][-2:] + cur
        lines.append(cur)
    return lines


def _fit_text(c: canvas.Canvas, text: str, font: str, size: float, width: float) -> str:
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


def _chip(c: canvas.Canvas, x: float, y: float, label: str) -> float:
    """区分の小さな札。作業後だけ塗りつぶして、前後の対を目で追いやすくする。"""
    size = 7.5
    w = pdfmetrics.stringWidth(label, _B, size) + 12
    h = 13.0
    if label == "作業後":
        c.setFillColorRGB(*INK); c.roundRect(x, y, w, h, 2.5, stroke=0, fill=1); c.setFillColorRGB(*WHITE)
    elif label == "作業中":
        c.setFillColorRGB(*SAGE); c.roundRect(x, y, w, h, 2.5, stroke=0, fill=1); c.setFillColorRGB(*INK)
    else:
        c.setStrokeColorRGB(*GRAY); c.setLineWidth(0.6); c.setFillColorRGB(*WHITE)
        c.roundRect(x, y, w, h, 2.5, stroke=1, fill=1); c.setFillColorRGB(*INK if label == "作業前" else GRAY)
    c.setFont(_B, size); c.drawString(x + 6, y + 3.6, label)
    return w


def _footer(c: canvas.Canvas, snap: dict, page: int, pages: int, draft: bool) -> None:
    y = 24.0
    c.setStrokeColorRGB(*LINE); c.setLineWidth(0.5); c.line(MX, y + 12, W - MX, y + 12)
    c.setFillColorRGB(*GRAY); c.setFont(_R, 7.5)
    issuer = snap["issuer"].get("company") or ""
    c.drawString(MX, y, _fit_text(c, issuer, _R, 7.5, 200))
    ver = "下書き(未承認)" if draft else f"第{snap['version_no']}版"
    c.drawCentredString(W / 2, y, f"{snap['case']['id']}  {ver}")
    c.drawRightString(W - MX, y, f"{page} / {pages}")


def _header(c: canvas.Canvas, snap: dict, draft: bool) -> float:
    """1ページ目の見出し。戻り値は、写真を置き始められる高さ(上端)。"""
    case, issuer = snap["case"], snap["issuer"]
    top = H - MTOP
    c.setFillColorRGB(*GRAY); c.setFont(_B, 9)
    c.drawString(MX, top - 9, "作 業 報 告 書")
    if draft:
        label = "下書き(未承認)"
        w = pdfmetrics.stringWidth(label, _B, 8) + 14
        c.setStrokeColorRGB(*GRAY); c.setLineWidth(0.7); c.setDash(2, 2)
        c.roundRect(MX + 84, top - 13, w, 14, 3, stroke=1, fill=0); c.setDash()
        c.setFont(_B, 8); c.drawString(MX + 91, top - 9, label)

    # 確認欄(右上)。紙で回す会社が多いので、押印の場所を残す。
    bw, bh = 46.0, 46.0
    bx = W - MX - bw * 2
    c.setStrokeColorRGB(*LINE); c.setLineWidth(0.6)
    for i, lab in enumerate(("承認", "担当")):
        x = bx + bw * i
        c.rect(x, top - bh - 12, bw, bh, stroke=1, fill=0)
        c.rect(x, top - 12, bw, 12, stroke=1, fill=0)
        c.setFillColorRGB(*GRAY); c.setFont(_R, 7); c.drawCentredString(x + bw / 2, top - 9, lab)

    title_w = bx - MX - 16
    c.setFillColorRGB(*INK)
    size = 21.0
    lines = wrap(case["site_name"] or "(現場名なし)", _B, size, title_w)
    if len(lines) > 2:  # 長い現場名は小さくする。切らずに全部載せ、伸びた分だけ下を送る
        size = 16.0
        lines = wrap(case["site_name"], _B, size, title_w)
    y = top - 38
    c.setFont(_B, size)
    for ln in lines:
        c.drawString(MX, y, ln); y -= size + 5
    y = min(y, top - bh - 12 - 4) - 6

    c.setStrokeColorRGB(*INK); c.setLineWidth(1.2); c.line(MX, y, W - MX, y)
    y -= 18
    # 基本の項目を2列で
    col_w = (W - MX * 2) / 2
    rows = [("客先", case["client_name"]), ("作業日", _date(case["work_date"])),
            ("担当", case["worker"]), ("報告書番号", f"{case['id']}" + ("" if draft else f"(第{snap['version_no']}版)")),
            ("発行", issuer.get("company") or ""), ("承認日", "—" if draft else _date(snap["approved_at"][:10]))]
    # 客先名や担当が長くても「…」で切らない。入力を受け付けた文字は、紙にも全部載せる
    for r in range(0, len(rows), 2):
        tall = 1
        for j, (k, v) in enumerate(rows[r:r + 2]):
            x = MX + col_w * j
            c.setFillColorRGB(*GRAY); c.setFont(_R, 8); c.drawString(x, y, k)
            c.setFillColorRGB(*INK); c.setFont(_R, 10)
            vals = wrap(v or "—", _R, 10, col_w - 70)
            for n, ln in enumerate(vals):
                c.drawString(x + 58, y - 13 * n, ln)
            tall = max(tall, len(vals))
        y -= 17 + 13 * (tall - 1)
    y -= 2
    if issuer.get("contact"):
        c.setFillColorRGB(*GRAY); c.setFont(_R, 7.5)
        for ln in wrap(issuer["contact"], _R, 7.5, W - MX * 2 - 58):
            c.drawString(MX + 58, y + 4, ln); y -= 10

    # 作業の概要
    body = wrap(case["summary"], _R, 9.5, W - MX * 2 - 24) if case["summary"] else ["—"]
    box_h = 26 + 14.5 * max(len(body), 1)
    c.setFillColorRGB(*TINT); c.roundRect(MX, y - box_h, W - MX * 2, box_h, 4, stroke=0, fill=1)
    c.setFillColorRGB(*GRAY); c.setFont(_B, 8); c.drawString(MX + 12, y - 15, "作業の概要")
    c.setFillColorRGB(*INK); c.setFont(_R, 9.5)
    ty = y - 31
    for ln in body or ["—"]:
        c.drawString(MX + 12, ty, ln); ty -= 14.5
    y -= box_h + 12

    counts = {}
    for p in snap["photos"]:
        counts[p["category"]] = counts.get(p["category"], 0) + 1
    detail = "・".join(f"{k} {counts[k]}" for k in CATEGORIES if k in counts)
    c.setFillColorRGB(*GRAY); c.setFont(_R, 8.5)
    c.drawString(MX, y, f"写真 {len(snap['photos'])}枚" + (f"({detail})" if detail else ""))
    return y - 10


def _date(iso: str) -> str:
    try:
        y, m, d = iso.split("-")
        return f"{int(y)}年{int(m)}月{int(d)}日"
    except Exception:
        return iso or "—"


def _photo(c: canvas.Canvas, x: float, top: float, w: float, h: float, photo: dict, img: bytes) -> None:
    """枠(w×h)の左上にそろえて、縦横比を保ったまま写真を置く。切り抜かない。"""
    iw, ih = photo["width"], photo["height"]
    s = min(w / iw, h / ih)
    dw, dh = iw * s, ih * s
    c.drawImage(ImageReader(io.BytesIO(img)), x, top - dh, dw, dh)
    c.setStrokeColorRGB(*LINE); c.setLineWidth(0.5); c.rect(x, top - dh, dw, dh, stroke=1, fill=0)


def _caption(c: canvas.Canvas, x: float, y: float, w: float, text: str, size: float, lead: float, max_lines: int) -> None:
    c.setFillColorRGB(*INK); c.setFont(_R, size)
    lines = wrap(text or "", _R, size, w)
    if len(lines) > max_lines:  # 入力の長さを制限しているので通常は起きない。起きても、黙って切らず「…」を付ける
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    for ln in lines:
        c.drawString(x, y, ln); y -= lead


def _cell(c: canvas.Canvas, mode: str, x: float, top: float, w: float, h: float, no: int, photo: dict, img: bytes) -> None:
    if mode == "ledger":
        # 左に写真(4:3 の枠)、右に番号・区分・説明
        pw = min(w * 0.46, h * 4 / 3)
        _photo(c, x, top, pw, h, photo, img)
        tx, tw = x + pw + 18, w - pw - 18
        c.setFillColorRGB(*INK); c.setFont(_B, 15); c.drawString(tx, top - 15, f"{no:02d}")
        _chip(c, tx + 30, top - 16, photo["category"])
        c.setStrokeColorRGB(*LINE); c.setLineWidth(0.5); c.line(tx, top - 26, x + w, top - 26)
        _caption(c, tx, top - 44, tw, photo["caption"], 9.5, 15.5, 7)
        return
    c.setFillColorRGB(*INK); c.setFont(_B, 10)
    c.drawString(x, top - 12, f"{no:02d}")
    _chip(c, x + 22, top - 15.5, photo["category"])
    size, lead, n = (9.5, 14.5, 3) if mode == "stack" else (8.5, 12.0, 4)
    cap_h = n * lead + 6
    box_h = h - LABEL_H - cap_h
    _photo(c, x, top - LABEL_H, w, box_h, photo, img)
    _caption(c, x, top - LABEL_H - box_h - lead - 1, w, photo["caption"], size, lead, n)


def header_overflows(snap: dict) -> bool:
    """1ページ目の見出し(概要を含む)が、紙の下の余白まで届いてしまうか。届くなら文字が欠けるので、承認の前に直してもらう。"""
    _fonts()
    return _header(canvas.Canvas(io.BytesIO(), pagesize=A4), snap, True) < MBOT


def layout(snap: dict) -> list[list[int]]:
    """どの写真をどのページに置くか(写真の添字の並び)。1ページ目は見出しの分だけ行が減る。"""
    cols, rows, _ = GRID[snap["case"]["per_page"]]
    n = len(snap["photos"])
    full_h = H - MTOP - MBOT
    cell_h = (full_h - GAP * (rows - 1)) / rows
    # 見出しの高さは内容で変わるので、仮のキャンバスに描いて測る
    probe = canvas.Canvas(io.BytesIO(), pagesize=A4)
    _fonts()
    avail = _header(probe, snap, True) - MBOT
    first_rows = max(0, int((avail + GAP) // (cell_h + GAP)))
    pages: list[list[int]] = [list(range(0, min(n, first_rows * cols)))]
    i = len(pages[0])
    while i < n:
        pages.append(list(range(i, min(n, i + rows * cols))))
        i += rows * cols
    return pages


def build(snap: dict, load_image: Callable[[str], bytes], *, draft: bool) -> bytes:
    """snap: {'case': {...}, 'issuer': {...}, 'photos': [...], 'version_no': int, 'approved_at': str}"""
    _fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1, pageCompression=1)
    case = snap["case"]
    c.setTitle(f"作業報告書 {case['site_name']}")
    c.setAuthor(snap["issuer"].get("company") or "")
    c.setSubject(case["id"])
    c.setCreator("site-photo-report")

    cols, rows, mode = GRID[case["per_page"]]
    cell_w = (W - MX * 2 - GAP * (cols - 1)) / cols
    cell_h = (H - MTOP - MBOT - GAP * (rows - 1)) / rows
    pages = layout(snap)
    for pi, idxs in enumerate(pages):
        top = _header(c, snap, draft) if pi == 0 else H - MTOP
        for k, idx in enumerate(idxs):
            photo = snap["photos"][idx]
            x = MX + (cell_w + GAP) * (k % cols)
            y_top = top - (cell_h + GAP) * (k // cols)
            _cell(c, mode, x, y_top, cell_w, cell_h, idx + 1, photo, load_image(photo["file_id"]))
        _footer(c, snap, pi + 1, len(pages), draft)
        c.showPage()
    c.save()
    return buf.getvalue()
