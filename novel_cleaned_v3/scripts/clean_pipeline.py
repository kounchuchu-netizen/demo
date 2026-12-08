# -*- coding: utf-8 -*-
"""
古言小说语料第一阶段清洗流水线
- L1 normalized/：正确解码 + 低风险格式规范化 + 繁→简（人工覆盖任务文档禁转条款）
- L2 corpus/  ：剔除确认的非正文与独立章节标题，保留注释类作者话
- metadata/   ：manifest / chapter_index / cleaning_report / duplicate_report / review_required
原始 novel/ 不做任何修改。
"""
import os, re, json, hashlib, csv, unicodedata
from pathlib import Path
from opencc import OpenCC

# 相对路径：脚本位于 novel_cleaned_v3/scripts/，OUT 即当前 v3 根目录；
# SRC 为原始只读小说目录（不随产物目录移动，原始 novel/ 不得修改）。
OUT = Path(__file__).resolve().parents[1]
SRC = Path(r"C:\Users\SoSer\Desktop\novel")
NORM = OUT / "normalized"
CORP = OUT / "corpus"
META = OUT / "metadata"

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
        starts_dialogue = bool(re.match(r"^[“\"「『]", s))
        # 多句叙述只数句号/问号/感叹号；省略号 …… 视为标题留白，不计为多句
        hard_sentence = len(re.findall(r"[。！？]", s))
        # 强反证：对话引语起手；或一行内两个及以上硬句末标点（多句叙述）
        body_like = starts_dialogue or hard_sentence >= 2
        # 标题模式 A：仅编号（如“第36章”）
        if rest == "":
            return True, _title_kind(s)
        # 标题模式 B：编号 + 章名/副题。不以长度作为拒绝理由；
        # 较长标题（含副题、省略号）只要不构成多句叙述、不是对话引语即判标题。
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
# 打赏：支持“扔了一个/1个/N个 + 礼物名”，以及“投掷时间”；礼物名含地雷/火箭炮/火箭/手榴弹/营养液/砖头/礼物等
RE_DONATE = re.compile(
    r"(扔了?\s*[一二两三四五六七八九十\d]+\s*个\s*(地雷|火箭炮|火箭|手榴弹|营养液|砖头|礼物|花瓶|鲜花)|"
    r"投掷时间[:：]|投[了入]?\s*[一二两三四五六七八九十\d]+\s*个)")
# 作者话块起始：明确的作者口吻标记；“后记”需与篇/章标题共现，避免正文台词误触发
RE_AUTHOR_TALK = re.compile(
    r"作者有话要说|作者有话说|【作者有话要说】|【作者有话说】|作者的话|作者感言|创作谈|感言")
RE_AFTERWORD = re.compile(r"后记[&＆和]?.*(番外|起居|篇)|(番外|起居).*后记|^后记\s*$")
RE_PROMO = re.compile(
    r"(求收藏|求订阅|求票|月票|推荐票|砸票|营养液|专栏|入V|请假|存稿|"
    r"拜年|红包|留言吧|谢谢诸位|么么哒|鞠躬感谢|不定时更新|"
    r"下一本|下本|新开的文|准备写的古言|新书推荐|推荐新书|自荐新书|推荐下本|"
    r"正文到此结束|正文完|全文完|完本感言|完结感言|^正文$)")
# 作者感言/答谢语（块外整行命中才排除；“期待/谢谢”单字不触发，避免正文误删）
RE_THANKS = re.compile(
    r"^(谢谢|感谢|多谢)\s*小主们|小主们.*(陪伴|破费|厚爱|剧透|参与)|"
    r"终于敲完了最后一个字|一路陪伴|下一个故事再相逢|期待.{0,4}下一本|么么爱|"
    r"某(只|蓬).{0,6}(感动|期待|自己)|红包也在|补分")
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
    r"^作者(?:也就是|的|简介|有话)|这部作品是|本书(?:简介|内容)")
# 前置区标签行（姑母撩人：食用指南/内容标签/主角配角/一句话简介/立意），仅首章前生效
RE_FRONT_TAG = re.compile(
    r"^(【?食用指南】?|内容标签[:：]|主角[:：]|配角[:：]|一句话简介[:：]|立意[:：]|其它[:：])")
