"""上限と保存先。値を1か所に集めるのは、テストで小さい上限に差し替えるため。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

CATEGORIES = ("作業前", "作業中", "作業後", "その他")
PER_PAGE_CHOICES = (2, 4, 6)


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 15 * 1024 * 1024
    max_pixels: int = 50_000_000
    max_photos_per_case: int = 60
    long_side: int = 2000      # 保存する写しの長辺。A4 に2枚並べても 300dpi 弱を保てる大きさ
    thumb_side: int = 560
    caption_max: int = 100     # PDF の説明欄(4行)に必ず収まる長さ
    text_max: int = 80
    summary_max: int = 600


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    limits: Limits = Limits()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "photo-report.sqlite3"

    @property
    def cases_dir(self) -> Path:
        return self.data_dir / "cases"
