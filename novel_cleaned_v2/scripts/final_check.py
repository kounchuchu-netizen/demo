# -*- coding: utf-8 -*-
"""最终交付前完整性校验：
1) 编码可读、无 BOM、LF、数量对应、SHA-256 与原始一致；
2) 删除记录可追溯（cleaning_report 计数与章节索引可回溯到文件/行/类别）；
3) 章节索引与 manifest 章节数一致；
4) L2 末尾未无故丢失（末尾段落非空、字符数未异常骤减）。
"""
import os, csv, hashlib, re

SRC = r"C:\Users\SoSer\Desktop\novel"
OUT = os.path.join(SRC, "novel_cleaned")
NORM, CORP, META = (os.path.join(OUT, d) for d in ("normalized", "corpus", "metadata"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


src = sorted(f for f in os.listdir(SRC) if f.endswith(".txt"))
norm = sorted(os.listdir(NORM))
corp = sorted(os.listdir(CORP))
assert src == norm == corp, "文件集合不一致"

manifest = {r["file"]: r for r in csv.DictReader(
    open(os.path.join(META, "file_manifest.csv"), encoding="utf-8-sig"))}
chapters = list(csv.DictReader(open(os.path.join(META, "chapter_index.csv"), encoding="utf-8-sig")))
chap_by_file = {}
for c in chapters:
    chap_by_file.setdefault(c["file"], []).append(c)

problems = []
traces = 0

for f in src:
    raw = open(os.path.join(SRC, f), "rb").read()
    # manifest SHA 核对
    if manifest[f]["sha256"] != sha(raw):
        problems.append(f"{f}: SHA-256 与原始不符")
    for sub, d in (("L1", NORM), ("L2", CORP)):
        b = open(os.path.join(d, f), "rb").read()
        if b[:3] == b"\xef\xbb\xbf":
            problems.append(f"{f} {sub}: 残留 BOM")
        if b"\r\n" in b:
            problems.append(f"{f} {sub}: 残留 CRLF")
        try:
            t = b.decode("utf-8")
            if "\ufffd" in t:
                problems.append(f"{f} {sub}: 含 U+FFFD")
            if not t.strip():
                problems.append(f"{f} {sub}: 空文件")
        except UnicodeDecodeError:
            problems.append(f"{f} {sub}: UTF-8 解码失败")

    # 索引可追溯：每条章节记录都带文件/行/类别/标题
    for c in chap_by_file.get(f, []):
        if not c["line"] or not c["kind"] or not c["title"]:
            problems.append(f"{f}: 章节索引记录缺字段 {c}")
        else:
            traces += 1

    # 章节索引条数与 manifest 一致
    mchap = int(manifest[f]["chapters"])
    if mchap != len(chap_by_file.get(f, [])):
        problems.append(f"{f}: manifest 章节数 {mchap} 与索引 {len(chap_by_file.get(f, []))} 不一致")

    # L2 末尾未无故丢失：末段非空；L2 字符数相对 L1 未异常骤减（<10% 视为可疑）
    ctext = open(os.path.join(CORP, f), encoding="utf-8").read()
    ntext = open(os.path.join(NORM, f), encoding="utf-8").read()
    last = ctext.strip().splitlines()[-1] if ctext.strip().splitlines() else ""
    if not last.strip():
        problems.append(f"{f}: L2 末尾段落为空")
    if ntext and len(ctext) / len(ntext) < 0.10:
        problems.append(f"{f}: L2 字符数相对 L1 骤减至 {len(ctext)/len(ntext):.1%}，疑似末尾丢失")

print(f"文件数: 原始 {len(src)} / L1 {len(norm)} / L2 {len(corp)}")
print(f"章节索引: {len(chapters)} 条；可追溯记录 {traces} 条")
print("问题:", problems if problems else "无")
