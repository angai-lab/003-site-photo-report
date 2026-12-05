"""案件・写真・版の保存と、業務の決まり。

決まりの要点:
- 写真の写しは作ったら変えない。回転は新しい写しを作る(承認版が古い写しを参照しているかもしれないため)。
- 承認は、その時点の内容を写し取って版にする。版の PDF と台帳は保存したものを返し、作り直さない。
- ファイルを先に書き、最後にデータベースを確定する。途中で失敗したら、書いたファイルを消す。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Iterator

from . import images, pdf
from .config import CATEGORIES, PER_PAGE_CHOICES, Settings
from .errors import AppError, Conflict, NotFound

SCHEMA_VERSION = "1"
_CASE_ID = re.compile(r"^C-\d{4,6}$")
_HEX = re.compile(r"^[0-9a-f]{32}$")

_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE cases(
  id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE,
  site_name TEXT NOT NULL DEFAULT '', client_name TEXT NOT NULL DEFAULT '',
  work_date TEXT NOT NULL DEFAULT '', worker TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '', per_page INTEGER NOT NULL DEFAULT 4,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE photos(
  id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, category TEXT NOT NULL, caption TEXT NOT NULL DEFAULT '',
  file_id TEXT NOT NULL, sha256 TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
  orig_name TEXT NOT NULL DEFAULT '', orig_sha256 TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX photos_case ON photos(case_id, position);
CREATE TABLE versions(
  case_id TEXT NOT NULL REFERENCES cases(id), version_no INTEGER NOT NULL,
  approved_at TEXT NOT NULL, approver TEXT NOT NULL, snapshot TEXT NOT NULL,
  pdf_sha256 TEXT NOT NULL, PRIMARY KEY(case_id, version_no));
"""

_SETTING_KEYS = ("company", "contact")
_CASE_FIELDS = ("site_name", "client_name", "work_date", "worker", "summary", "per_page")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clean(v: object, limit: int, *, multiline: bool = False) -> str:
    """制御文字を落として前後の空白を取る。長さの上限を超えたら断る(黙って切らない)。"""
    if not isinstance(v, str):
        raise AppError("文字で入力してください。")
    keep = "\n" if multiline else ""
    s = "".join(ch for ch in v.replace("\r\n", "\n").replace("\r", "\n") if ch in keep or (ch >= " " and ch != "\x7f"))
    s = s.strip()
    if len(s) > limit:
        raise AppError(f"長すぎます({len(s)}文字)。{limit}文字までにしてください。", code="too_long")
    return s


