from __future__ import annotations

import io

import pytest
from PIL import Image

from photo_report.config import Limits, Settings
from photo_report.store import Store


def make_image(color=(120, 140, 160), size=(640, 480), fmt="JPEG", *, orientation: int | None = None, gps: bool = False, mark: bool = False) -> bytes:
    """テスト用の画像を作る。mark=True で左上だけ赤くして、向きを確かめられるようにする。"""
    im = Image.new("RGB", size, color)
    if mark:
        for x in range(size[0] // 4):
            for y in range(size[1] // 4):
                im.putpixel((x, y), (250, 10, 10))
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif[0x8825] = {1: "N", 2: (30.0, 0.0, 0.0), 3: "E", 4: (140.0, 0.0, 0.0)}
        exif[0x0110] = "TestPhone"
    buf = io.BytesIO()
    kw = {"exif": exif} if (orientation or gps) else {}
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


CASE = {"site_name": "テスト現場", "client_name": "テスト客先", "work_date": "2026-12-01", "worker": "試験 太郎", "summary": "点検しました。", "per_page": 4}


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", limits=Limits(max_file_bytes=2 * 1024 * 1024, max_pixels=4_000_000, max_photos_per_case=5))


@pytest.fixture
def store(settings):
    s = Store(settings)
    s.put_settings({"company": "テスト設備(架空)", "contact": "TEL 00-0000-0000"})
    return s


@pytest.fixture
def ready(store):
    """承認できる状態の案件(写真2枚、説明あり)。"""
    c = store.create_case(CASE)
    for i, cat in enumerate(("作業前", "作業後")):
        got = store.add_photo(c["id"], make_image(color=(40 + i * 90, 100, 100)), f"p{i}.jpg", cat)
        store.update_photo(c["id"], got["id"], {"caption": f"説明{i + 1}"})
    return c["id"]
