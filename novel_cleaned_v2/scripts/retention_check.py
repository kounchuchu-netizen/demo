# -*- coding: utf-8 -*-
"""保留率 / 疑似误删抽检。
对原始实质段落与 L2 逐段比对，缺失段落分四类：
  expected  —— 预期删除（站点水印/打赏/作者话/广告/防盗章/前置/分隔）
  title     —— 章节标题（已被索引，不属于正文）
  normalized—— 仅字符规范化差异（零宽/空白/标点导致未直接命中）
  suspected —— 疑似误删：正文段落未进入 L2，需人工复核，给行号+完整原文+前后文。
输出疑似误删清单 CSV，并在终端汇总每本数量。
"""
import os, re, sys, csv
sys.path.insert(0, os.path.dirname(__file__))
import clean_pipeline as cp

SRC = r"C:\Users\SoSer\Desktop\novel"
OUT = os.path.join(SRC, "novel_cleaned")
CORP = os.path.join(OUT, "corpus")
META = os.path.join(OUT, "metadata")


def classify_missing(p):
    """返回缺失类别；无法归入前三类即 suspected。"""
    if cp.RE_SITE.search(p) or cp.RE_DONATE.search(p) or cp.RE_AUTHOR_TALK.search(p):
        return "expected"
    if cp.RE_PROMO.search(p) or cp.RE_ANTI.search(p) or cp.RE_FRONTMATTER.search(p) \
       or cp.RE_INTRO.search(p):
        return "expected"
    if cp.RE_SEPARATOR.match(p):
        return "expected"
    if cp.is_chapter_title(p)[0]:
        return "title"
    return "suspected"


def main():
    rows = []
    summary = []

    for f in sorted(os.listdir(SRC)):
        if not f.endswith(".txt"):
            continue
        raw = open(os.path.join(SRC, f), "rb").read()
        text, _, _ = cp.decode_raw(raw)
        raw_lines = [l.strip() for l in text.splitlines()]
        corp = open(os.path.join(CORP, f), encoding="utf-8").read()
        corp_norm = re.sub(r"\s+", "", cp.cc.convert(corp))

        checked = kept = 0
        missing_by_cls = {"expected": 0, "title": 0, "normalized": 0, "suspected": 0}
        suspected = []

        for idx, p in enumerate(raw_lines):
            if not p:
                continue
            p = cp.cc.convert(p)
            pn = re.sub(r"\s+", "", p)
            if len(pn) < 25:
                continue
            if cp.RE_SITE.search(p) or cp.RE_DONATE.search(p) or cp.RE_AUTHOR_TALK.search(p):
                missing_by_cls["expected"] += 1
                continue
            if cp.is_chapter_title(p)[0]:
                missing_by_cls["title"] += 1
                continue
            checked += 1
            probe = pn[:20]
            if probe in corp_norm:
                kept += 1
                continue
            # 未直接命中：判断是否仅规范化差异（去零宽/标点后再探）
            stripped = re.sub(r"[\s，。！？、；：“”‘’「」『』…—·,.!?;:()（）《》]", "", pn)
            if stripped[:16] in re.sub(r"[\s，。！？、；：“”‘’「」『』…—·,.!?;:()（）《》]", "", corp_norm):
                missing_by_cls["normalized"] += 1
                continue
            cls = classify_missing(p)
            missing_by_cls[cls] += 1
            if cls == "suspected" and len(suspected) < 10:
                prev = raw_lines[idx - 1] if idx > 0 else ""
                nxt = raw_lines[idx + 1] if idx < len(raw_lines) - 1 else ""
                suspected.append({
                    "file": f, "line": idx + 1,
                    "text": p, "prev": prev, "next": nxt,
                })

        rate = round(kept / checked, 4) if checked else 1.0
        summary.append((f, checked, kept, rate, missing_by_cls, len(suspected)))
        for s in suspected:
            rows.append(s)

    # 汇总表
    print(f"{'文件':<26} {'抽检':<5} {'保留':<5} 保留率  预期 标题 规范 疑似误删")
    for f, c, k, r, mb, nsu in summary:
        flag = "⚠" if r < 0.95 or nsu > 0 else " "
        print(f"{flag} {f:<24} {c:<5} {k:<5} {r:.1%}  {mb['expected']:<4} {mb['title']:<4} "
              f"{mb['normalized']:<4} {mb['suspected']:<4}")

    with open(os.path.join(META, "retention_missing.csv"), "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=["file", "line", "text", "prev", "next"])
        w.writeheader()
        w.writerows(rows)

    print(f"\n疑似误删明细已写 metadata/retention_missing.csv，共 {len(rows)} 条。")


if __name__ == "__main__":
    main()