class Store:
    def __init__(self, settings: Settings):
        self.s = settings
        self.s.data_dir.mkdir(parents=True, exist_ok=True)
        self.s.cases_dir.mkdir(exist_ok=True)
        fresh = not self.s.db_path.exists()
        with self._db() as db:
            if fresh:
                for stmt in filter(None, (x.strip() for x in _SCHEMA.split(";"))):
                    db.execute(stmt)  # executescript は取引を勝手に確定するので使わない
                db.execute("INSERT INTO meta VALUES('schema', ?)", (SCHEMA_VERSION,))
            else:
                try:
                    row = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
                except sqlite3.DatabaseError:
                    row = None
                if not row or row[0] != SCHEMA_VERSION:
                    # 形の合わないデータに書き込むと壊すので、何もせず止まる
                    raise AppError(f"保存フォルダのデータの形が、このアプリと合いません: {self.s.db_path}", code="schema")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.s.db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # ---------- 道 ----------
    def _case_dir(self, case_id: str) -> Path:
        if not _CASE_ID.match(case_id or ""):
            raise NotFound("案件が見つかりません。")
        return self.s.cases_dir / case_id

    def _img(self, case_id: str, file_id: str, kind: str = "img") -> Path:
        if not _HEX.match(file_id or ""):
            raise NotFound("写真が見つかりません。")
        return self._case_dir(case_id) / kind / f"{file_id}.jpg"

    def image_bytes(self, case_id: str, file_id: str, *, thumb: bool = False) -> bytes:
        p = self._img(case_id, file_id, "thumb" if thumb else "img")
        if not p.is_file():
            raise NotFound("写真が見つかりません。")
        return p.read_bytes()

    # ---------- 設定 ----------
    def get_settings(self) -> dict:
        with self._db() as db:
            got = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings")}
        return {k: got.get(k, "") for k in _SETTING_KEYS}

    def put_settings(self, data: dict) -> dict:
        vals = {k: _clean(data.get(k, ""), 120) for k in _SETTING_KEYS}
        with self._db() as db:
            for k, v in vals.items():
                db.execute("INSERT INTO settings VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        return vals

    # ---------- 案件 ----------
    def _case_fields(self, data: dict, *, partial: bool) -> dict:
        lim = self.s.limits
        out: dict = {}
        for k in _CASE_FIELDS:
            if k not in data:
                if partial:
                    continue
                data = {**data, k: 4 if k == "per_page" else ""}
            v = data[k]
            if k == "per_page":
                if v not in PER_PAGE_CHOICES:
                    raise AppError("1ページの写真数は 2・4・6 から選んでください。")
                out[k] = v
            elif k == "work_date":
                v = _clean(v, 10)
                if v:
                    try:
                        date.fromisoformat(v)
                    except ValueError:
                        raise AppError("作業日は 2026-12-05 の形で入力してください。", code="date") from None
                out[k] = v
            elif k == "summary":
                out[k] = _clean(v, lim.summary_max, multiline=True)
            else:
                out[k] = _clean(v, lim.text_max)
        return out

    def create_case(self, data: dict) -> dict:
        f = self._case_fields(data, partial=False)
        now = _now()
        with self._db() as db:
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM cases").fetchone()[0]
            cid = f"C-{seq:04d}"
            db.execute("INSERT INTO cases(id, seq, site_name, client_name, work_date, worker, summary, per_page, created_at, updated_at)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (cid, seq, f["site_name"], f["client_name"], f["work_date"], f["worker"], f["summary"], f["per_page"], now, now))
        return self.get_case(cid)

    def update_case(self, case_id: str, data: dict) -> dict:
        self._case_dir(case_id)
        f = self._case_fields(data, partial=True)
        if f:
            with self._db() as db:
                cur = db.execute(f"UPDATE cases SET {', '.join(k + '=?' for k in f)}, updated_at=? WHERE id=?",
                                 (*f.values(), _now(), case_id))
                if cur.rowcount == 0:
                    raise NotFound("案件が見つかりません。")
        return self.get_case(case_id)

    def delete_case(self, case_id: str) -> None:
        d = self._case_dir(case_id)
        with self._db() as db:
            if db.execute("SELECT 1 FROM versions WHERE case_id=?", (case_id,)).fetchone():
                # 客先に出した可能性のある記録を、画面の操作ひとつで消せないようにする
                raise Conflict("承認した版のある案件は消せません。", code="has_versions")
            if db.execute("DELETE FROM cases WHERE id=?", (case_id,)).rowcount == 0:
                raise NotFound("案件が見つかりません。")
        shutil.rmtree(d, ignore_errors=True)

    def _photos(self, db: sqlite3.Connection, case_id: str) -> list[dict]:
        return [dict(r) for r in db.execute(
            "SELECT id, position, category, caption, file_id, sha256, width, height, orig_name, orig_sha256"
            " FROM photos WHERE case_id=? ORDER BY position, created_at, id", (case_id,))]

    def _snapshot(self, db: sqlite3.Connection, case_id: str) -> dict:
        row = db.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise NotFound("案件が見つかりません。")
        case = {k: row[k] for k in ("id", *_CASE_FIELDS)}
        st = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings")}
        photos = [{k: p[k] for k in ("category", "caption", "file_id", "sha256", "width", "height", "orig_name", "orig_sha256")}
                  for p in self._photos(db, case_id)]
        return {"case": case, "issuer": {k: st.get(k, "") for k in _SETTING_KEYS}, "photos": photos}

    @staticmethod
    def _digest(snap: dict) -> str:
        core = {k: snap[k] for k in ("case", "issuer", "photos")}
        return hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def issues(snap: dict) -> list[dict]:
        """承認の前に直してもらうこと。field は画面でその場所へ飛ぶための目印。"""
        c, out = snap["case"], []
        for key, label in (("site_name", "現場名"), ("client_name", "客先名"), ("work_date", "作業日"), ("worker", "担当者"), ("summary", "作業の概要")):
            if not c[key]:
                out.append({"field": key, "message": f"{label}が入っていません。"})
        if not snap["issuer"]["company"]:
            out.append({"field": "settings", "message": "発行者(自社の名前)が設定されていません。"})
        # 改行の多い概要は、文字数の上限内でも1ページ目からはみ出す。黙って欠けさせず、ここで止める。
        if c["summary"] and pdf.header_overflows(snap):
            out.append({"field": "summary", "message": "作業の概要が長く、報告書の1ページ目に収まりません。行を減らしてください。"})
        if not snap["photos"]:
            out.append({"field": "photos", "message": "写真が1枚もありません。"})
        for i, p in enumerate(snap["photos"], 1):
            if not p["caption"]:
                out.append({"field": f"photo:{p['file_id']}", "message": f"{i}枚目の写真に説明がありません。"})
        return out

    def _status(self, db: sqlite3.Connection, case_id: str, snap: dict) -> dict:
        last = db.execute("SELECT version_no, snapshot, approved_at FROM versions WHERE case_id=? ORDER BY version_no DESC LIMIT 1",
                          (case_id,)).fetchone()
        if not last:
            return {"state": "draft", "label": "下書き", "version_no": 0}
        same = self._digest(json.loads(last["snapshot"])) == self._digest(snap)
        return {"state": "approved" if same else "changed",
                "label": f"第{last['version_no']}版 承認済み" if same else f"第{last['version_no']}版の承認後に変更あり",
                "version_no": last["version_no"]}

    def get_case(self, case_id: str) -> dict:
        self._case_dir(case_id)
        with self._db() as db:
            snap = self._snapshot(db, case_id)
            row = db.execute("SELECT created_at, updated_at FROM cases WHERE id=?", (case_id,)).fetchone()
            photos = self._photos(db, case_id)
            versions = [dict(r) for r in db.execute(
                "SELECT version_no, approved_at, approver, pdf_sha256, snapshot FROM versions WHERE case_id=? ORDER BY version_no DESC", (case_id,))]
            status = self._status(db, case_id, snap)
        for v in versions:
            # 版ごとの枚数は、その版が固定した内容から数える(いまの下書きの枚数ではない)
            v["photo_count"] = len(json.loads(v.pop("snapshot"))["photos"])
        return {**snap["case"], "created_at": row["created_at"], "updated_at": row["updated_at"],
                "photos": photos, "issues": self.issues(snap), "status": status, "versions": versions,
                "pages": len(pdf.layout(snap))}

    def list_cases(self, q: str = "") -> list[dict]:
        q = (q or "").strip().lower()
        out = []
        with self._db() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM cases ORDER BY work_date DESC, seq DESC")]
            for cid in ids:
                snap = self._snapshot(db, cid)
                c = snap["case"]
                if q and q not in " ".join((c["id"], c["site_name"], c["client_name"], c["worker"], c["summary"])).lower():
                    continue
                out.append({**{k: c[k] for k in ("id", "site_name", "client_name", "work_date", "worker")},
                            "photo_count": len(snap["photos"]), "thumbs": [p["file_id"] for p in snap["photos"][:5]],
                            "issue_count": len(self.issues(snap)), "status": self._status(db, cid, snap)})
        return out

    # ---------- 写真 ----------
    def _write_image(self, case_id: str, n: images.Normalized) -> str:
        file_id = uuid.uuid4().hex
        for kind, data in (("img", n.jpeg), ("thumb", n.thumb)):
            p = self._img(case_id, file_id, kind)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, p)
        return file_id

    def _drop_image(self, case_id: str, file_id: str) -> None:
        for kind in ("img", "thumb"):
            self._img(case_id, file_id, kind).unlink(missing_ok=True)

    def _referenced(self, db: sqlite3.Connection, case_id: str) -> set[str]:
        used = {r["file_id"] for r in db.execute("SELECT file_id FROM photos WHERE case_id=?", (case_id,))}
        for r in db.execute("SELECT snapshot FROM versions WHERE case_id=?", (case_id,)):
            used |= {p["file_id"] for p in json.loads(r["snapshot"])["photos"]}
        return used

    def add_photo(self, case_id: str, data: bytes, orig_name: str, category: str | None = None) -> dict:
        self._case_dir(case_id)
        # 追加した直後の区分は、一覧の最後のもの(既定では「その他」)。名前を変えても、ここは直さずに済む
        category = category or CATEGORIES[-1]
        if category not in CATEGORIES:
            raise AppError("区分が正しくありません。")
        with self._db() as db:
            if not db.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone():
                raise NotFound("案件が見つかりません。")
            count = db.execute("SELECT COUNT(*) FROM photos WHERE case_id=?", (case_id,)).fetchone()[0]
        if count >= self.s.limits.max_photos_per_case:
            raise AppError(f"1つの案件に入れられる写真は {self.s.limits.max_photos_per_case} 枚までです。", code="too_many")
        n = images.normalize(data, self.s.limits)
        # 元のファイル名は表示と台帳にだけ使う。保存先の名前には使わない。
        name = "".join(ch for ch in os.path.basename(orig_name or "").replace("\\", "/").split("/")[-1] if ch >= " " and ch != "\x7f")[:120]
        file_id = self._write_image(case_id, n)
        pid = uuid.uuid4().hex
        try:
            with self._db() as db:
                count, pos = db.execute("SELECT COUNT(*), COALESCE(MAX(position), 0) + 1 FROM photos WHERE case_id=?", (case_id,)).fetchone()
                if count >= self.s.limits.max_photos_per_case:
                    raise AppError(f"1つの案件に入れられる写真は {self.s.limits.max_photos_per_case} 枚までです。", code="too_many")
                db.execute("INSERT INTO photos(id, case_id, position, category, caption, file_id, sha256, width, height, orig_name, orig_sha256, created_at)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (pid, case_id, pos, category, "", file_id, n.sha256, n.width, n.height, name, n.orig_sha256, _now()))
                db.execute("UPDATE cases SET updated_at=? WHERE id=?", (_now(), case_id))
        except BaseException:
            self._drop_image(case_id, file_id)
            raise
        return {"id": pid, "file_id": file_id}

    def update_photo(self, case_id: str, photo_id: str, data: dict) -> None:
        self._case_dir(case_id)
        sets: dict = {}
        if "category" in data:
            if data["category"] not in CATEGORIES:
                raise AppError("区分が正しくありません。")
            sets["category"] = data["category"]
        if "caption" in data:
            sets["caption"] = _clean(data["caption"], self.s.limits.caption_max)
        if not sets:
            return
        with self._db() as db:
            cur = db.execute(f"UPDATE photos SET {', '.join(k + '=?' for k in sets)} WHERE id=? AND case_id=?",
                             (*sets.values(), photo_id, case_id))
            if cur.rowcount == 0:
                raise NotFound("写真が見つかりません。")
            db.execute("UPDATE cases SET updated_at=? WHERE id=?", (_now(), case_id))

    def reorder(self, case_id: str, ids: list) -> None:
        self._case_dir(case_id)
        with self._db() as db:
            have = [r["id"] for r in db.execute("SELECT id FROM photos WHERE case_id=?", (case_id,))]
            if not isinstance(ids, list) or sorted(map(str, ids)) != sorted(have):
                # 画面が古いまま並べ替えた場合。黙って一部だけ並べ替えると順番が壊れる
                raise Conflict("写真の一覧が変わっています。画面を読み込み直してください。", code="stale")
            for i, pid in enumerate(ids, 1):
                db.execute("UPDATE photos SET position=? WHERE id=? AND case_id=?", (i, pid, case_id))
            db.execute("UPDATE cases SET updated_at=? WHERE id=?", (_now(), case_id))

    def rotate_photo(self, case_id: str, photo_id: str) -> None:
        self._case_dir(case_id)
        with self._db() as db:
            row = db.execute("SELECT file_id FROM photos WHERE id=? AND case_id=?", (photo_id, case_id)).fetchone()
        if not row:
            raise NotFound("写真が見つかりません。")
        old = row["file_id"]
        n = images.rotate(self.image_bytes(case_id, old), self.s.limits)
        new = self._write_image(case_id, n)
        try:
            with self._db() as db:
                db.execute("UPDATE photos SET file_id=?, sha256=?, width=?, height=? WHERE id=? AND case_id=?",
                           (new, n.sha256, n.width, n.height, photo_id, case_id))
                db.execute("UPDATE cases SET updated_at=? WHERE id=?", (_now(), case_id))
                keep = old in self._referenced(db, case_id)
        except BaseException:
            self._drop_image(case_id, new)
            raise
        if not keep:
            self._drop_image(case_id, old)

    def remove_photo(self, case_id: str, photo_id: str) -> None:
        self._case_dir(case_id)
        with self._db() as db:
            row = db.execute("SELECT file_id FROM photos WHERE id=? AND case_id=?", (photo_id, case_id)).fetchone()
            if not row:
                raise NotFound("写真が見つかりません。")
            db.execute("DELETE FROM photos WHERE id=?", (photo_id,))
            db.execute("UPDATE cases SET updated_at=? WHERE id=?", (_now(), case_id))
            keep = row["file_id"] in self._referenced(db, case_id)
        if not keep:
            self._drop_image(case_id, row["file_id"])

    # ---------- PDF・承認・版 ----------
    def draft_pdf(self, case_id: str) -> bytes:
        self._case_dir(case_id)
        with self._db() as db:
            snap = self._snapshot(db, case_id)
        snap.update(version_no=0, approved_at="")
        return pdf.build(snap, lambda fid: self.image_bytes(case_id, fid), draft=True)

    def _version_dir(self, case_id: str, no: int) -> Path:
        return self._case_dir(case_id) / "versions" / f"v{int(no)}"

    def approve(self, case_id: str, approver: str) -> dict:
        approver = _clean(approver, self.s.limits.text_max)
        if not approver:
            raise AppError("承認する人の名前を入力してください。", code="approver")
        self._case_dir(case_id)
        with self._db() as db:
            snap = self._snapshot(db, case_id)
            problems = self.issues(snap)
            if problems:
                raise Conflict("直すところが残っています: " + problems[0]["message"], code="issues")
            st = self._status(db, case_id, snap)
            if st["state"] == "approved":
                raise Conflict("この内容は、すでに承認済みです。", code="already")
            no = st["version_no"] + 1
            snap.update(version_no=no, approved_at=_now(), approver=approver)
            body = pdf.build(snap, lambda fid: self.image_bytes(case_id, fid), draft=False)
            final = self._version_dir(case_id, no)
            tmp = final.with_name(final.name + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            try:
                (tmp / "report.pdf").write_bytes(body)
                (tmp / "ledger.csv").write_bytes(ledger_csv(snap))
                db.execute("INSERT INTO versions(case_id, version_no, approved_at, approver, snapshot, pdf_sha256) VALUES(?,?,?,?,?,?)",
                           (case_id, no, snap["approved_at"], approver, json.dumps(snap, ensure_ascii=False, sort_keys=True),
                            hashlib.sha256(body).hexdigest()))
                # この番号の版は記録に無い(上で確かめた)。それでもフォルダがあれば、前回の承認が最後の記録の直前で止まった残り。
                # 残したままだと置き換えが失敗し続け、この案件を承認できなくなるので、先にどける。
                shutil.rmtree(final, ignore_errors=True)
                os.replace(tmp, final)  # ここを過ぎたら、あとは COMMIT だけ
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
        return {"version_no": no}

    def version_file(self, case_id: str, no: int, name: str) -> bytes:
        if name not in ("report.pdf", "ledger.csv"):
            raise NotFound()
        with self._db() as db:
            if not db.execute("SELECT 1 FROM versions WHERE case_id=? AND version_no=?", (case_id, no)).fetchone():
                raise NotFound("その版はありません。")
        p = self._version_dir(case_id, no) / name
        if not p.is_file():
            raise NotFound("版のファイルが見つかりません。保存フォルダを確かめてください。")
        return p.read_bytes()


def _guard(v: str) -> str:
    # 表計算ソフトが式として実行してしまう書き出しを、文字として開かせる
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def ledger_csv(snap: dict) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["番号", "区分", "説明", "元のファイル名", "元のファイルのSHA-256", "報告書の画像のSHA-256", "幅", "高さ"])
    for i, p in enumerate(snap["photos"], 1):
        w.writerow([i, p["category"], _guard(p["caption"]), _guard(p["orig_name"]), p["orig_sha256"], p["sha256"], p["width"], p["height"]])
    # Excel がそのまま日本語で開けるように BOM を付ける
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")
