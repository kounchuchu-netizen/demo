# -*- coding: utf-8 -*-
"""误删抽检：原始正文段落（去标题/广告/作者话后）在 L2 中的保留率抽样核对。"""
import os, re, sys, csv
sys.path.insert(0, os.path.dirname(__file__))
import clean_pipeline as cp

SRC = r"C:\Users\SoSer\Desktop\novel"
CORP = os.path.join(SRC, "novel_cleaned", "corpus")

def load_raw(name):
    raw = open(os.path.join(SRC, name), "rb").read()
    t, enc, _ = cp.decode_raw(raw)
    return [l.strip() for l in t.splitlines() if l.strip()]

def main():
    report = []
    for f in sorted(os.listdir(SRC)):
        if not f.endswith(".txt"): continue
        raw_paras = load_raw(f)
        corp = open(os.path.join(CORP, f), encoding="utf-8").read()
        corp_norm = re.sub(r"\s+", "", corp)
        # 取原始中长度>=25的实质段落，检查其规范化前 20 字是否出现在 L2
        checked, kept = 0, 0
        missing = []
        for p in raw_paras:
            p = cp.cc.convert(p)  # 原始段落统一转简后再与 L2 比对
            pn = re.sub(r"\s+", "", p)
            if len(pn) < 25: continue
            # 跳过明显非正文
            if cp.RE_SITE.search(p) or cp.RE_DONATE.search(p) or cp.RE_AUTHOR_TALK.search(p): continue
            if cp.is_chapter_title(p)[0]: continue
            checked += 1
            probe = pn[:20]
            if probe in corp_norm:
                kept += 1
            else:
                if len(missing) < 3: missing.append(p[:40])
        rate = round(kept / checked, 4) if checked else 1.0
        report.append((f, checked, kept, rate, missing))

    print(f"{'文件':<26} {'抽检段':<6} {'保留':<6} 保留率")
    for f, c, k, r, m in report:
        flag = "⚠" if r < 0.95 else " "
        print(f"{flag} {f:<24} {c:<6} {k:<6} {r:.1%}")
        for x in m: print("      缺:", x)

if __name__ == "__main__":
    main()
