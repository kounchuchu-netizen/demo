# -*- coding: utf-8 -*-
"""从第二阶段严格句token中确定性抽取25组真实语境及2个工程负例。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENIZED = ROOT.parent / "novel_gram_stage2" / "derived_data" / "tokenized"
BOOKS = [
    "乌金坠", "剑拥明月", "吉祥纹莲花楼", "她不是潘金莲", "姑母撩人", "孤城闭", "折腰", "招魂",
    "月中僧", "有匪", "浮图塔", "深宫缭乱", "知否？知否？应是绿肥红瘦", "簪缨世族", "阶上春漪", "鶴唳華亭",
]
CATEGORIES = ["人物言行", "称谓", "虚词", "固定表达", "人物指代", "叙述动作"]
SPEECH = {"道", "说", "问", "答", "笑", "说道", "问道", "笑道", "答道", "低声", "开口", "摇头", "点头", "皱眉", "抬头", "回头", "看", "看着"}
TITLES = {"公子", "姑娘", "陛下", "殿下", "娘娘", "王爷", "公主", "大人", "师父", "夫人", "皇上", "郡主", "世子", "侯爷"}
FUNCTION = {"的", "了", "也", "便", "却", "就", "是", "在", "与", "和", "又", "都", "不", "才", "已", "将", "被", "还", "要", "能"}
PRONOUNS = {"我", "你", "他", "她", "它", "我们", "你们", "他们", "她们", "自己"}


def han_word(value: str) -> bool:
    return bool(value) and 1 <= len(value) <= 6 and all("\u4e00" <= char <= "\u9fff" for char in value)


def category(word: str) -> str:
    if word in SPEECH:
        return "人物言行"
    if word in TITLES:
        return "称谓"
    if word in FUNCTION:
        return "虚词"
    if word in PRONOUNS:
        return "人物指代"
    if len(word) >= 3:
        return "固定表达"
    return "叙述动作"


def main() -> None:
    per_book: dict[str, dict[str, list[dict]]] = {}
    for book in BOOKS:
        found: dict[str, list[dict]] = {name: [] for name in CATEGORIES}
        source = TOKENIZED / f"{book}.jsonl"
        with source.open("r", encoding="utf-8") as handle:
            for line in handle:
                paragraph = json.loads(line)
                for sentence in paragraph["sentences"]:
                    words = sentence["words"]
                    for index in range(2, len(words)):
                        actual = words[index]
                        if not han_word(actual) or not all(han_word(word) for word in words[index - 2:index]):
                            continue
                        context = "".join(words[:index])
                        if not 9 <= len(context) <= 24:
                            continue
                        kind = category(actual)
                        row = {
                            "id": f"{book}_p{paragraph['derived_corpus_line']}_s{sentence['sentence_index']}_w{index + 1}",
                            "novel": book,
                            "derived_corpus_line": paragraph["derived_corpus_line"],
                            "sentence_index": sentence["sentence_index"],
                            "target_word_index_one_based": index + 1,
                            "category": kind,
                            "context": context,
                            "model_context_last_12_chars": context[-12:],
                            "context_chars": len(context),
                            "previous_words": words[index - 2:index],
                            "actual_next": actual,
                            "source_sentence": sentence["text"],
                        }
                        found[kind].append(row)
        for kind in CATEGORIES:
            found[kind].sort(key=lambda row: (abs(row["context_chars"] - 12), row["derived_corpus_line"], row["target_word_index_one_based"]))
            per_book.setdefault(book, found)
            per_book[book][kind] = found[kind][:6]

    selected = []
    for round_index in range(2):
        for book_index, book in enumerate(BOOKS):
            if len(selected) >= 25:
                break
            kind = CATEGORIES[(book_index + round_index * 3) % len(CATEGORIES)]
            choices = per_book[book][kind]
            if not choices:
                continue
            selected.append(choices[min(round_index, len(choices) - 1)])
    if len(selected) != 25:
        raise RuntimeError(f"只抽取到{len(selected)}组真实语境")
    # De-duplicate any repeated source position while preserving the deterministic order.
    unique = list({row["id"]: row for row in selected}.values())
    if len(unique) != 25:
        raise RuntimeError(f"真实语境去重后只有{len(unique)}组")
    negative = [
        {
            "id": "negative_unknown", "category": "工程负例", "context": "龘",
            "model_context_last_12_chars": "龘", "actual_next": None,
        },
        {
            "id": "mixed_chinese_mode", "category": "工程负例", "context": "他abc",
            "model_context_last_12_chars": "他abc", "actual_next": None,
        },
    ]
    output = {
        "selection": "16书训练语料内确定性定性抽查，不是泛化测试集",
        "real_context_count": 25,
        "negative_case_count": 2,
        "cases": unique + negative,
        "english_contexts": ["I am", "hello", "this is"],
    }
    destination = ROOT / "predictions" / "real_contexts.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(destination), "real_contexts": len(unique), "negative_cases": 2}, ensure_ascii=False))


if __name__ == "__main__":
    main()
