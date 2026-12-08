# -*- coding: utf-8 -*-
"""
古言小说语料第一阶段清洗流水线
- L1 normalized/：正确解码 + 低风险格式规范化 + 繁→简（人工覆盖任务文档禁转条款）
- L2 corpus/  ：剔除确认的非正文与独立章节标题，保留注释类作者话
- metadata/   ：manifest / chapter_index / cleaning_report / duplicate_report / review_required
原始 novel/ 不做任何修改。
"""
import os, re, json, hashlib, csv, unicodedata
from opencc import OpenCC

SRC = r"C:\Users\SoSer\Desktop\novel"
OUT = os.path.join(SRC, "novel_cleaned")
NORM = os.path.join(OUT, "normalized")
CORP = os.path.join(OUT, "corpus")
META = os.path.join(OUT, "metadata")

cc = OpenCC("t2s")

# ---------- 编码识别 ----------
def decode_raw(raw: bytes):
    """返回 (text, enc, note)。优先无替换符解码；全部失败则 gb18030 replace 并列复核。"""
    attempts = []
    for enc in ["utf-8-sig", "utf-8", "gb18030", "big5"]:
        try:
            t = raw.decode(enc)
            repl = t.count("\ufffd")
            attempts.append((enc, repl))
            if repl == 0:
                return t, enc, "clean"
        except UnicodeDecodeError as e:
            attempts.append((enc, f"fail:{e}"))
    t = raw.decode("gb18030", errors="replace")
    return t, "gb18030(replace)", " | ".join(f"{a}:{b}" for a, b in attempts)

# ---------- 字符统计 ----------
ZW_MAP = {"\u200b":"ZWSP","\u200c":"ZWNJ","\u200d":"ZWJ","\u200e":"LRM","\u200f":"RLM",
          "\ufeff":"BOM/ZWNBSP","\u202a":"LRE","\u202b":"RLE","\u202c":"PDF",
          "\u202d":"LRO","\u202e":"RLO","\u2060":"WJ","\u2061":"FA","\u2062":"IT",
          "\u2063":"IS","\u2064":"PS"}
DIR_CTRL = set("\u202a\u202b\u202c\u202d\u202e\u200e\u200f")

def char_profile(text):
    zw, priv, ctrl, repl, dirc = {}, 0, 0, text.count("\ufffd"), 0
    for ch in text:
        o = ord(ch)
        if ch in ZW_MAP:
            zw[ZW_MAP[ch]] = zw.get(ZW_MAP[ch], 0) + 1
        elif 0xE000 <= o <= 0xF8FF:
            priv += 1
        elif o in DIR_CTRL:
            dirc += 1
        elif o < 32 and ch not in ("\n", "\r", "\t"):
            ctrl += 1
    return zw, priv, ctrl, repl, dirc

# ---------- L1 规范化 ----------
def l1_normalize(text: str):
    """返回 (lines_norm, stats)。不合并段落、不改写句子、不统一标点。"""
    # 行级拆分（保留边界）
    raw_lines = text.splitlines()
    out_lines = []
    removed_zw = 0
    removed_ctrl = 0  # 全篇累计（方案二.4：修复原先循环内覆盖只留末行的问题）
    for ln in raw_lines:
        # 清行尾空白（含全角空格）
        ln = ln.rstrip(" \t\u3000")
        # 清行首排版缩进（全角/半角/制表）
        ln = ln.lstrip(" \t\u3000")
        # 零宽与方向控制符：统计并清除明确无意义者
        new = []
        for ch in ln:
            if ch in ZW_MAP and ch != "\ufeff":
                removed_zw += 1
                continue
            # 明确无意义的误入控制符：退格 0x08、组分隔 0x1D 等；私用区/方向符保留待复核
            if ord(ch) in (0x08, 0x1D, 0x1E, 0x1F, 0x7F):
                removed_ctrl += 1
                continue
            new.append(ch)
        ln = "".join(new)
        out_lines.append(ln)
    # 压缩连续空行为一个空行
    compressed = []
    prev_blank = False
    for ln in out_lines:
        blank = ln.strip() == ""
        if blank and prev_blank:
            continue
        compressed.append(ln)
        prev_blank = blank
    # 去掉首尾空行
    while compressed and compressed[0].strip() == "":
        compressed.pop(0)
    while compressed and compressed[-1].strip() == "":
        compressed.pop()
    stats = {
        "removed_zw": removed_zw,
        "removed_ctrl": removed_ctrl,
        "raw_lines": len(raw_lines),
        "norm_lines": len(compressed),
        "raw_chars": len(text),
    }
    return compressed, stats

