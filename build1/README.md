# 古言词级三元模型与知意下一词联想（第三阶段）

本交付承接第二阶段严格句 token，训练 16 部古言小说的 KenLM 词级三元模型，并提供知意“只使用 Ngram 实际后继”的最小补丁。未重新分词，未修改冻结的 `novel_cleaned_v3`，未重做 16 轮留一书评估。

## 1. 最终模型

文件：`models/guyan_16books.ngram`

| 项目 | 数值 |
| --- | ---: |
| 严格句 | 285,772 |
| 词 token 实例 | 5,071,422 |
| unigram（转换后） | 172,620 |
| bigram（转换后） | 2,083,924 |
| trigram（转换后） | 3,761,059 |
| 文件大小 | 50,883,976 字节（约 48.53 MiB） |
| SHA-256 | `89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81` |

训练口径：Jieba 0.42.1 精确模式的既有结果；每个严格句一行；KenLM `lmplz -o 3`；默认 Modified Kneser-Ney 平滑；未使用 `--prune`，即第一版不剪枝。

ARPA 原始计数为 172,622 / 2,148,772 / 4,074,381。转换时删除 `<s>`、`</s>` 及含它们的 ngram，保留 `<unk>` 供知意动态切分，因此得到上表计数。其余 log10 概率与 backoff 不重建，仅以 `round(value × 2048)` 量化为 int16；脚本拒绝非有限值和溢出。

## 2. 知意补丁的行为

基线：知意 commit `4de2821aa1c360ccb0d2e2e1cbeb8971f22fe03b`。

补丁：`patches/zhiyi_ngram_only.patch`，共修改 10 个源码/文档文件，核心变化如下：

- 中文下一词联想直接调用 `Ngram::next_words()`，不调用神经 next-word decoder，不做混合、融合或重排序。
- 候选只来自当前动态切分状态实际存在的 bigram/trigram 后继；概率可以 backoff，但不以全局 Top unigram 补候选。
- 无上下文后继时返回空；候选限 1–6 个汉字，保留有意义的单字词，排除特殊符号和 `<unk>`。
- 保留最后 12 字、模型词表动态切分、最多 4 个下一词状态及其概率加权。
- `has_next_words()` 和会话启用判断改为检查 Ngram，不再要求神经 decoder。
- 删除 `next_min_probability`、`next_ngram_weight`、`next_ngram_pool`、`next_beam` 的配置字段及读写；旧配置中的这些键会被忽略。
- 英文模式不再由神经 next-word decoder 生成联想。

保留知意既有主模型加载生命周期：Ngram 仍随主 Laya 模型初始化，不在本阶段做彻底卸载神经模型的大规模重构。

## 3. 接入知意

在知意源码基线提交上应用补丁：

```cmd
git checkout 4de2821aa1c360ccb0d2e2e1cbeb8971f22fe03b
git apply C:\path\to\guyan_ngram_stage3\patches\zhiyi_ngram_only.patch
```

将模型放到知意可读取的位置，并在配置中设置：

```json
{
  "laya": {
    "enable": true,
    "ngram": "C:\\absolute\\path\\to\\guyan_16books.ngram",
    "ngram_weight": 0.0,
    "model_sentence_ngram_weight": 0.0,
    "next_words": true
  }
}
```

使用绝对路径可避免知意按程序模块目录解析相对路径时产生歧义。`ngram_weight = 0` 不会阻止 Ngram 加载；两个权重均设为 0，是为了避免这份古言模型参与普通拼音候选及模型长句的 Ngram 评分。知意原有的其他神经推荐流程没有被本补丁重写。

**验证边界：本轮未获取 ONNX Runtime、未构建完整知意程序，也未进行安装后的 TSF/UI 联调。已验证的是补丁后的真实 `ngram.cpp` 读取、预测、回退，以及 `config.cc` 编译。**

## 4. 从第二阶段 token 重建模型

依赖：