# 完结/状态标记：（全文完）、=已完结=、纯省略号装饰、HTML 注释收尾 -->
RE_END_MARK = re.compile(
    r"^[（(]全文完[）)]$|^=?已完结=?$|^=?完结=?$|^-->$|^<\!--|^[…．·。、～~\s]+$|"
    r"^——?番外连载中——?$|^——?连载中——?$")
# 末尾广告/新书宣传行（结合整行判断，避免正文普通词误删）
RE_AD = re.compile(r"(广告新开的文|新书链接|链接[:：]|打扰小主们|下一个故事再相逢|期待.{0,6}下一本)")
# 来源连载/番外状态标记（仅用于元数据标注，不判为损坏或截断）
RE_SERIAL = re.compile(r"番外连载中|连载中|正文完结.*番外|番外中展开")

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
    all_exclusions = []
    all_transforms = []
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
        # 删除记录：source_line（原始解码行号）、normalized_line（L1 压缩后行号）、
        # category、reason、original_text；章节标题同时进 chapter_index。
        exclusion_log = []
        trans_log = []
        in_talk_block = False  # 作者话块
        chap_count = 0
        review_flags = []
        first_title_seen = False  # 是否已经进入首个章节标题
        front_region_open = False  # 是否处于文案/简介前置区间
        n = len(lines_s2)
        page_candidates = []  # (index, value, text)

        def log_excl(src_line, norm_line, category, reason, text):
            exclusion_log.append({
                "file": name, "source_line": src_line, "normalized_line": norm_line,
                "category": category, "reason": reason, "original_text": text,
            })

        def log_transform(src_line, norm_line, reason, original, output):
            # 转换后保留：记录转换原因与输出内容，供 L2 重建核验追溯。
            exclusion_log.append({
                "file": name, "source_line": src_line, "normalized_line": norm_line,
                "category": "transform", "reason": reason,
                "original_text": original,
            })
            trans_log.append({
                "file": name, "source_line": src_line, "normalized_line": norm_line,
                "reason": reason, "original_text": original, "output_text": output,
            })

        for i, ln in enumerate(lines_s2):
            s = ln.strip()
            prev_blank = i > 0 and lines_s2[i - 1].strip() == ""
            next_blank = i < n - 1 and lines_s2[i + 1].strip() == ""

            # 纯数字行：先记入候选，页码判定在两遍扫描后回填（避免误删正文中的数字短句）
            if RE_PAGE_NUM.match(s):
                page_candidates.append((i, int(s), s))
                continue

            is_title, kind = is_chapter_title(ln, prev_blank, next_blank)
            if is_title:
                chap_count += 1
                first_title_seen = True
                chapters.append({
                    "file": name, "source_line": i + 1, "normalized_line": i + 1,
                    "kind": kind, "title": s,
                })
                log_excl(i + 1, i + 1, "chapter_title", kind, s)
                in_talk_block = False
                continue

            cat, reason = classify_nonbody(ln)

            # 纯装饰分隔行：不进 corpus，记录为版式元素
            if RE_SEPARATOR.match(s):
                log_excl(i + 1, i + 1, "separator", "装饰分隔行", s); continue

            # 防盗章 / 替换通知 / 占位文本（与位置无关的明确非正文行）
            if RE_ANTI.search(s):
                log_excl(i + 1, i + 1, "anti_piracy", "防盗章/替换通知/占位", s); continue

            # 完结/状态标记、HTML 注释收尾、纯省略号装饰行
            if RE_END_MARK.match(s):
                log_excl(i + 1, i + 1, "end_mark", "完结/连载/装饰标记", s); continue

            # 末尾广告 / 新书宣传（整行明确命中才排除）
            if RE_AD.search(s):
                log_excl(i + 1, i + 1, "promo", "末尾广告/新书宣传", s); continue

            # 作者话块起始（可能与感言/打赏/注释合并在同一行）
            talk_start = RE_AUTHOR_TALK.search(s) or RE_AFTERWORD.search(s)
            if talk_start:
                in_talk_block = True
                after = re.split(r"[:：]", s, maxsplit=1)[-1].strip()
                if RE_DONATE.search(s):
                    log_excl(i + 1, i + 1, "donate", "作者话行内打赏记录", s)
                elif RE_NOTE.match(after) and not RE_PROMO.search(after):
                    # 字词注释保留（去掉“作者有话要说：”前缀后写入）；记录转换原因与输出
                    out = after if after else ln
                    corpus_lines.append(out)
                    log_transform(i + 1, i + 1, "剥离作者话前缀后保留字词注释", s, out)
                else:
                    log_excl(i + 1, i + 1, "author_talk", "作者话/感言块起始", s)
                continue

            if in_talk_block:
                # 块内：必须先判已知非正文（打赏/站点/广告），
                # 再判断是否回到叙事正文；页码由两遍扫描统一回填。
                if RE_DONATE.search(s):
                    log_excl(i + 1, i + 1, "donate", "读者打赏记录", s); continue
                if cat == "site_watermark":
                    log_excl(i + 1, i + 1, cat, reason, s); continue
                if RE_AD.search(s):
                    log_excl(i + 1, i + 1, "promo", "作者话块内广告/宣传", s); continue
                if RE_NOTE.match(s) and not RE_PROMO.search(s):
                    corpus_lines.append(ln); continue
                # 回到叙事正文：退出作者话块并保留该行（避免正文连坐误删）
                if looks_like_body(s):
                    in_talk_block = False
                    corpus_lines.append(ln); continue
                log_excl(i + 1, i + 1, "author_talk", "作者话块内感言/评论行", s); continue

            if cat == "site_watermark":
                log_excl(i + 1, i + 1, cat, reason, s); continue
            if cat == "donate":
                log_excl(i + 1, i + 1, cat, reason, s); continue

            # 块外：仅明确的完结/正文标记短行排除；自荐/专栏/求收藏等搭配词只在作者话块内判定，
            # 避免“下本(一步)、自荐(枕席)”等正文子串误判。
            if RE_PROMO.match(s) and len(s) <= 20:
                log_excl(i + 1, i + 1, "promo", "完结/正文标记行", s); continue
            # 作者答谢/感言整行（谢谢小主们、一路陪伴、敲完最后一字等），不拆普通词
            if RE_THANKS.search(s):
                log_excl(i + 1, i + 1, "author_talk", "作者答谢/感言行", s); continue

            # 首章之前：前置区以真实章节标题为界。命中明确前置标记的行排除；
            # 标题出现前，文案/简介区间内未被识别为标题的非空行一并排除（不含第1章标题本身）；
            # 无法确定的行保留进 corpus 并标复核，不一刀切删除首章之后内容。
            if not first_title_seen:
                # 首章前独立书名短行（与文件名一致、无句读、<=12 字）
                if len(s) <= 12 and not re.search(r"[。！？，、：:“”「」『』]", s) and s == Path(name).stem:
                    log_excl(i + 1, i + 1, "frontmatter", "开头书名行", s); continue
                if RE_FRONTMATTER.search(s) or RE_FRONT_TAG.search(s):
                    front_region_open = True
                    log_excl(i + 1, i + 1, "frontmatter", "开头书名/作者/简介/标签/版权", s); continue
                # 独立“正文”标记 / 无冒号自我介绍行：单独排除，不打开前置区间
                if RE_INTRO.search(s) or s == "正文":
                    log_excl(i + 1, i + 1, "frontmatter", "开头标记/自我介绍行", s); continue
                # 区间延续：仅在前置标记刚出现后的紧邻行；遇对话起手或多句叙述即关闭区间，
                # 不再把后续长正文连坐排除。
                if front_region_open:
                    if re.match(r"^[“\"「『]", s) or len(re.findall(r"[。！？]", s)) >= 2:
                        front_region_open = False
                    elif i < 40:
                        log_excl(i + 1, i + 1, "frontmatter", "首章前文案/简介区间内容", s); continue
                else:
                    front_region_open = False

            # 其余视为正文
            corpus_lines.append(ln)

        # 页码判定（两遍）：先把值递增、相邻行号间距 <=35 的纯数字行连成连续页码段，
        # 段内（含首/尾）全部按页码排除；段外孤立数字行，若紧邻作者话/答谢语/分隔/前置标记，
        # 同样按页码处理；其余纯数字行保留进 L2 留人工复核，不无脑删除。
        page_lines = set()
        if page_candidates:
            # 连通段：相邻候选构成递增且行号接近
            seg = [[page_candidates[0]]]
            for k in range(1, len(page_candidates)):
                prev = page_candidates[k - 1]
                cur = page_candidates[k]
                if cur[1] > prev[1] and cur[0] - prev[0] <= 60:
                    seg[-1].append(cur)
                else:
                    seg.append([cur])
            for part in seg:
                if len(part) >= 2:
                    for idx, _, _ in part:
                        page_lines.add(idx)
                else:
                    idx, _, txt = part[0]
                    ctx = " ".join(lines_s2[j].strip() for j in (idx - 1, idx + 1) if 0 <= j < n)
                    prev_l = lines_s2[idx - 1].strip() if idx > 0 else ""
                    if RE_AUTHOR_TALK.search(ctx) or RE_THANKS.search(ctx) \
                       or RE_SEPARATOR.match(ctx) or RE_FRONT_TAG.search(ctx) \
                       or RE_THANKS.search(prev_l) or re.fullmatch(r"[。！？…，、」』）.．]+", prev_l):
                        page_lines.add(idx)
        for idx, val, txt in page_candidates:
            if idx in page_lines:
                exclusion_log.append({
                    "file": name, "source_line": idx + 1, "normalized_line": idx + 1,
                    "category": "page_num", "reason": "连续页码/夹在作者话与正文间的数字页码",
                    "original_text": txt,
                })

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
            "chapters": chap_count, "excluded_lines": len(exclusion_log),
            "clean_ratio": clean_ratio,
        })
        breakdown = {}
        for e in exclusion_log:
            breakdown[e["category"]] = breakdown.get(e["category"], 0) + 1
        cleaning.append({
            "file": name, "zero_width_removed": l1stats["removed_zw"],
            "replacement_char_fffd": repl, "private_use_chars": priv,
            "control_chars": ctrl, "direction_ctrl": dirc, "zw_detail": json.dumps(zw, ensure_ascii=False),
            "excluded_count": len(exclusion_log),
            "excluded_breakdown": json.dumps(breakdown, ensure_ascii=False),
            "clean_ratio": clean_ratio,
        })
        # 来源连载/完结状态（不判为编码损坏或截断）
        status_flags = []
        if RE_SERIAL.search(text):
            status_flags.append("来源文本处于番外/连载状态")
        # 复核清单（控制字符已在 L1 清除明确无意义者；仅残留私用区/方向符才标记）
        flags = []
        if enc.endswith("(replace)") or repl > 0:
            flags.append("编码不确定/存在替换符")
        if priv > 0: flags.append("含私用区字符")
        if dirc > 0: flags.append("含方向控制符")
        if clean_ratio > 0.25: flags.append("清洗比例偏高，需核对误删")
        if chap_count <= 2: flags.append("章节标题识别数异常偏少")
        if status_flags: flags.extend(status_flags)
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
        all_exclusions.extend(exclusion_log)
        all_transforms.extend(trans_log)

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
    write_csv(os.path.join(META, "chapter_index.csv"), chapters,
              ["file", "source_line", "normalized_line", "kind", "title"])
    write_csv(os.path.join(META, "cleaning_report.csv"), cleaning,
              ["file","zero_width_removed","replacement_char_fffd","private_use_chars",
               "control_chars","direction_ctrl","zw_detail","excluded_count","excluded_breakdown","clean_ratio"])
    write_csv(os.path.join(META, "review_required.csv"), review, ["file","flags","samples"])
    write_csv(os.path.join(META, "exclusion_log.csv"), all_exclusions,
              ["file","source_line","normalized_line","category","reason","original_text"])
    write_csv(os.path.join(META, "transform_log.csv"), all_transforms,
              ["file","source_line","normalized_line","reason","original_text","output_text"])

    # 暂存 corpus 供重复检测
    with open(os.path.join(META, "_corpus_texts.json"), "w", encoding="utf-8") as f:
        json.dump(corpus_texts, f, ensure_ascii=False)

    print(f"处理 {len(names)} 本；L1/L2 已生成；复核 {len(review)} 本。")
    for m in manifest:
        print(f"  {m['file']:<28} enc={m['detected_encoding']:<14} 章={m['chapters']:<3} "
              f"排除={m['excluded_lines']:<4} 清洗率={m['clean_ratio']:.2%}")

if __name__ == "__main__":
    main()