# ---------- 章节标题识别 ----------
CN = r"[0-9０-９一二三四五六七八九十百千零两〇]+"
RE_CHAP_NUM = re.compile(r"第\s*" + CN + r"\s*[章回节卷部篇集]")
# 纯中文数字/阿拉伯数字 + 空白 + 篇名（如“一 吉祥纹莲花楼”“二   第二张纸”）
RE_CNUM_TITLE = re.compile(r"^" + CN + r"[\s　]+[^\s].{0,18}$")
RE_JUAN = re.compile(r"^\s*【\s*卷\s*" + CN + r"[^】]*】\s*$")
# 纯标题（无编号）：楔子/引子/序章/尾声/番外 等独立短行
RE_PURE_TITLE = re.compile(
    r"^\s*(?:楔\s*子|引\s*子|序\s*章|序\s*篇|尾\s*声|"
    r"番\s*外(?:[\s　:：·•．.\-][^\s]{0,16})?|"
    r"终\s*章|结\s*语|结\s*局|序)\s*$")

def _title_kind(s):
    if re.search(r"楔子|引子|序章", s): return "序章/楔子"
    if re.search(r"番外", s): return "番外"
    if re.search(r"尾声|终章|结语|结局", s): return "尾声/终章"
    return "章节标题"

def is_chapter_title(line: str, prev_blank: bool = False, next_blank: bool = False):
    """章节标题判定。编号格式只是必要条件，不是充分条件。
    返回 (is_title, kind)。对不能确定的行不判为标题（保留正文），交由复核清单。"""
    s = line.strip()
    if not s:
        return False, ""
    if RE_JUAN.match(s):
        return True, "卷标题"

    # —— 含编号的章节标题：第N章/回/节/卷/部/篇/集 ——
    m = RE_CHAP_NUM.match(s)
    if m:
        rest = s[m.end():].strip()
        # 强反证：对话引语起手；整行过长；或为多句叙述（句号/省略号≥2）
        starts_dialogue = bool(re.match(r"^[“\"「『]", s))
        full_stop = len(re.findall(r"[。…]", s))
        body_like = starts_dialogue or len(s) > 40 or full_stop >= 2
        # 标题模式 A：仅编号（如“第36章”）
        if rest == "":
            return True, _title_kind(s)
        # 标题模式 B：编号 + 章名；以“第N章”开头是强标题信号，
        # 章名可带感叹号/单句问号（如“第2章 花猫！”），但出现分句逗号或多句即正文。
        if not body_like:
            return True, _title_kind(s)
        return False, ""

    # —— 纯无编号标题：楔子/引子/序章/尾声/番外/终章/结语/结局 ——
    if RE_PURE_TITLE.match(s):
        return True, _title_kind(s)

    # —— ☆/★ 等装饰符开头的短标题（有匪、簪缨世族） ——
    if re.match(r"^[☆★◇◆■□·•]\s*\S", s) and len(s) <= 30 \
       and not re.search(r"[。！？…」』”]$", s) and "，" not in s:
        return True, "章节标题"

    # —— 中文/阿拉伯数字 + 篇名（吉祥纹莲花楼：“一 吉祥纹莲花楼”） ——
    if RE_CNUM_TITLE.match(s) and not re.search(r"[。！？，、…」』”]$", s) \
       and not re.match(r"^[“\"「『]", s) and len(s) <= 22:
        return True, "章节标题"

    return False, ""

# ---------- 非正文识别 ----------
# 站点/下载站水印、整理声明、版权、图源
RE_SITE = re.compile(
    r"(书香中文网|奇书网|QiShu66|qishu66|Q i S h u|ixdzs|爱下电子书|更多电子书|"
    r"TXT电子书|电子书免费|免费分享平台|下载地址|网盘|百度云|百度图片|图片库|图源|"
    r"公众号|微信公众号|"
    r"本书由.{0,20}(整理|制作)|为您整理制作|整理制作|请记住本站|收藏本站|"
    r"仅供试阅|24小时内删除|购买实体书|扫码关注|网址[:：]|www\.|https?://|"
    r"用户自网络收集整理|版权归原作者|声明[:：])"
)
# 作者感言/求票求收藏/自荐新书/打赏条目（promo 仅在作者话块内生效，避免正文语境误命中）
RE_DONATE = re.compile(r"扔了一个(地雷|火箭炮|火箭|礼物|营养液|砖头|手榴弹)|投掷时间[:：]")
# 作者话块起始：明确的作者口吻标记；“后记”需与篇/章标题共现，避免正文台词误触发
RE_AUTHOR_TALK = re.compile(r"作者有话要说|【作者有话要说】|作者的话|创作谈|感言")
RE_AFTERWORD = re.compile(r"后记[&＆和]?.*(番外|起居|篇)|(番外|起居).*后记|^后记\s*$")
RE_PROMO = re.compile(
    r"(求收藏|求订阅|求票|月票|推荐票|砸票|营养液|专栏|入V|请假|存稿|"
    r"拜年|红包|留言吧|谢谢诸位|么么哒|鞠躬感谢|不定时更新|连载中|"
    r"下一本|下本|新开的文|准备写的古言|新书推荐|推荐新书|自荐新书|推荐下本|"
    r"正文到此结束|正文完|全文完|完本感言|完结感言|^正文$)")
