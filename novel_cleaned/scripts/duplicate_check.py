# -*- coding: utf-8 -*-
"""重复检测：章标题重复、章内正文相似度、文件间重复段落。只报告，不删除。"""
import os, re, csv, json, hashlib, difflib
from collections import defaultdict

OUT = r"C:\Users\SoSer\Desktop\novel\novel_cleaned"
CORP = os.path.join(OUT, "corpus")
META = os.path.join(OUT, "metadata")

CN = r"[0-9０-９一二三四五六七八九十百千零两〇]+"
RE_CHAP_NUM = re.compile(r"第\s*" + CN + r"\s*[章回节卷部篇集]")

def norm_paragraph(s):
    return re.sub(r"\s+", "", s)

RE_SYMBOL_ONLY = re.compile(r"^[\s·•・．.\-—_~～※*#=◇◆■□…·・・/\\|]+$")

def content_paragraph(s):
    """剔除纯符号/装饰填充段，返回规范化正文；无实质内容返回 None。"""
    n = norm_paragraph(s)
    if len(n) < 20:
        return None
    if RE_SYMBOL_ONLY.match(n):
        return None
    # 中文字符占比过低视为非正文
    cjk = len(re.findall(r"[一-鿿]", n))
    if cjk / len(n) < 0.5:
        return None
    return n

def split_chapters(lines):
    """按章节标题切分，返回 [(title, [paras])]。"""
    chapters, cur_title, cur = [], None, []
    for ln in lines:
        s = ln.strip()
        if RE_CHAP_NUM.match(s) or re.match(r"^[☆★]\s*\S", s) or \
           re.match(r"^【\s*卷", s) or s in ("楔子", "引子", "尾声"):
            if cur:
                chapters.append((cur_title, cur))
            cur_title, cur = s, []
        else:
            if s:
                cur.append(s)
    if cur:
        chapters.append((cur_title, cur))
    return chapters

def main():
    files = sorted(f for f in os.listdir(CORP) if f.endswith(".txt"))
    texts, paras_by_file = {}, {}
    for f in files:
        lines = open(os.path.join(CORP, f), encoding="utf-8").read().splitlines()
        texts[f] = lines
        paras_by_file[f] = [content_paragraph(l) for l in lines]
        paras_by_file[f] = [p for p in paras_by_file[f] if p]

    rows = []

    # 1) 文件内：标题重复 + 章节正文高相似
    for f in files:
        chapters = split_chapters(texts[f])
        titles = [t for t, _ in chapters if t]
        dup_titles = [t for t in set(titles) if titles.count(t) > 1]
        # 章节正文相似度（两两，限章数避免 O(n²) 爆炸）
        bodies = []
        for t, ps in chapters:
            bodies.append((t, norm_paragraph("".join(ps))))
        similar = []
        for i in range(len(bodies)):
            for j in range(i + 1, len(bodies)):
                t1, b1 = bodies[i]; t2, b2 = bodies[j]
                if not b1 or not b2:
                    continue
                # 短文本直接比，长文本取前缀/哈希粗筛
                if len(b1) > 300: b1c = b1[:300]
                else: b1c = b1
                if len(b2) > 300: b2c = b2[:300]
                else: b2c = b2
                ratio = difflib.SequenceMatcher(None, b1c, b2c).ratio()
                if ratio >= 0.85:
                    similar.append((t1, t2, round(ratio, 3)))
        if dup_titles or similar:
            rows.append({"file": f, "type": "intra_file",
                         "dup_titles": " | ".join(dup_titles),
                         "similar_chapters": json.dumps(similar[:10], ensure_ascii=False),
                         "note": "文件内重复标题或高相似章节，仅报告未删除"})

    # 2) 文件间：重复段落（规范化后哈希，>=20字）
    para_map = defaultdict(list)
    for f, paras in paras_by_file.items():
        for p in paras:
            h = hashlib.md5(p.encode()).hexdigest()
            para_map[h].append((f, p[:40]))
    cross = defaultdict(list)
    for h, lst in para_map.items():
        fset = {x[0] for x in lst}
        if len(fset) > 1:
            for f, snip in lst:
                cross[f].append(snip)
    for f, snips in cross.items():
        rows.append({"file": f, "type": "cross_file",
                     "dup_titles": "", "similar_chapters": "",
                     "note": f"与其他文件存在 {len(snips)} 个重复段落(>=20字)，样例: " +
                             " / ".join(dict.fromkeys(snips[:3]))})

    with open(os.path.join(META, "duplicate_report.csv"), "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=["file", "type", "dup_titles", "similar_chapters", "note"])
        w.writeheader()
        for r in rows:
            w.writerow(r)

    print(f"重复报告条目: {len(rows)}")
    for r in rows:
        print(f"  {r['file']:<28} {r['type']:<12} {r['note'][:60]}")

if __name__ == "__main__":
    main()
