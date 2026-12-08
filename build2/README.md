# 古言 Ngram × 知意：第四阶段集成验证

本阶段不重训、不重分词，使用第三阶段既有 `guyan_16books.ngram`，修正知意补丁的中英文分支，完成 x64 全量编译和真实 `LayaRerank::next_words()` 运行验证。

## 验证结论

| 层次 | 状态 | 证据 |
|---|---|---|
| 知意 x64 源码完整编译 | **通过** | Release / Ninja，日志到 `[260/260]`，末尾 `build OK` |
| 古言模型实际加载 | **通过** | 日志明确记录第三阶段模型的绝对路径及 48 MB；探针 `ngram_ready=true` |
| 中文接口预测 | **通过** | 8 组工程上下文和 27 组真实/负例上下文均与直接 `Ngram::next_words()` 完全一致 |
| 英文原流程接口 | **通过** | 有无古言 Ngram 时均能返回原有 decoder 候选 |
| 无 Ngram 时中文行为 | **通过** | 8 组中文全部返回空，不回退神经预测 |
| TSF / UI 实际使用 | **未验证** | 未安装、未注册 DLL、未操作正式输入法；原因和待测项见下文 |

“接口预测通过”不等于“输入法界面已经验收”。

## 源码与模型

- 知意基线：`4de2821aa1c360ccb0d2e2e1cbeb8971f22fe03b`
- 项目版本：1.7.4
- 补丁：`patches/zhiyi_ngram_only_stage4.patch`
- 补丁已与当前源码 `git diff --binary` 逐字节对照一致，并通过反向 `git apply --check`。
- 古言模型不在本包内，继续使用第三阶段交付：
  `novel_gram_stage3/deliverable/guyan_ngram_stage3/models/guyan_16books.ngram`
- 模型大小：50,883,976 字节
- 模型 SHA-256：`89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81`

补丁行为：

- 仅 `lang == "zh"` 进入纯古言 Ngram 下一词路径，不调用神经 next-word decoder，不做融合，不补全局 unigram。
- 其他语言保留原 `NextWords::predict_mixed()` 路径和旧参数。
- `has_next_words()` 同时接受 Ngram 或原 decoder。
- 恢复 `next_min_probability`、`next_ngram_weight`、`next_ngram_pool`、`next_beam` 及配置读写兼容。
- 中文上下文含英文字母时仍按传入的中文语言分支处理；无神经回退。
- 既有 12 字上下文、最多 4 个动态状态加权、实际 bigram/trigram 后继、1–6 字过滤保持不变。

## 完整构建

构建环境：Visual Studio 2022 Build Tools，MSVC 19.44.35229（工具集 14.44.35207），CMake 3.31.6-msvc6，Ninja 1.12.1，x64 Release，`CXXIME_PRODUCTION_BUILD=OFF`。

在知意源码目录的开发者命令环境中执行：

```cmd
python scripts\fetch_onnxruntime.py
python scripts\fetch_model.py
set "VS_PATH=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools"
build_laya.bat
```

本次完整日志为 `logs/build_x64.log`。主要产物包括：

- `build/server/zhiyi-server.exe`
- `build/tsf/zhiyi_tsf_x64.dll`
- `build/legacy_ime/zhiyi_ime_x64.ime`
- `build/settings/zhiyi-settings.exe`
- `build/resource/zhiyi-resources.dll`
- `build/engine/cxxime-engine.lib`

产物大小、PE 架构和 SHA-256 见 `build_info.json`。编译产物仍保留在工作区的 `upstream/zhiyi_ime/build/`，没有复制进精简交付包。本次执行的是完整编译，不宣称运行了公开仓库中未附带的私有测试集。

## 实际运行验证

探针直接调用修改后的真实 `cxxime::LayaRerank::next_words()`，同时用同一模型直接调用 `laya::Ngram::next_words()` 作对照。知意当前仍随 Laya 主模型生命周期加载 Ngram，因此测试也加载了正式 Laya ONNX、tokenizer 和 next-word decoder；不是脱离主模型只测一个文件读取器。

测试配置的核心口径：

```json
{
  "laya": {
    "enable": true,
    "ngram": "第三阶段 guyan_16books.ngram 的绝对路径",
    "ngram_weight": 0.0,
    "model_sentence_ngram_weight": 0.0,
    "next_words": true
  }
}
```

结果文件：

1. `predictions/runtime_with_guyan.json`
   - `model_ready=true`、`ngram_ready=true`、`has_next_words=true`、`failures=0`。
   - 8 组中文全部与直接 Ngram 一致。
   - “龘”返回空；“他abc”返回“的”，与直接 Ngram 一致，不是神经回退。
   - 英文示例：`I am` → `not / an / going / looking / the`。