# 纯装饰分隔行：※※※、----、####、==== 等
RE_SEPARATOR = re.compile(r"^[\s※*#=\-—·•◇◆■□~～_]{3,}$")
# 字词注释：①②③ 开头 或 “词：释义”
RE_NOTE = re.compile(r"^\s*[①②③④⑤⑥⑦⑧⑨⑩]|^\s*[^\s：:]{1,8}[:：][^：:]{4,}")
# 防盗章 / 替换通知 / 占位文本 / 明确非正文更新提示
RE_ANTI = re.compile(
    r"(防盗章|替换章|明天中午\d|中午\d+点替换|已经替换|下面我发一个|"
    r"^第?[三四五六七八九十]?更[.。]?$|^占位|^本章为占位|贴防盗章)")
# 前置内容：书名/作者/简介/文案/网站版权（首章之前）
RE_FRONTMATTER = re.compile(
    r"^(?:《?[^\s》]{1,20}》?)\s*[/／]\s*作者[:：]|"
    r"^作者[:：]|^文案[:：]|^作品简介|^简介[:：]|^内容简介|^出版说明|^序言[:：]?")
# 首章之前的作者/作品自我介绍（无冒号标记，如“作者也就是…叶萍萍”“这部作品是…”）
RE_INTRO = re.compile(
    r"^作者(?:也就是|的|简介|有话)|这部作品是|本书(?:简介|内容)|"
    r"^《?[^\s》]{2,20}》?之[^\s]{1,10}$")

def classify_nonbody(line: str):
    """返回 (category, reason)；非正文 category∈{site,donate}，否则 None。promo 由作者话块逻辑判定。"""
    s = line.strip()
    if not s:
        return None, ""
    if RE_SITE.search(s):
        return "site_watermark", "站点水印/版权/整理声明"
    if RE_DONATE.search(s):
        return "donate", "读者打赏/投雷记录"
    return None, ""

# 纯页码/章节短数字（如“92”“123”），属版式残留，不作为正文复位信号
RE_PAGE_NUM = re.compile(r"^\d{1,4}$")

def looks_like_body(s: str) -> bool:
    """判断一行是否为典型叙事正文（用于作者话块内复位，避免吞掉后续正文）。
    命中对话引语，或为长度充足、含句读/叙述动词的长句，即视为正文。"""
    if not s or RE_PAGE_NUM.match(s):
        return False
    # 对话起手：引号内有人物台词
    if re.match(r"^[“\"「『]", s) and len(s) >= 10:
        return True
    # 长叙述句：>=20 字且含句读句号/问号/感叹号，或含常见叙述动词
    if len(s) >= 20 and re.search(r"[。！？…]", s):
        return True
    if len(s) >= 30 and any(v in s for v in ("说道", "笑道", "问道", "答道", "心想", "只见", "但听")):
        return True
    return False

