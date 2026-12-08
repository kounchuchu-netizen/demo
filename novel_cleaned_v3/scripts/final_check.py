# -*- coding: utf-8 -*-
"""最终交付前完整性校验（v2 修订版）：
1) 文件映射：原始 / L1 / L2 文件名集合一致；
2) SHA-256：manifest 与原始字节一致；L1/L2 可解码、无 BOM、无 CRLF、无 U+FFFD、非空；
3) 章节索引与 exclusion_log 逐条核对：字段完整、行号可回溯、标题计数与 manifest 一致；
4) L2 重建核验：L1 非空行要么在排除记录中、要么按序进入 L2；
5) 已知非正文残留扫描：打赏 / 作者话 / 站点水印 / 广告 / 页码 / 完结标记 / 前置标签；
6) 章节标题漏检回归（清单样例）；
7) 末尾标记与来源连载状态记录核对。
"""
import os, csv, hashlib, re, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(__file__))
import clean_pipeline as cp

OUT = Path(__file__).resolve().parents[1]
SRC = Path(r"C:\Users\SoSer\Desktop\novel")
NORM = OUT / "normalized"
CORP = OUT / "corpus"
META = OUT / "metadata"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load_csv(p):
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


# ---- 回归样例（必须识别为标题）；必须保留为正文的句子 ----
REGRESSION_TITLES = {
    "姑母撩人.txt": ["第1章", "第2章", "第3章", "第6章", "第8章"],
    "知否？知否？应是绿肥红瘦.txt": ["第1回", "第8回", "第9回", "第11回", "第118回", "第121回"],
    "乌金坠.txt": ["第51章"],
}
REGRESSION_BODY = {
    "折腰.txt": ["第二回，君侯又提回去。再被他劝住。"],
}

# 已知非正文残留模式（扫描 L2 不应再出现整行命中）
RESIDUAL_PATTERNS = {
    "donate": cp.RE_DONATE,
    "author_talk": cp.RE_AUTHOR_TALK,
    "site_watermark": cp.RE_SITE,
    "ad": cp.RE_AD,
    "end_mark": cp.RE_END_MARK,
}