2. `predictions/runtime_without_ngram.json`
   - `ngram_ready=false`、`failures=0`。
   - 8 组中文全部为空，英文仍返回候选。
3. `predictions/runtime_real_with_guyan.json`
   - 25 组真实上下文和 2 个工程负例全部与直接 Ngram 一致，`failures=0`。
   - 英文原流程仍返回候选。

对应调试日志在 `logs/`。其中 `runtime_real_with_guyan_debug.log` 明确记录古言模型路径； decoder 加载日志只说明英文原流程所需资源已加载，不代表中文调用了 decoder，中文路径由源码分支及逐例直接 Ngram 对照共同确认。

普通拼音排序和长句评分配置方面，本测试将 `ngram_weight` 和 `model_sentence_ngram_weight` 都置为 0，补丁未改相关排序算法；但本探针只针对下一词接口，不把它当作拼音排序或长句评分的完整端到端回归。

## 25 组真实语境抽查

结果见：

- `predictions/real_contexts_annotated.md`：简洁表格和定性观察。
- `predictions/real_contexts_annotated.json`：书名、语料行、完整原句、Top-5 分数、原句分词关系等详细字段。

摘要：

- 25 组均来自既有 16 书训练语料，属于工程和定性抽查，**不是独立泛化测试集**。
- 共 125 个候选；25 组 Top-5 均含原句 trigram 关系，25 组均含原句 bigram 关系。
- 原句实际后继出现在 22 组 Top-5 中，只用于定位样例，不作为泛化准确率。
- 单字候选 92/125；首位属于预定义常见虚词的有 9/25，说明单字和虚词现象仍需实际使用观察。
- 12 个候选与原句前词没有直接 bigram/trigram 条目关系，标为 `other_dynamic_segmentation`；这不表示 unigram 候选。
- “龘”为空；“他abc”为“的”且与直接 Ngram 一致。

`original_segmentation_relation` 只表示候选与原句既有分词之间的 ARPA 条目关系，不是对知意内部动态切分状态的精确还原。

## TSF / UI 边界与待验证事项

公开源码的顶层 CMake 明确说明 host probe 等开发测试工具不在公开仓库中；本副本不存在 `diagnostics/host_takeover/probe/CMakeLists.txt`。当前没有现成、安全、免注册的 TSF 测试宿主，因此本轮没有注册 `zhiyi_tsf_x64.dll`，没有覆盖正式版本，也没有修改注册表。

仍需在独立、可回滚的 Windows 测试环境验证：

1. 中文上屏后出现古言联想，且与相同上下文的探针一致。
2. 选择联想词后继续预测，形成连续联想。
3. 无后继时不显示伪造候选，混合中文上下文不回退神经预测。
4. 英文模式的界面内联想仍正常。
5. 混合中英文文本不崩溃、不异常。
6. Esc、其他按键关闭联想、数字选词等操作正常。
7. 普通拼音候选排序与长句 Ngram 评分的端到端回归。

英文 API 已验证不等于英文 UI 已验证。

## 复现探针

工作区第四阶段根目录保留以下布局：

```text
novel_gram_stage4/
  upstream/zhiyi_ime/tools/laya_smoke/CMakeLists.txt
  tests/laya_runtime_probe.cpp
  tests/debug_capture.cpp
  tests/runtime_contexts.json
  predictions/real_contexts.json
```

将交付包中的 `tools/laya_smoke/CMakeLists.txt` 和 `tests/` 按相同布局放回第四阶段根目录，再运行 `build_laya.bat` 可重建探针。运行示例（Git Bash，路径按需调整）：

```bash
./upstream/zhiyi_ime/build/tools/laya_smoke/stage4-debug-capture.exe \
  "$PWD/logs/runtime_real_with_guyan_debug.log" \
  "$PWD/upstream/zhiyi_ime/build/tools/laya_smoke/stage4-next-word-probe.exe" \
  "$PWD/upstream/zhiyi_ime/build/server/laya" \
  "C:/path/to/guyan_16books.ngram" \
  "$PWD/predictions/real_contexts.json" \
  "$PWD/predictions/runtime_real_with_guyan.json"
```

将模型参数改为 `NONE` 可复现无 Ngram 对照。主模型首次初始化约需 90–105 秒，这不是性能基准。

## 文件完整性

`manifest.json` 列出交付包内各文件的字节数和 SHA-256；`build_info.json` 另列工作区编译产物和外部模型引用。包内不含模型、ARPA、ONNX/Laya、上游完整源码或构建目录。