# ---------- 主流程 ----------
def main():
    os.makedirs(NORM, exist_ok=True)
    os.makedirs(CORP, exist_ok=True)
    os.makedirs(META, exist_ok=True)

    manifest, cleaning, chapters, duplicates, review = [], [], [], [], []
    corpus_texts = {}

    names = sorted(n for n in os.listdir(SRC) if os.path.isfile(os.path.join(SRC, n)) and n.lower().endswith(".txt"))

    for name in names:
        path = os.path.join(SRC, name)
        raw = open(path, "rb").read()
        sha = hashlib.sha256(raw).hexdigest()
        text, enc, note = decode_raw(raw)
        zw, priv, ctrl, repl, dirc = char_profile(text)

        lines_norm, l1stats = l1_normalize(text)
        # 繁→简（L1 与 corpus 同口径；人工覆盖禁转条款）
        lines_s2 = [cc.convert(ln) for ln in lines_norm]

        # 写 L1
        norm_text = "\n".join(lines_s2) + "\n"
        with open(os.path.join(NORM, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(norm_text)

        # ---- L2 切分 ----
        corpus_lines = []
        excluded = []          # (line_no, category, reason, text)
        in_talk_block = False  # 作者话块
        chap_count = 0
        review_flags = []
        first_title_seen = False  # 是否已经进入首个章节标题
        n = len(lines_s2)

        for i, ln in enumerate(lines_s2):
            s = ln.strip()
            prev_blank = i > 0 and lines_s2[i - 1].strip() == ""
            next_blank = i < n - 1 and lines_s2[i + 1].strip() == ""

            is_title, kind = is_chapter_title(ln, prev_blank, next_blank)
            if is_title:
                chap_count += 1
                first_title_seen = True
                chapters.append({"file": name, "line": i + 1, "kind": kind, "title": s})
                excluded.append((i + 1, "chapter_title", kind, s[:60]))
                in_talk_block = False
                continue

            cat, reason = classify_nonbody(ln)

            # 纯装饰分隔行：不进 corpus，记录为版式元素
            if RE_SEPARATOR.match(s):
                excluded.append((i + 1, "separator", "装饰分隔行", s[:40]))
                continue

            # 防盗章 / 替换通知 / 占位文本（与位置无关的明确非正文行）
            if RE_ANTI.search(s):
                excluded.append((i + 1, "anti_piracy", "防盗章/替换通知/占位", s[:60]))
                continue

            # 作者话块起始（可能与感言/打赏/注释合并在同一行）
            talk_start = RE_AUTHOR_TALK.search(s) or RE_AFTERWORD.search(s)
            if talk_start:
                in_talk_block = True
                # 取冒号后的正文内容做分类
                after = re.split(r"[:：]", s, maxsplit=1)[-1].strip()
                if RE_DONATE.search(s):
                    excluded.append((i + 1, "donate", "作者话行内打赏记录", s[:60]))
                elif RE_NOTE.match(after) and not RE_PROMO.search(after):
                    # 字词注释保留（去掉“作者有话要说：”前缀后写入）
                    corpus_lines.append(after if after else ln)
                else:
                    # 感言/自评/更新说明/自荐等，无论长短一律排除
                    excluded.append((i + 1, "author_talk", "作者有话要说/感言块起始", s[:60]))
                continue

            if in_talk_block:
                # 块内：先判断是否已回到叙事正文；若是则退出作者话块并保留该行（避免正文连坐误删）
                if looks_like_body(s):
                    in_talk_block = False
                    corpus_lines.append(ln); continue
                # 页码短数字：排除为版式残留，不复位
                if RE_PAGE_NUM.match(s):
                    excluded.append((i + 1, "page_num", "页码/章节数字残留", s[:40])); continue
                if RE_DONATE.search(s):
                    excluded.append((i + 1, "donate", "读者打赏记录", s[:60])); continue
                if RE_NOTE.match(s) and not RE_PROMO.search(s):
                    corpus_lines.append(ln); continue
                if cat == "site_watermark":
                    excluded.append((i + 1, cat, reason, s[:60])); continue
                excluded.append((i + 1, "author_talk", "作者话块内感言/说明行", s[:60])); continue

            if cat == "site_watermark":
                excluded.append((i + 1, cat, reason, s[:60])); continue
            if cat == "donate":
                excluded.append((i + 1, cat, reason, s[:60])); continue

            # 块外：仅明确的完结/正文标记短行排除；自荐/专栏/求收藏等搭配词只在作者话块内判定，
            # 避免“下本(一步)、自荐(枕席)”等正文子串误判。
            if RE_PROMO.match(s) and len(s) <= 20:
                excluded.append((i + 1, "promo", "完结/正文标记行", s[:60])); continue

            # 首章之前的书名/作者/简介/版权行：识别为前置内容并排除；
            # 不能确定的前置行保留进 corpus 并标复核，不一刀切删除。
            if not first_title_seen and (RE_FRONTMATTER.search(s) or RE_INTRO.search(s)):
                excluded.append((i + 1, "frontmatter", "开头书名/作者/简介/版权", s[:60]))
                continue

            # 其余视为正文
            corpus_lines.append(ln)

        # 写 corpus
        corpus_text = "\n".join(corpus_lines).strip("\n") + "\n"
        with open(os.path.join(CORP, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(corpus_text)

        # 统计
        raw_chars = l1stats["raw_chars"]
        norm_chars = len(norm_text)
        corp_chars = len(corpus_text)
        raw_para = sum(1 for ln in text.splitlines() if ln.strip())
        corp_para = sum(1 for ln in corpus_lines if ln.strip())
        clean_ratio = round((1 - corp_chars / norm_chars), 4) if norm_chars else 0

        manifest.append({
            "file": name, "size_bytes": len(raw), "sha256": sha, "detected_encoding": enc,
            "encoding_note": note, "raw_chars": raw_chars, "raw_paragraphs": raw_para,
            "norm_chars": norm_chars, "norm_paragraphs": l1stats["norm_lines"],
            "corpus_chars": corp_chars, "corpus_paragraphs": corp_para,
            "chapters": chap_count, "excluded_lines": len(excluded),
            "clean_ratio": clean_ratio,
        })
        cleaning.append({
            "file": name, "zero_width_removed": l1stats["removed_zw"],
            "replacement_char_fffd": repl, "private_use_chars": priv,
            "control_chars": ctrl, "direction_ctrl": dirc, "zw_detail": json.dumps(zw, ensure_ascii=False),
            "excluded_count": len(excluded),
            "excluded_breakdown": json.dumps(
                {k: sum(1 for e in excluded if e[1] == k) for k in
                 {e[1] for e in excluded}}, ensure_ascii=False),
            "clean_ratio": clean_ratio,
        })
        # 复核清单（控制字符已在 L1 清除明确无意义者；仅残留私用区/方向符才标记）
        flags = []
        if enc.endswith("(replace)") or repl > 0:
            flags.append("编码不确定/存在替换符")
        if priv > 0: flags.append("含私用区字符")
        if dirc > 0: flags.append("含方向控制符")
        if clean_ratio > 0.25: flags.append("清洗比例偏高，需核对误删")
        if chap_count <= 2: flags.append("章节标题识别数异常偏少")
        # 章节编号连续性复核：提取编号，检查重复
        chap_nums = []
        for c in chapters:
            if c["file"] != name: continue
            mm = re.search(r"第\s*" + CN + r"\s*[章回节卷部篇集]", c["title"])
            if mm:
                chap_nums.append(mm.group(0))
        if len(chap_nums) >= 3:
            from collections import Counter
            dup = [t for t, cnt in Counter(chap_nums).items() if cnt > 1]
            if dup:
                flags.append(f"章节编号重复:{','.join(dup[:3])}")
        for ln_no, msg, txt in review_flags:
            flags.append(f"L{ln_no}:{msg}")
        if flags:
            review.append({"file": name, "flags": " | ".join(flags),
                            "samples": json.dumps(review_flags[:5], ensure_ascii=False)})

        # 重复章节：文件内标题/正文相似度占位（稍后在 duplicate 步骤细化）
        corpus_texts[name] = corpus_text

    # ---- 写 CSV ----
    def write_csv(path, rows, fields):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            for r in rows:
                w.writerow(r)

    write_csv(os.path.join(META, "file_manifest.csv"), manifest,
              ["file","size_bytes","sha256","detected_encoding","encoding_note","raw_chars",
               "raw_paragraphs","norm_chars","norm_paragraphs","corpus_chars","corpus_paragraphs",
               "chapters","excluded_lines","clean_ratio"])
    write_csv(os.path.join(META, "chapter_index.csv"), chapters, ["file","line","kind","title"])
    write_csv(os.path.join(META, "cleaning_report.csv"), cleaning,
              ["file","zero_width_removed","replacement_char_fffd","private_use_chars",
               "control_chars","direction_ctrl","zw_detail","excluded_count","excluded_breakdown","clean_ratio"])
    write_csv(os.path.join(META, "review_required.csv"), review, ["file","flags","samples"])

    # 暂存 corpus 供重复检测
    with open(os.path.join(META, "_corpus_texts.json"), "w", encoding="utf-8") as f:
        json.dump(corpus_texts, f, ensure_ascii=False)

    print(f"处理 {len(names)} 本；L1/L2 已生成；复核 {len(review)} 本。")
    for m in manifest:
        print(f"  {m['file']:<28} enc={m['detected_encoding']:<14} 章={m['chapters']:<3} "
              f"排除={m['excluded_lines']:<4} 清洗率={m['clean_ratio']:.2%}")

if __name__ == "__main__":
    main()
