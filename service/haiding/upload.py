"""读取海鼎导出的分仓订单信息表（CSV / XLS / XLSX，sheet 名任意，表头固定为 F260081 版式）。"""
from pathlib import Path

import pandas as pd

from .columns import IMPORT_REQUIRED


def normalize_header(value):
    """匹配表头时忽略空格、换行、全角空格。"""
    return "" if value is None else "".join(str(value).replace("　", " ").split())


def find_col(columns, aliases):
    """在 columns 里按别名匹配，返回原列名或 None。先精确，再包含。"""
    norm = {normalize_header(c): c for c in columns}
    for a in aliases:
        col = norm.get(normalize_header(a))
        if col is not None:
            return col
    for a in aliases:
        na = normalize_header(a)
        if not na:
            continue
        for k, orig in norm.items():
            if na in k:
                return orig
    return None


def read_upload_table(source, filename=""):
    """接受路径 / 二进制 buf。返回 DataFrame，列名保留原始上传表头。"""
    suffix = Path(filename).suffix.lower() if filename else ""
    if not suffix and hasattr(source, "read"):
        pos = source.tell()
        head = source.read(4)
        source.seek(pos)
        if head[:2] == b"PK":
            suffix = ".xlsx"
        elif head[:4] == b"\xd0\xcf\x11\xe0":
            suffix = ".xls"
        else:
            suffix = ".csv"

    if suffix == ".csv":
        last = None
        for enc in ("utf-8-sig", "gb18030", "gbk"):
            try:
                if hasattr(source, "seek"):
                    source.seek(0)
                return pd.read_csv(source, encoding=enc, dtype=object)
            except UnicodeDecodeError as e:
                last = e
        raise ValueError(f"CSV 编码无法识别:{last}")

    if suffix not in (".xls", ".xlsx"):
        raise ValueError("请上传 CSV / XLS / XLSX 格式的分仓订单信息表")

    book = pd.ExcelFile(source)
    required = [normalize_header(x) for x in IMPORT_REQUIRED]
    for sheet in book.sheet_names:
        raw = pd.read_excel(book, sheet_name=sheet, header=None, dtype=object)
        # 表头一般在第 0 行，兜底扫前 20 行
        for i in range(min(20, len(raw))):
            row = raw.iloc[i].tolist()
            headers = [normalize_header(v) for v in row]
            if all(r in headers for r in required):
                data = raw.iloc[i + 1:].copy()
                data.columns = row
                data = data.loc[:, [c for c in data.columns
                                    if c is not None and not (isinstance(c, float) and pd.isna(c))]]
                return data.dropna(how="all").reset_index(drop=True)
    raise ValueError("上传表未找到固定表头:" + "、".join(IMPORT_REQUIRED))
