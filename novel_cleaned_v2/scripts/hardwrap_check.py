# -*- coding: utf-8 -*-
"""硬换行检测：识别一句话被强行拆行的模式，统计并抽样，本阶段不合并。"""
import os, re, csv, json

OUT = r"C:\Users\SoSer\Desktop\novel\novel_cleaned"
NORM = os.path.join(OUT, "normalized")
META = os.path.join(OUT, "metadata")

# 句读结尾（正常段落应在此结束）
END_PUNCT = "。！？…」』”）)！？"
RE_CHAP = re.compile(r"第\s*[0-9０-９一二三四五六七八九十百千零两〇]+\s*[章回节卷部篇集]")
RE_SEP = re.compile(r"^[\s※*#=\-—·•◇◆■□~～_]{3,}$")
RE_DONATE = re.compile(r"扔了一个|投掷时间")

def ends_abruptly(s):
    s = s.rstrip()
    if not s:
        return False
    return s[-1] not in END_PUNCT

def starts_dialogue(s):
    return bool(re.match(r"^[“\"「『]", s))

def is_meta_line(s):
    """仅识别真正的版式/元数据行；不再把 2–5 字短行一律当元数据。
    短行分三类保留上下文供复核：短标题 / 正文短句 / 孤立标点。"""
    if RE_CHAP.match(s) or RE_SEP.match(s) or RE_DONATE.search(s) \
       or s in ("楔子", "引子", "尾声"):
        return True
    # 纯标点孤行
    if re.fullmatch(r"[。！？…，、」』”）.．]+", s):
        return True
    return False


def classify_short(s):
    """对短行做细分标注，避免把正文短句误判为标题。"""
    if not s:
        return "blank"
    if re.fullmatch(r"[。！？…，、」』”）.．]+", s):
        return "orphan_punct"
    if len(s) <= 5 and not re.search(r"[。！？，、…」』）]", s):
        return "short_title_candidate"  # 可能是单元名/短标题，也可能是正文短句，需看上下文
    return "body_short"


def main():
    rows = []
    for f in sorted(os.listdir(NORM)):
        if not f.endswith(".txt"):
            continue
        lines = open(os.path.join(NORM, f), encoding="utf-8").read().splitlines()
        abrupt_pairs = []
        short_lines = 0
        short_cls = {"short_title_candidate": 0, "body_short": 0, "orphan_punct": 0}
        avg_len = []
        orphan_punct = 0  # 句末标点被拆到独立一行
        for i in range(len(lines) - 1):
            cur, nxt = lines[i].strip(), lines[i + 1].strip()
            if not cur or not nxt:
                continue
            avg_len.append(len(cur))
            if len(cur) <= 12:
                short_lines += 1
                short_cls[classify_short(cur)] = short_cls.get(classify_short(cur), 0) + 1
            # 孤行句读：下一行仅由标点构成
            if re.fullmatch(r"[。！？…，、」』”）.．]+", nxt):
                orphan_punct += 1
            # 疑似硬换行：跳过标题/分隔/打赏等元数据行；当前行非句读结尾、下一行非对话起手
            if is_meta_line(cur) or is_meta_line(nxt):
                continue
            if ends_abruptly(cur) and not starts_dialogue(nxt) \
               and len(cur) <= 40 and len(nxt) <= 40:
                abrupt_pairs.append((i + 1, cur[:30], nxt[:30]))
        mean_len = round(sum(avg_len) / len(avg_len), 1) if avg_len else 0
        rows.append({
            "file": f, "total_lines": len(lines),
            "avg_paragraph_len": mean_len,
            "short_lines(<=12字)": short_lines,
            "short_title_candidate": short_cls["short_title_candidate"],
            "body_short": short_cls["body_short"],
            "orphan_punct_lines": orphan_punct,
            "suspected_hard_wrap_pairs": len(abrupt_pairs),
            "samples": json.dumps(abrupt_pairs[:8], ensure_ascii=False),
            "note": "疑似硬换行/句读孤行，本阶段不自动合并；短标题候选需结合上下文人工确认",
        })

    with open(os.path.join(META, "hardwrap_report.csv"), "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=["file", "total_lines", "avg_paragraph_len",
                                           "short_lines(<=12字)", "short_title_candidate",
                                           "body_short", "orphan_punct_lines",
                                           "suspected_hard_wrap_pairs", "samples", "note"])
        w.writeheader()
        for r in rows:
            w.writerow(r)

    print("硬换行检测完成：")
    for r in rows:
        flag = "⚠" if r["suspected_hard_wrap_pairs"] > 20 or r["orphan_punct_lines"] > 10 else " "
        print(f"  {flag} {r['file']:<28} 行均长={r['avg_paragraph_len']:<6} 短行={r['short_lines(<=12字)']:<5} "
              f"孤标点={r['orphan_punct_lines']:<4} 疑似硬换行={r['suspected_hard_wrap_pairs']}")

if __name__ == "__main__":
    main()
