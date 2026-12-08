# -*- coding: utf-8 -*-
"""第五步质量检查：数量对应、空/截断、乱码异常字符、前后对比、误删抽检。输出 QC 摘要。"""
import os, csv, json, hashlib, re

SRC = r"C:\Users\SoSer\Desktop\novel"
OUT = os.path.join(SRC, "novel_cleaned")
NORM = os.path.join(OUT, "normalized")
CORP = os.path.join(OUT, "corpus")
META = os.path.join(OUT, "metadata")

def sha(b): return hashlib.sha256(b).hexdigest()

def main():
    src_files = sorted(f for f in os.listdir(SRC) if f.endswith(".txt") and os.path.isfile(os.path.join(SRC, f)))
    norm_files = sorted(f for f in os.listdir(NORM) if f.endswith(".txt"))
    corp_files = sorted(f for f in os.listdir(CORP) if f.endswith(".txt"))

    qc = []
    issues = []

    # 数量对应
    if len(src_files) != len(norm_files):
        issues.append(f"原始 {len(src_files)} 与 L1 {len(norm_files)} 数量不一致")
    if len(src_files) != len(corp_files):
        issues.append(f"原始 {len(src_files)} 与 L2 {len(corp_files)} 数量不一致")
    if set(src_files) != set(norm_files):
        issues.append(f"L1 文件名集合与原始不一致: 缺 {set(src_files)-set(norm_files)} 多 {set(norm_files)-set(src_files)}")
    if set(src_files) != set(corp_files):
        issues.append(f"L2 文件名集合与原始不一致")

    manifest = {r["file"]: r for r in csv.DictReader(open(os.path.join(META, "file_manifest.csv"), encoding="utf-8-sig"))}

    for f in src_files:
        raw = open(os.path.join(SRC, f), "rb").read()
        np = os.path.join(NORM, f); cp = os.path.join(CORP, f)
        ntext = open(np, encoding="utf-8").read() if os.path.exists(np) else ""
        ctext = open(cp, encoding="utf-8").read() if os.path.exists(cp) else ""
        row = {"file": f}
        # 空/截断
        row["raw_bytes"] = len(raw)
        row["norm_bytes"] = len(ntext.encode("utf-8"))
        row["corp_bytes"] = len(ctext.encode("utf-8"))
        row["empty_norm"] = ntext.strip() == ""
        row["empty_corp"] = ctext.strip() == ""
        row["truncated"] = ntext and ntext[-1] not in "。！？…」』”）.．" and len(ntext) > 200
        # 乱码/异常字符
        row["fffd"] = ntext.count("\ufffd")
        row["priv"] = sum(1 for ch in ntext if 0xE000 <= ord(ch) <= 0xF8FF)
        row["ctrl"] = sum(1 for ch in ntext if ord(ch) < 32 and ch not in "\n\t")
        # 前后对比
        m = manifest.get(f, {})
        row["raw_chars"] = int(m.get("raw_chars", 0))
        row["norm_chars"] = len(ntext)
        row["corp_chars"] = len(ctext)
        row["chapters"] = m.get("chapters", "?")
        row["clean_ratio"] = m.get("clean_ratio", "?")
        # L1 字符数应 <= 原始（去缩进/零宽后略减，不应暴涨）
        if len(ntext) > len(raw.decode("gb18030", errors="replace")) * 1.05:
            issues.append(f"{f}: L1 字符数异常偏多")
        if row["empty_norm"]: issues.append(f"{f}: L1 为空")
        if row["empty_corp"]: issues.append(f"{f}: L2 为空")
        if row["fffd"] > 0: issues.append(f"{f}: 含替换符 U+FFFD {row['fffd']}")
        if row["priv"] > 0: issues.append(f"{f}: 含私用区字符 {row['priv']}")
        qc.append(row)

    with open(os.path.join(META, "qc_summary.csv"), "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(qc[0].keys()))
        w.writeheader(); w.writerows(qc)

    print(f"原始 {len(src_files)} / L1 {len(norm_files)} / L2 {len(corp_files)}")
    print(f"问题数: {len(issues)}")
    for i in issues: print("  !", i)
    print("\n逐本对比：")
    for r in qc:
        print(f"  {r['file']:<26} 原始字={r['raw_chars']:<6} L1={r['norm_chars']:<6} L2={r['corp_chars']:<6} "
              f"章={r['chapters']:<3} 清洗率={r['clean_ratio']} 空={r['empty_norm']}/{r['empty_corp']} 乱码={r['fffd']}")

if __name__ == "__main__":
    main()
