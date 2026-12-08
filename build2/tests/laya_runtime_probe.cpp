// Stage 4 integration probe: calls the real LayaRerank next-word path.
#include <windows.h>

#include <chrono>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#include <json.hpp>
#include <cxxime/config.h>
#include <cxxime/laya_rerank.h>

#include "ngram.h"
#include "text_util.h"

using json = nlohmann::json;

namespace {

std::vector<std::string> direct_words(const std::vector<std::pair<std::string, double>>& predictions) {
  std::vector<std::string> words;
  for (const auto& prediction : predictions) words.push_back(prediction.first);
  return words;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
  SetConsoleOutputCP(CP_UTF8);
  if (argc != 5) {
    std::cerr << "usage: stage4-next-word-probe.exe LAYA_DIR NGRAM_OR_NONE INPUT.json OUTPUT.json\n";
    return 2;
  }
  const std::string model_dir = laya::wide_to_utf8(argv[1]);
  const std::string ngram_arg = laya::wide_to_utf8(argv[2]);
  const std::string input_path = laya::wide_to_utf8(argv[3]);
  const std::string output_path = laya::wide_to_utf8(argv[4]);
  const bool require_ngram = ngram_arg != "NONE";

  cxxime::Config config;
  config.laya.enable = true;
  config.laya.model_dir = model_dir;
  config.laya.onnx = "laya.feather.onnx";
  config.laya.cache = false;
  config.laya.ngram = require_ngram ? ngram_arg : "";
  config.laya.ngram_weight = 0.0;
  config.laya.model_sentence_ngram_weight = 0.0;
  config.laya.next_words = true;

  std::ifstream input_stream(input_path);
  if (!input_stream) {
    std::cerr << "cannot open input JSON\n";
    return 2;
  }
  const json input = json::parse(input_stream);
  auto& rerank = cxxime::LayaRerank::instance();
  rerank.preload(config);
  cxxime::LayaRerankStats stats;
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(180);
  do {
    stats = rerank.stats();
    if (stats.model_ready || stats.model_failed) break;
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
  } while (std::chrono::steady_clock::now() < deadline);
  stats = rerank.stats();

  json output;
  output["model_dir"] = model_dir;
  output["onnx"] = config.laya.onnx;
  output["ngram"] = config.laya.ngram;
  output["require_ngram"] = require_ngram;
  output["ngram_weight"] = config.laya.ngram_weight;
  output["model_sentence_ngram_weight"] = config.laya.model_sentence_ngram_weight;
  output["model_ready"] = stats.model_ready;
  output["model_failed"] = stats.model_failed;
  output["ngram_ready"] = stats.ngram_ready;
  output["has_next_words"] = rerank.has_next_words();
  output["predictions"] = json::array();
  int failures = 0;
  if (!stats.model_ready || stats.model_failed) ++failures;
  if (stats.ngram_ready != require_ngram) ++failures;

  laya::Ngram direct;
  if (require_ngram && !direct.open(ngram_arg)) ++failures;
  bool any_chinese = false;
  for (const auto& item : input.at("cases")) {
    const std::string id = item.at("id").get<std::string>();
    const std::string context = item.at("context").get<std::string>();
    const auto runtime = rerank.next_words(config, context, "zh", 5);
    any_chinese = any_chinese || !runtime.empty();
    json row;
    row["id"] = id;
    row["context"] = context;
    row["runtime_zh"] = runtime;
    if (require_ngram) {
      const auto predictions = direct.next_words(context, 5);
      const auto expected = direct_words(predictions);
      const bool match = runtime == expected;
      if (!match) ++failures;
      row["direct_ngram"] = expected;
      row["matches_direct_ngram"] = match;
      row["scores"] = json::array();
      for (const auto& prediction : predictions) {
        row["scores"].push_back({{"word", prediction.first}, {"ln_p", prediction.second}});
      }
    } else if (!runtime.empty()) {
      ++failures;
      row["unexpected_neural_fallback"] = true;
    }
    output["predictions"].push_back(std::move(row));
  }
  if (require_ngram && !any_chinese) ++failures;

  output["english"] = json::array();
  bool any_english = false;
  for (const auto& value : input.at("english_contexts")) {
    const std::string context = value.get<std::string>();
    const auto words = rerank.next_words(config, context, "en", 5);
    any_english = any_english || !words.empty();
    output["english"].push_back({{"context", context}, {"runtime_en", words}});
  }
  if (!any_english) ++failures;
  output["english_original_flow_produced_candidates"] = any_english;
  output["failures"] = failures;
  output["status"] = failures == 0 ? "PASS" : "FAIL";
  std::ofstream(output_path) << output.dump(2) << '\n';
  std::cout << output.dump(2) << '\n';
  return failures == 0 ? 0 : 1;
}
