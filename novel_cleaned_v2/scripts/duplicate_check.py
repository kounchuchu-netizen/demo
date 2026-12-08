# -*- coding: utf-8 -*-
"""重复检测：章标题重复、章内正文相似度、文件间重复段落。只报告，不删除。"""
import os, re, csv, json, hashlib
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

def load_chapter_index():
    """直接读 chapter_index.csv（权威章节索引），不从已移除标题的 L2 重新识别。"""
    by_file = {}
    idx_path = os.path.join(META, "chapter_index.csv")
    if not os.path.exists(idx_path):
        return by_file
    for r in csv.DictReader(open(idx_path, encoding="utf-8-sig")):
        by_file.setdefault(r["file"], []).append(
            {"line": int(r["line"]), "kind": r["kind"], "title": r["title"]})
    return by_file


def split_chapters_by_index(lines, index):
    """返回 (titles 清单, 正文段落清单)。
    标题重复比对用索引；L2 标题已移除，不再从正文重新识别标题。"""
    titles = [c["title"] for c in sorted(index, key=lambda x: x["line"])] if index else []
    body = [l.strip() for l in lines if l.strip()]
    return titles, body

def main():
    files = sorted(f for f in os.listdir(CORP) if f.endswith(".txt"))
    texts, paras_by_file = {}, {}
    for f in files:
        lines = open(os.path.join(CORP, f), encoding="utf-8").read().splitlines()
        texts[f] = lines
        paras_by_file[f] = [content_paragraph(l) for l in lines]
        paras_by_file[f] = [p for p in paras_by_file[f] if p]

    rows = []
    index = load_chapter_index()

    # 1) 文件内：标题重复（依据权威索引）；章节正文高相似因 L2 已去标题，
    #    改为整本正文与跨文件段落哈希比对，避免从正文误识别标题。
    for f in files:
        titles, body = split_chapters_by_index(texts[f], index.get(f, []))
        dup_titles = [t for t in set(titles) if titles.count(t) > 1]
        # 章节正文相似度：按段落哈希粗筛重复段，不再两两整章 SequenceMatcher
        seen = {}
        similar = []
        for p in body:
            n = content_paragraph(p)
            if not n:
                continue
            h = hashlib.md5(n.encode()).hexdigest()
            if h in seen:
                similar.append((seen[h], n[:30]))
            else:
                seen[h] = n[:30]
        if dup_titles or similar:
            rows.append({"file": f, "type": "intra_file",
                         "dup_titles": " | ".join(dup_titles),
                         "similar_chapters": json.dumps(similar[:10], ensure_ascii=False),
                         "note": "文件内重复标题或重复段落，仅报告未删除"})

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
