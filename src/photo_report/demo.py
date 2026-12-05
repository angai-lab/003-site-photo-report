"""見本の案件を入れる。写真は画像生成 AI で作った架空のもので、実在の現場・会社・人物ではない。"""
from __future__ import annotations

from pathlib import Path

from .store import Store

_DIR = Path(__file__).parent / "demo_photos"

ISSUER = {"company": "サンプル設備サービス(架空)", "contact": "〒000-0000 見本県見本市1-2-3 / TEL 00-0000-0000"}

CASES = [
    {
        "case": {"site_name": "みなと第2ビル 空調設備 定期点検", "client_name": "みなと不動産管理(架空)", "work_date": "2026-11-18",
                 "worker": "見本 太郎", "per_page": 4,
                 "summary": "屋上の室外機4台と、3階事務室の室内機を点検・清掃しました。\n熱交換器とフィルターの目詰まり、ドレン排水口の藻を取り除いています。冷媒圧力・運転電流に異常はありません。\n次回の点検は半年後を目安にしてください。"},
        "photos": [
            ("a01", "作業前", "屋上の室外機4台。架台と配管に目立つ損傷なし。"),
            ("a02", "作業前", "1号機の熱交換器。フィンにほこりが詰まっている。"),
            ("a03", "作業後", "同じ箇所。フィンを洗浄し、目詰まりを解消。"),
            ("a04", "作業中", "冷媒圧力を測定。運転時の圧力に異常なし。"),
            ("a05", "作業中", "電装箱を点検。端子のゆるみ・焼けなし。運転電流を測定。"),
            ("a06", "作業前", "3階事務室の室内機。フィルターにほこりが堆積。"),
            ("a07", "作業後", "フィルターを洗浄して取り付け。"),
            ("a08", "作業前", "ドレン排水口のまわりに藻が発生。排水の流れが悪い。"),
            ("a09", "作業後", "排水口を清掃し、通水を確認。"),
        ],
        "approve": "見本 花子",
    },
    {
        "case": {"site_name": "喫茶こもれび 客席の壁・床 補修", "client_name": "喫茶こもれび(架空)", "work_date": "2026-11-25",
                 "worker": "見本 次郎", "per_page": 4,
                 "summary": "定休日に、客席の壁紙の張り替え、床の傷の補修と再塗装、巾木の交換を行いました。\n什器は養生して移動せずに作業しています。塗装面は翌日の開店までに乾燥します。"},
        "photos": [
            ("b01", "作業前", "客席の全景。壁紙と床の補修範囲を確認。"),
            ("b02", "作業前", "窓側の壁。壁紙の継ぎ目がめくれ、すり傷がある。"),
            ("b03", "作業後", "壁紙を張り替え。継ぎ目と巾木まわりを仕上げ。"),
            ("b06", "作業中", "床と什器を養生し、壁紙を張り替え。"),
            ("b04", "作業前", "通路の床。椅子の引きずりによる傷と、つやの低下。"),
            ("b05", "作業後", "傷を補修し、表面を再塗装。"),
            ("b07", "作業前", "巾木の割れと浮き。床とのすき間あり。"),
            ("b08", "作業後", "巾木を交換し、すき間をシーリング。"),
        ],
    },
    {
        # わざと未完成にしてある(概要なし、説明のない写真あり)。不備の知らせ方を見るため。
        "case": {"site_name": "戸建て住宅 フェンス・門扉 補修", "client_name": "個人のお客様(架空)", "work_date": "2026-12-02",
                 "worker": "見本 太郎", "per_page": 6, "summary": ""},
        "photos": [
            ("c01", "作業前", "正面から。フェンスと門扉の補修範囲。"),
            ("c02", "作業前", "フェンス下段のさびと塗膜のはがれ。"),
            ("c08", "作業中", "さびを落とし、さび止めを塗布。"),
            ("c03", "作業後", "上塗りまで完了。"),
            ("c04", "作業前", "門扉の蝶番がさびて、扉が下がっている。"),
            ("c05", "作業後", "蝶番を交換し、建て付けを調整。"),
            ("c06", "その他", ""),
            ("c07", "その他", ""),
        ],
    },
]


def load(store: Store) -> int:
    """まだ無い見本の案件だけを作る。作った数を返す。"""
    have = {c["site_name"] for c in store.list_cases()}
    if not store.get_settings()["company"]:
        store.put_settings(ISSUER)
    made = 0
    for spec in CASES:
        if spec["case"]["site_name"] in have:
            continue
        case = store.create_case(spec["case"])
        for name, category, caption in spec["photos"]:
            got = store.add_photo(case["id"], (_DIR / f"{name}.jpg").read_bytes(), f"IMG_{name}.jpg", category)
            if caption:
                store.update_photo(case["id"], got["id"], {"caption": caption})
        if spec.get("approve"):
            store.approve(case["id"], spec["approve"])
        made += 1
    return made
