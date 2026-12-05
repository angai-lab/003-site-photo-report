"""目視の確認用: 見本の3案件を、1ページの写真数 4・2・6 で PDF にし、ページを画像にして並べる。

使い方: python tools/render_check.py <出力フォルダ>  (pdftoppm が要る)
"""
import pathlib
import subprocess
import sys

from PIL import Image

from photo_report import demo
from photo_report.config import Settings
from photo_report.store import Store

d = pathlib.Path(sys.argv[1]); d.mkdir(parents=True, exist_ok=True)
st = Store(Settings(data_dir=d / "data")); demo.load(st)
for cid, pp in zip(sorted(c["id"] for c in st.list_cases()), (4, 2, 6)):
    st.update_case(cid, {"per_page": pp}); (d / f"{cid}.pdf").write_bytes(st.draft_pdf(cid))
    subprocess.run(["pdftoppm", "-r", "70", "-png", str(d / f"{cid}.pdf"), str(d / cid)], check=True)
    ims = [Image.open(p) for p in sorted(d.glob(f"{cid}-*.png"))][:3]
    out = Image.new("RGB", (sum(i.width for i in ims) + 16 * (len(ims) + 1), ims[0].height + 32), (90, 93, 88)); x = 16
    for i in ims:
        out.paste(i, (x, 16)); x += i.width + 16
    out.save(d / f"sheet-{cid}.png"); print(cid, pp, len(ims))