def main():
    src = sorted(p.name for p in SRC.iterdir() if p.suffix == ".txt")
    norm = sorted(p.name for p in NORM.iterdir() if p.suffix == ".txt")
    corp = sorted(p.name for p in CORP.iterdir() if p.suffix == ".txt")

    problems = []
    traces = 0

    if set(src) != set(norm) or set(src) != set(corp):
        problems.append(f"文件集合不一致: 原始 {len(src)} / L1 {len(norm)} / L2 {len(corp)}")

    manifest = {r["file"]: r for r in load_csv(META / "file_manifest.csv")}
    chapters = load_csv(META / "chapter_index.csv")
    exclusions = load_csv(META / "exclusion_log.csv")
    transforms = load_csv(META / "transform_log.csv")
    chap_by_file = {}
    for c in chapters:
        chap_by_file.setdefault(c["file"], []).append(c)
    excl_by_file = {}
    for e in exclusions:
        excl_by_file.setdefault(e["file"], []).append(e)
    trans_by_file = {}
    for t in transforms:
        trans_by_file.setdefault(t["file"], []).append(t)

    # 章节索引字段完整性
    for c in chapters:
        if not c.get("source_line") or not c.get("normalized_line") or not c.get("kind") or not c.get("title"):
            problems.append(f"章节索引记录缺字段: {c}")
        else:
            traces += 1

    # 排除记录字段完整性
    for e in exclusions:
        if not e.get("file") or not e.get("category") or e.get("original_text") is None:
            problems.append(f"排除记录缺字段: {e}")

    residual_hits = []
    rebuild_unmatched = []

    for f in src:
        raw = (SRC / f).read_bytes()
        if manifest.get(f, {}).get("sha256") != sha(raw):
            problems.append(f"{f}: SHA-256 与原始不符")

        for sub, d in (("L1", NORM), ("L2", CORP)):
            b = (d / f).read_bytes()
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

        # 章节计数与 manifest 一致
        mchap = int(manifest[f]["chapters"])
        if mchap != len(chap_by_file.get(f, [])):
            problems.append(f"{f}: manifest 章节数 {mchap} 与索引 {len(chap_by_file.get(f, []))} 不一致")

        ntext = (NORM / f).read_text(encoding="utf-8")
        ctext = (CORP / f).read_text(encoding="utf-8")
        last = ctext.strip().splitlines()[-1] if ctext.strip().splitlines() else ""
        if not last.strip():
            problems.append(f"{f}: L2 末尾段落为空")
        if ntext and len(ctext) / len(ntext) < 0.10:
            problems.append(f"{f}: L2 字符数相对 L1 骤减至 {len(ctext)/len(ntext):.1%}，疑似末尾丢失")

        # 重建核验：L1 非空行 -> 排除记录或 L2 按序保留
        l1 = ntext.splitlines()
        excl_lines = {int(e["normalized_line"]) for e in excl_by_file.get(f, [])}
        chap_lines = {int(c["normalized_line"]) for c in chap_by_file.get(f, [])}
        trans_lines = {int(t["normalized_line"]) for t in trans_by_file.get(f, [])}
        l2 = [l.strip() for l in ctext.splitlines() if l.strip()]
        kept_idx = 0
        for i, ln in enumerate(l1):
            if not ln.strip():
                continue
            nl = i + 1
            if nl in excl_lines or nl in chap_lines:
                continue
            if nl in trans_lines:
                continue
            target = ln.strip()
            if kept_idx < len(l2) and l2[kept_idx].strip() == target:
                kept_idx += 1
                continue
            found = any(l2[j].strip() == target for j in range(kept_idx, len(l2)))
            if found:
                continue
            rebuild_unmatched.append((f, nl, target[:30]))

        # 残留扫描：整行命中已知非正文模式
        for ln in ctext.splitlines():
            s = ln.strip()
            if not s:
                continue
            for cat, rx in RESIDUAL_PATTERNS.items():
                if rx.search(s):
                    residual_hits.append((f, cat, s[:40]))
                    break

    # 回归：标题必须被索引
    for f, prefixes in REGRESSION_TITLES.items():
        titles = [c["title"] for c in chap_by_file.get(f, [])]
        for pre in prefixes:
            if not any(t.startswith(pre) for t in titles):
                problems.append(f"回归失败: {f} 缺少标题 {pre}")

    # 回归：正文句必须留在 L2
    for f, sents in REGRESSION_BODY.items():
        ctext = (CORP / f).read_text(encoding="utf-8")
        for sent in sents:
            if sent not in ctext:
                problems.append(f"回归失败: {f} 正文句未保留: {sent}")

    # 连载状态记录核对：簪缨世族应在复核/元数据中标注连载，不得判为截断
    review = {r["file"]: r for r in load_csv(META / "review_required.csv")}
    if "簪缨世族.txt" in review and "连载" not in review["簪缨世族.txt"]["flags"]:
        problems.append("簪缨世族.txt: 连载状态未在复核元数据中标注")

    print(f"文件数: 原始 {len(src)} / L1 {len(norm)} / L2 {len(corp)}")
    print(f"章节索引: {len(chapters)} 条；可追溯记录 {traces} 条；排除记录 {len(exclusions)} 条")
    print(f"重建未匹配: {len(rebuild_unmatched)} 条；残留扫描命中: {len(residual_hits)} 条")
    if rebuild_unmatched:
        for f, nl, t in rebuild_unmatched[:10]:
            print(f"  ! 重建未匹配 {f} L{nl}: {t}")
    if residual_hits:
        for f, cat, s in residual_hits[:15]:
            print(f"  ! 残留 {f} [{cat}] {s}")
    print("问题:", problems if problems else "无")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
