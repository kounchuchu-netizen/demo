# -*- coding: utf-8 -*-
"""最终交付前完整性校验：编码可读、无BOM、LF、数量对应、SHA-256 与原始一致。"""
import os, csv, hashlib

SRC = r"C:\Users\SoSer\Desktop\novel"
OUT = os.path.join(SRC, "novel_cleaned")
NORM, CORP, META = (os.path.join(OUT, d) for d in ("normalized", "corpus", "metadata"))

def sha(b): return hashlib.sha256(b).hexdigest()

src = sorted(f for f in os.listdir(SRC) if f.endswith(".txt"))
norm = sorted(os.listdir(NORM)); corp = sorted(os.listdir(CORP))
assert src == norm == corp, "文件集合不一致"

manifest = {r["file"]: r for r in csv.DictReader(open(os.path.join(META, "file_manifest.csv"), encoding="utf-8-sig"))}
problems = []

for f in src:
    raw = open(os.path.join(SRC, f), "rb").read()
    # manifest SHA 核对
    if manifest[f]["sha256"] != sha(raw):
        problems.append(f"{f}: SHA-256 与原始不符")
    for sub, d in (("L1", NORM), ("L2", CORP)):
        b = open(os.path.join(d, f), "rb").read()
        if b[:3] == b"\xef\xbb\xbf": problems.append(f"{f} {sub}: 残留 BOM")
        if b"\r\n" in b: problems.append(f"{f} {sub}: 残留 CRLF")
        try:
            t = b.decode("utf-8")
            if "\ufffd" in t: problems.append(f"{f} {sub}: 含 U+FFFD")
            if not t.strip(): problems.append(f"{f} {sub}: 空文件")
        except UnicodeDecodeError:
            problems.append(f"{f} {sub}: UTF-8 解码失败")

print(f"文件数: 原始 {len(src)} / L1 {len(norm)} / L2 {len(corp)}")
print(f"章节索引: {sum(1 for _ in open(os.path.join(META,'chapter_index.csv'), encoding='utf-8-sig'))-1} 条")
print("问题:", problems if problems else "无")