- Windows x64、Visual Studio 2022 C++ 构建工具；脚本使用其自带 CMake 和 Ninja 的默认路径。
- Python 3.10+，仅使用标准库。
- 第二阶段目录，包含 `derived_data/tokenized/<书名>.jsonl`。
- KenLM commit `4cb443e60b7bf2c0ddf3c745378f76cb59e254e5`，放在工作目录 `upstream/kenlm`。
- Boost 1.88.0 官方源码，放在 `upstream/boost_1_88_0`。
- 知意上述基线源码，放在 `upstream/zhiyi_ime`（仅编译探针和应用补丁时需要）。

在包含 `scripts/`、`upstream/` 的工作目录中：

```cmd
scripts\build_kenlm.cmd
```

导出全量严格句语料（书名顺序固定，不跨句、跨段或跨小说连接）：

```cmd
python scripts\prepare_token_corpus.py --stage2 C:\path\to\novel_gram_stage2 --output token_corpus\full_16books.txt --novels 乌金坠 剑拥明月 吉祥纹莲花楼 她不是潘金莲 姑母撩人 孤城闭 折腰 招魂 月中僧 有匪 浮图塔 深宫缭乱 知否？知否？应是绿肥红瘦 簪缨世族 阶上春漪 鶴唳華亭
```

训练、转换和独立结构校验：

```cmd
scripts\train_kenlm.cmd token_corpus\full_16books.txt build\full_16books.arpa 4G
python scripts\convert_arpa.py build\full_16books.arpa models\guyan_16books.ngram
python scripts\validate_ngram.py models\guyan_16books.ngram
```

`convert_arpa.py` 用 SQLite 暂存并重排上下文，完成后自动删除 `.build.sqlite`。转换侧车 JSON 记录 ARPA 与模型的大小、SHA-256、计数和过滤规则。

## 5. 真实 C++ 验证

```cmd
scripts\build_ngram_probe.cmd
build\ngram_probe.exe models\guyan_16books.ngram --backoff 一 一下 才 -2.85400390625
```

探针直接编译补丁后的 `ngram.cpp`、`text_util.cpp`、`mapped_file.cc`，并额外编译 `config.cc`。它不是 Python 模拟读取器。验证项包括：

- `Ngram::open()` 成功；
- 空上下文、未知上下文“龘”、`k = 0` 均返回空；
- 已知上下文产生真实后继，至少出现单字候选；
- 对“（一，一下，才）”这一 bigram 存在、trigram 缺失的用例，`log10_p` 实测与 ARPA 量化和均为 `-2.85400390625`。

结果见：

- `predictions/guyan_16books_predictions.json`：最终模型 16 组上下文、每组最多 10 个候选及 ln P。
- `predictions/sample_2books_predictions.json`：两书链路的工程验证记录；两书模型本身不纳入精简交付。
- `validation/stage3_validation.json`：已验证、未验证和未评估事项。
- `models/guyan_16books.ngram.validation.json`：magic、数组长度、8 字节对齐、词表排序、索引范围、组内排序和尾部完整性检查。

如需从另一份三阶 ARPA 自动选择汉字回退用例：

```cmd
python scripts\select_backoff_case.py build\full_16books.arpa --output tests\full_backoff_case.json
```

## 6. 结果解释与限制

- 预测样例只证明工程链路和少量实际输出，不证明整体预测质量，也不代表已经达到实用水平。
- 第二阶段的 unigram/bigram 指标不能当作本三元模型或知意动态切分接口的效果。本阶段未重新进行 16 轮留一书评估，未给出 trigram Top-K 命中率。
- 沿用 Jieba 分词，没有人工分词金标准；稀疏上下文可能返回空，虚词覆盖可能受“禁止全局 unigram 补候选”的设计取舍影响。
- 未加入词类、古风度、小说权重或人工加权词表。
- 交付不包含 ARPA、训练语料、tokenized 缓存、SQLite、KenLM/Boost 构建产物或上游源码。

`manifest.json` 列出交付包中其余每个文件的字节数和 SHA-256；清单自身按约定不纳入哈希列表。
