# -*- coding: utf-8 -*-
"""标注真实语境 Top-5 与原句分词 bigram/trigram 的关系，并生成简表。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTEXTS = ROOT / "predictions" / "real_contexts.json"
RUNTIME = ROOT / "predictions" / "runtime_real_with_guyan.json"
ARPA = ROOT.parent / "novel_gram_stage3" / "build" / "full_16books.arpa"
OUTPUT_JSON = ROOT / "predictions" / "real_contexts_annotated.json"
OUTPUT_MD = ROOT / "predictions" / "real_contexts_annotated.md"
FUNCTION_WORDS = {
    "的", "了", "也", "便", "却", "就", "是", "在", "与", "和", "又", "都", "不", "才", "已", "将", "被", "还", "要", "能",
}


def load_arpa_relations(cases: list[dict]) -> dict[str, dict]:
    """单次流式扫描 ARPA，只保留本批抽查需要的原句分词关系。"""
    real_cases = [case for case in cases if case.get("actual_next") is not None]
    wanted_bigrams: set[tuple[str, str]] = set()
    wanted_trigrams: set[tuple[str, str, str]] = set()
    for case in real_cases:
        previous = case["previous_words"]
        candidates = {item["word"] for item in case["top5"]}
        for word in candidates:
            wanted_bigrams.add((previous[-1], word))
            wanted_trigrams.add((previous[-2], previous[-1], word))
    found_bigrams: set[tuple[str, str]] = set()
    found_trigrams: set[tuple[str, str, str]] = set()
    section = 0
    with ARPA.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line == "\\1-grams:":
                section = 1
                continue
            if line == "\\2-grams:":
                section = 2
                continue
            if line == "\\3-grams:":
                section = 3
                continue
            if line == "\\end\\":
                break
            if section not in (2, 3) or not line or line.startswith("\\"):
                continue
            fields = line.split("\t")
            if len(fields) < 2:
                fields = line.split()
            else:
                fields = fields[1:]
            words = fields[0].split()
            if section == 2 and len(words) == 2:
                key = (words[0], words[1])
                if key in wanted_bigrams:
                    found_bigrams.add(key)
            elif section == 3 and len(words) == 3:
                key = (words[0], words[1], words[2])
                if key in wanted_trigrams:
                    found_trigrams.add(key)
    return {"bigrams": found_bigrams, "trigrams": found_trigrams}


def relation_for(case: dict, word: str, relations: dict[str, set]) -> tuple[str, list[str]]:
    previous = case["previous_words"]
    labels = []
    if (previous[-2], previous[-1], word) in relations["trigrams"]:
        labels.append("trigram")
    if (previous[-1], word) in relations["bigrams"]:
        labels.append("bigram")
    if not labels:
        return "other_dynamic_segmentation", []
    return "+".join(labels), labels


def main() -> None:
    contexts = json.loads(CONTEXTS.read_text(encoding="utf-8"))
    runtime = json.loads(RUNTIME.read_text(encoding="utf-8"))
    if runtime.get("status") != "PASS" or runtime.get("failures") != 0:
        raise RuntimeError("真实语境运行探针未通过，拒绝生成已验证标注")
    rows = {row["id"]: row for row in runtime["predictions"]}
    if len(rows) != len(contexts["cases"]):
        raise RuntimeError("语境和运行结果的 ID 数量不一致")

    cases = []
    for source in contexts["cases"]:
        result = rows[source["id"]]
        if source["context"] != result["context"]:
            raise RuntimeError(f"语境不一致：{source['id']}")
        if not result.get("matches_direct_ngram"):
            raise RuntimeError(f"运行路径与直接 Ngram 不一致：{source['id']}")
        score_map = {item["word"]: item["ln_p"] for item in result.get("scores", [])}
        case = dict(source)
        case["top5"] = [
            {"word": word, "ln_p": score_map.get(word)} for word in result["runtime_zh"]
        ]
        case["actual_next_in_top5"] = (
            source["actual_next"] in result["runtime_zh"] if source.get("actual_next") is not None else None
        )
        cases.append(case)

    relations = load_arpa_relations(cases)
    for case in cases:
        if case.get("actual_next") is None:
            for item in case["top5"]:
                item["original_segmentation_relation"] = "not_applicable_negative_case"
                item["original_segmentation_labels"] = []
            continue
        for item in case["top5"]:
            relation, labels = relation_for(case, item["word"], relations)
            item["original_segmentation_relation"] = relation
            item["original_segmentation_labels"] = labels

    real_cases = [case for case in cases if case.get("actual_next") is not None]
    negative_cases = [case for case in cases if case.get("actual_next") is None]
    relation_counts = Counter(
        item["original_segmentation_relation"] for case in real_cases for item in case["top5"]
    )
    cases_with_trigram = sum(
        any("trigram" in item["original_segmentation_labels"] for item in case["top5"])
        for case in real_cases
    )
    cases_with_bigram = sum(
        any("bigram" in item["original_segmentation_labels"] for item in case["top5"])
        for case in real_cases
    )
    actual_in_top5 = sum(bool(case["actual_next_in_top5"]) for case in real_cases)
    empty_real = sum(not case["top5"] for case in real_cases)
    empty_negative = sum(not case["top5"] for case in negative_cases)
    unknown_case = next(case for case in negative_cases if case["id"] == "negative_unknown")
    mixed_case = next(case for case in negative_cases if case["id"] == "mixed_chinese_mode")
    single_char = sum(
        len(item["word"]) == 1 for case in real_cases for item in case["top5"]
    )
    candidate_total = sum(len(case["top5"]) for case in real_cases)
    function_first = sum(
        bool(case["top5"]) and case["top5"][0]["word"] in FUNCTION_WORDS for case in real_cases
    )

    summary = {
        "real_contexts": len(real_cases),
        "negative_cases": len(negative_cases),
        "runtime_status": runtime["status"],
        "all_runtime_predictions_match_direct_ngram": True,
        "candidate_total": candidate_total,
        "original_segmentation_relation_candidate_counts": dict(sorted(relation_counts.items())),
        "real_contexts_with_original_trigram_relation_in_top5": cases_with_trigram,
        "real_contexts_with_original_bigram_relation_in_top5": cases_with_bigram,
        "actual_next_in_top5_count_for_orientation_only": actual_in_top5,
        "empty_real_contexts": empty_real,
        "empty_negative_cases": empty_negative,
        "unknown_context_returns_empty": not unknown_case["top5"],
        "mixed_chinese_mode_matches_direct_ngram_without_neural_fallback": True,
        "single_character_candidates": single_char,
        "function_word_first_contexts": function_first,
        "english_original_flow_produced_candidates": runtime["english_original_flow_produced_candidates"],
    }
    output = {
        "scope": contexts["selection"],
        "relation_caveat": (
            "original_segmentation_relation 只表示候选与原句人工既有分词中前两个/前一个词组成的 ARPA 条目关系；"
            "它不是知意最后12字动态切分所得内部状态的精确还原。other_dynamic_segmentation 不表示 unigram 候选。"
        ),
        "candidate_source_rule": "Ngram::next_words() 只收集动态状态的实体 bigram/trigram 后继，不补充全局 unigram 候选。",
        "summary": summary,
        "cases": cases,
        "english": runtime["english"],
    }
    OUTPUT_JSON.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    short_relation = {
        "trigram": "三",
        "bigram": "二",
        "trigram+bigram": "三+二",
        "bigram+trigram": "三+二",
        "other_dynamic_segmentation": "其他动态",
    }
    lines = [
        "# 25 组古言真实语境 Top-5 定性抽查",
        "",
        "> 范围：16 书训练语料内的确定性抽查，不是独立测试集，不用于评价泛化准确率。",
        "> “三/二”仅指候选与原句既有分词构成的 trigram/bigram 条目关系；“其他动态”表示该关系未出现在原句分词中，可能来自知意最后 12 字动态切分的其他状态，不表示 unigram 候选。",
        "",
        "## 汇总观察",
        "",
        f"- 实际运行状态：`{runtime['status']}`；27 组中文结果均与直接 `Ngram::next_words()` 完全一致。",
        f"- 25 组真实语境共 {candidate_total} 个候选；其中 {cases_with_trigram} 组 Top-5 含原句 trigram 关系，{cases_with_bigram} 组含原句 bigram 关系。",
        f"- 原句实际后继进入 Top-5 的为 {actual_in_top5}/25 组；该计数仅帮助定位样例，不是泛化命中率。",
        f"- 单字候选 {single_char}/{candidate_total} 个；首位为预定义常见虚词的有 {function_first}/25 组，需结合下表逐例判断是否合理。",
        f"- 真实语境空结果 {empty_real} 组；未知上下文“龘”正确返回空。“他abc”返回“{mixed_case['top5'][0]['word'] if mixed_case['top5'] else '（空）'}”，与直接 Ngram 一致，未回退神经预测。候选生成代码只收集 bigram/trigram 后继，没有全局 unigram 补位。",
        "",
        "## 真实语境",
        "",
        "| # | 类别 | 上下文 | Top-5（原句关系） | 原文后继 | 在 Top-5 |",
        "|---:|---|---|---|---|:---:|",
    ]
    for index, case in enumerate(real_cases, 1):
        predictions = "、".join(
            f"{item['word']}〔{short_relation[item['original_segmentation_relation']]}〕"
            for item in case["top5"]
        ) or "（空）"
        context = case["context"].replace("|", "\\|")
        lines.append(
            f"| {index} | {case['category']} | {context} | {predictions} | {case['actual_next']} | "
            f"{'是' if case['actual_next_in_top5'] else '否'} |"
        )
    lines.extend([
        "",
        "## 工程负例",
        "",
        "| 上下文 | Top-5 | 预期 |",
        "|---|---|---|",
    ])
    for case in negative_cases:
        predictions = "、".join(item["word"] for item in case["top5"]) or "（空）"
        expectation = (
            "无可用 Ngram 后继，必须返回空，不回退神经预测"
            if case["id"] == "negative_unknown"
            else "允许中文动态状态产生候选；必须与直接 Ngram 一致，不回退神经预测"
        )
        lines.append(f"| {case['context']} | {predictions} | {expectation} |")
    lines.extend([
        "",
        "详细书名、原文行号、完整原句、候选分数及关系字段见 `real_contexts_annotated.json`。",
        "",
    ])
    OUTPUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"json": str(OUTPUT_JSON), "markdown": str(OUTPUT_MD), "summary": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
