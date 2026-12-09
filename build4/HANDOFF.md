# 知意 1.7.4 古言 Ngram 补丁真实环境未生效： 交接文档

日期：2026-12-09

## 0. 一句话结论

用户已亲自在真实环境运行第五阶段 `build3\apply.ps1`，脚本返回 `applied`，但知意输入法界面没有可感知变化。当前只能确认“应用脚本报告写入成功”，**不能确认实际运行进程已经切换、最终有效配置正确、古言模型已经加载，或 TSF 界面已经收到并展示预测结果**。根因尚未定位。

接手后请先收集真实环境证据，不要立即重训模型、调整权重、重写补丁或替换更多官方文件。

---

## 1. 项目目标与当前阶段

项目目标是把古言小说语料训练出的词级 Ngram 模型接入官方知意输入法 1.7.4，用于中文“下一词”预测，同时尽量保持官方普通拼音、长句评分和英文预测行为不变。

此前阶段已经完成语料、统计、模型和引擎侧接入工作。当前排查对象是第五阶段生产构建 `build3`，不是重新开展语料或模型训练。

当前设计的关键分工：

- `laya.ngram`：继续使用官方 `zh.ngram`，负责普通拼音及长句评分。
- `laya.next_words_ngram`：新增字段，只指向古言模型，负责中文下一词预测。
- 中文下一词没有古言模型时返回空结果，不回退到神经中文预测。
- 英文仍使用原 decoder。
- IPC、TSF 和官方设置程序没有为此重新编译或改写。

最后一轮小幅修正只改变配置落点和补丁脚本，没有重新编译生产服务端。

---

## 2. 关键目录与交付物

工作根目录：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram
```

第五阶段目录：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5
```

生产补丁目录：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3
```

生产服务端：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3\zhiyi-server.exe
```

生产服务端 SHA-256：

```text
ffa6aec0ed3ea4283ef00d98442e2dbb13a3d7abe6d901a8a022a374271ed4d4
```

第三阶段古言模型：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage3\deliverable\guyan_ngram_stage3\models\guyan_16books.ngram
```

模型 SHA-256：

```text
89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81
```

源码基线 commit：

```text
4de2821aa1c360ccb0d2e2e1cbeb8971f22fe03b
```

源码补丁：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\patches\zhiyi_ngram_only_stage5.patch
```

源码补丁 SHA-256：

```text
725fa564ae5ddc3dcbf526da5f1ca030020015aa00d38a558139118de62550df
```

补丁累计修改 10 个 tracked 文件，反向 apply 检查通过。没有 Git commit，也没有 push。

`build3` 最终交付清单为 11 个文件，`manifest.json` 的 `patch_revision=2`，交付哈希此前已全部校验通过。**不要为了排查随手改动 `build3` 内文件，否则会破坏清单和哈希对应关系。**

---

## 3. 最后一次配置修正的前因后果

### 3.1 原方案的问题

早期 `apply.ps1` 将：

```text
laya.next_words_ngram
laya.next_words=true
```

写入：

```text
%USERPROFILE%\zhiyi\default.json
```

但官方知意 1.7.4 的 `zhiyi-settings.exe` 不认识新增的 `next_words_ngram` 字段。官方设置程序保存其他设置时，会调用 `Config::to_user_json()`，再通过 `replace_user_config()` 整份替换用户配置，导致新增字段可能被删除。

### 3.2 当前最小修正

当前方案改为：

- 古言模型仍放在用户数据目录：

  ```text
  C:\Users\SoSer\zhiyi\models\guyan_16books.ngram
  ```

- 将 `laya.next_words_ngram` 和 `laya.next_words=true` 合并到当前活动安装目录：

  ```text
  C:\Program Files\ZhiyiIME\1.7.4.c606f2ae\data\default.json
  ```

- 不修改用户原有 `%USERPROFILE%\zhiyi\default.json`。
- 不改变用户配置中的 `laya.ngram`、`ngram_weight`、`model_sentence_ngram_weight` 等值。
- 应用前备份安装目录原来的 `data\default.json`。
- 回滚时恢复原服务端和原基础配置，并校验哈希。
- 官方升级模拟中，不允许把旧版本 EXE 或旧基础配置覆盖到未知／新版安装目录。

### 3.3 这一修正引入的待查边界

当前补丁只保证基础配置中 `next_words=true`。如果用户配置里显式存在：

```json
{
  "laya": {
    "enable": false
  }
}
```

或：

```json
{
  "laya": {
    "next_words": false
  }
}
```

用户配置可能在合并时覆盖基础配置，使最终有效配置仍关闭预测。

此前的 ConfigStore 回归测试覆盖了“旧版设置程序整份替换用户配置后，基础古言字段仍保留”，但**没有覆盖“用户配置显式设置 false”的边界**。因此，真实用户配置的覆盖值是本次排查重点之一。

这只是待验证假设，不是已确认根因。

---

## 4. 已完成的自动验证

以下结果属于隔离测试或探针测试，不应被当作真实 UI 已生效的证据。

### 4.1 引擎及行为测试

- 生产构建为 x64 Release、AMD64，文件版本 `1.7.4.0`。
- 27/27 中文语境的预测与直接古言 Ngram 结果一致。
- 无古言下一词模型时，27/27 中文语境返回空。
- 英文输出在有无古言模型时一致。
- 8 组普通候选默认顺序一致。
- 测试向量能区分官方模型与古言模型，权重对照有效。
- 配置重载保留双模型路径及评分权重。

### 4.2 补丁脚本测试

Windows PowerShell 版本：

```text
5.1.26100.9818
```

已有补丁测试结果：

```text
10/10 PASS
```

新增 ConfigStore 回归结果：

```text
PASS
```

该回归模拟旧版设置程序整份替换用户配置，随后通过 `prepare_update()` 以及重新从磁盘初始化执行 `build_effective_config()`。最终仍保留：

- 古言模型路径；
- 官方 `ngram/zh.ngram`；
- `ngram_weight=1.0`；
- `model_sentence_ngram_weight=3.0`。

回滚测试还验证：

- 服务端恢复原 SHA-256；
- 基础配置恢复原 SHA-256；
- 用户配置不变；
- 未知或新版目录不会被旧文件覆盖。

### 4.3 测试进程中的模型加载证据

测试探针日志：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\probe_debug_strings.log
```

已经出现：

```text
n-gram loaded from ...\models\ngram\zh.ngram
next-word n-gram loaded from ...\guyan_16books.ngram
```

这证明**测试进程**曾分别加载官方 Ngram 和古言下一词 Ngram，但不证明真实安装中的服务端也加载成功。

### 4.4 测试结果文件

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3\test_results.md
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3\test_results.json
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\patch_test_results.json
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\settings_save_test_results.json
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\probe_with_next.json
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\probe_without_next.json
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\probe_debug_strings.log
```

测试脚本：

```text
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\test_patch.ps1
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\test_settings_save.ps1
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\tests\stage5_config_store_probe.cpp
```

---

## 5. 真实故障现象：目前唯一确定的现场信息

用户在真实环境亲自执行：

```powershell
C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3> powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\apply.ps1"
```

返回：

```json
{"status":"applied","server":"C:\\Program Files\\ZhiyiIME\\1.7.4.c606f2ae\\zhiyi-server.exe","config":"C:\\Program Files\\ZhiyiIME\\1.7.4.c606f2ae\\data\\default.json","model":"C:\\Users\\SoSer\\zhiyi\\models\\guyan_16books.ngram"}
```

随后用户报告：

> 知意输入法并无变化（似乎没起作用）。

此前助手没有执行真实应用、真实回滚、TSF 注册或注册表修改。真实应用是用户本人执行的。

目前缺少以下现场信息：

- 用户具体测试了什么文本；
- 是否通过知意候选提交了最后一个词；
- 是否只是直接粘贴了完整上下文；
- 测试发生在应用后多久，是否等到模型加载完成；
- 当前运行的服务端到底是哪一个进程和文件；
- 最终有效配置中的 `laya.enable`、`laya.next_words` 和古言路径；
- 真实运行日志中是否出现模型加载、预测请求或预测结果。

所以，`applied` 不能被解释为“功能已端到端生效”；“界面没变化”也还不能被解释为“模型无效”。

---

## 6. 已核对的 UI 触发链路

源码检查得到以下链路。

### 6.1 必须由合格的中文候选提交触发

`session_manager.cc` 中的 `commit_brings_next_words()` 在中文模式只接受 `CommitSource::kCandidate` 的合格文字提交。

以下来源不应被默认视为有效触发：

- 原始字母；
- 标点；
- 数字；
- 直接粘贴完整上下文。

提交后，`process_key()` 才调用 `schedule_next_words()`。

### 6.2 调度预测还要通过多项检查

`schedule_next_words()` 会检查：

- 客户端是否具有 `kClientCapabilityNextWords`；
- runtime 是否存在；
- 配置是否启用；
- 预测源是否可用。

上下文来自：

```cpp
entry.engine->laya_context(256)
```

它不是简单读取文本框中的全部文字。

已有调试输出包括：

```text
client cannot show them
no runtime
neither the n-gram nor the decoder is loaded
```

### 6.3 工作线程与中文模型

`NextWordsWorker` 调用 `LayaRerank::next_words()`；中文下一词读取独立的 `next_words_ngram`。

因此，完整端到端链路至少是：

```text
知意候选提交
  → session_manager 确认合格提交
  → schedule_next_words
  → 客户端能力 / runtime / 配置检查
  → 获取 laya_context(256)
  → NextWordsWorker
  → LayaRerank::next_words
  → 古言 Ngram 返回结果
  → next_words_done / IPC
  → TSF 展示
```

引擎探针只覆盖其中一段，不能证明 TSF 和 UI 的最后一段正常。

---

## 7. 正确的第一组 UI 复测向量

不要直接粘贴完整句子后等待预测。

正确操作：

1. 先粘贴前文：

   ```text
   贵妃的视线重新落在凤袍
   ```

2. 再通过知意输入法的正常候选提交最后词：

   ```text
   上
   ```

3. 此时完整上下文应为：

   ```text
   贵妃的视线重新落在凤袍上
   ```

4. 等待下一词候选。

直接古言 Ngram 的预期 Top-5 为：

```text
看、的、了、有、她
```

这组结果用于对照模型与引擎行为，不应在未验证 UI 链路前承诺界面一定原样显示这五项。

复测时应记录：

- 测试应用／文本框；
- 中文模式状态；
- 最后词是否确实通过知意候选提交；
- 提交时间；
- 等待时长；
- 屏幕实际结果；
- 同时间段的运行日志。

---

## 8. 优先假设清单

以下均为假设，按排查价值排序，不代表已经证实。

### 假设 A：测试动作没有形成合格的中文候选提交

例如直接粘贴完整上下文，没有经过 `CommitSource::kCandidate`，因此根本不会调度下一词预测。

### 假设 B：真实运行的仍是旧服务端

`apply.ps1` 返回成功只说明脚本完成文件及配置写入。可能存在：

- 旧进程没有退出；
- 停止／启动的不是当前实际进程；
- 运行路径与脚本返回路径不一致；
- 应用后又启动了他处服务端。

必须核对进程完整路径、启动时间和文件哈希。

### 假设 C：用户配置显式关闭预测，覆盖基础配置

重点检查真实用户配置中的：

```text
laya.enable
laya.next_words
```

基础配置中写入 `next_words=true`，不等于合并后的最终有效配置一定为 true。

### 假设 D：真实环境资源、权限或运行时加载失败

包括：

- 古言模型路径不可读；
- 模型文件缺失或哈希不符；
- 运行资源不完整；
- ONNX Runtime 初始化失败；
- 真实服务端与测试探针运行环境不同。

### 假设 E：异步模型尚未加载完成就立即测试

此前一次 DebugView 捕获运行中，模型加载约 95 秒；普通探针运行则很快。这个 95 秒只是一段既有观察，不能推断真实机器必然需要 95 秒，但足以说明“应用后立刻测试”可能过早。

应以真实日志中的加载完成事件为准。

### 假设 F：TSF 能力、IPC 或 UI 展示链路未打通

可能存在引擎已经返回预测，但客户端能力声明、`next_words_done`、IPC 或 TSF presentation 没有完成展示。此前没有真实 UI 端到端验证。

---

## 9. 建议接手后的排查顺序

### 第一步：先保存现场，不急于回滚或重复应用

在收集证据前不要：

- 反复运行 `apply.ps1`；
- 立即回滚；
- 替换其他官方 DLL／EXE；
- 注册或注销 TSF；
- 修改注册表、COM 或系统 IME；
- 重训模型或调整评分权重。

否则可能覆盖最有价值的故障现场。

### 第二步：确认实际操作，并用标准向量复测

先让用户按第 7 节步骤操作，尤其确认最后一个“上”是通过知意候选提交，而不是粘贴或直接上屏。

如果此前测试方式不对且正确操作后生效，即可停止深入修改，只补一份使用说明和验证记录。

### 第三步：只读核对真实文件

在取得用户允许后，只读检查：

1. 当前安装服务端：

   ```text
   C:\Program Files\ZhiyiIME\1.7.4.c606f2ae\zhiyi-server.exe
   ```

   应核对 SHA-256 是否为：

   ```text
   ffa6aec0ed3ea4283ef00d98442e2dbb13a3d7abe6d901a8a022a374271ed4d4
   ```

2. 基础配置：

   ```text
   C:\Program Files\ZhiyiIME\1.7.4.c606f2ae\data\default.json
   ```

   检查 `laya.next_words_ngram` 是否指向真实模型，`laya.next_words` 是否为 true，同时记录原 `laya.ngram` 和评分权重。

3. 用户配置：

   ```text
   C:\Users\SoSer\zhiyi\default.json
   ```

   重点检查 `laya.enable`、`laya.next_words` 是否显式为 false，以及用户配置是否包含 `next_words_ngram`。按当前设计，用户配置不包含新增字段是正常现象。

4. 真实模型：

   ```text
   C:\Users\SoSer\zhiyi\models\guyan_16books.ngram
   ```

   应核对 SHA-256 是否为：

   ```text
   89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81
   ```

5. 应用状态和日志。按脚本设计，以下文件应存在，但本交接编写时尚未由助手读取核实：

   ```text
   C:\Users\SoSer\zhiyi\guyan-ngram-patch\state.json
   C:\Users\SoSer\zhiyi\guyan-ngram-patch\apply.log
   C:\Users\SoSer\zhiyi\guyan-ngram-patch\backup\zhiyi-server-1.7.4.original.exe
   C:\Users\SoSer\zhiyi\guyan-ngram-patch\backup\data-default-before.json
   ```

可使用以下只读 PowerShell 示例：

```powershell
$install = 'C:\Program Files\ZhiyiIME\1.7.4.c606f2ae'
Get-FileHash "$install\zhiyi-server.exe" -Algorithm SHA256
(Get-Item "$install\zhiyi-server.exe").VersionInfo | Format-List FileVersion, ProductVersion
Get-FileHash "$env:USERPROFILE\zhiyi\models\guyan_16books.ngram" -Algorithm SHA256

$base = Get-Content "$install\data\default.json" -Raw | ConvertFrom-Json
$base.laya | Select-Object enable, next_words, next_words_ngram, ngram, ngram_weight, model_sentence_ngram_weight

$user = Get-Content "$env:USERPROFILE\zhiyi\default.json" -Raw | ConvertFrom-Json
$user.laya | Select-Object enable, next_words, next_words_ngram, ngram, ngram_weight, model_sentence_ngram_weight
```

不要仅看到基础配置字段存在就停止；必须继续核对用户覆盖和实际进程。

### 第四步：核对正在运行的真实服务端

只读查询示例：

```powershell
Get-CimInstance Win32_Process -Filter "Name='zhiyi-server.exe'" |
  Select-Object ProcessId, ExecutablePath, CreationDate, CommandLine
```

需要回答：

- 有几个服务端进程？
- 完整路径是否就是脚本返回的安装路径？
- 进程启动时间是在应用之前还是之后？
- 该路径文件哈希是否等于生产补丁哈希？

如果需要停止或启动真实进程，应先取得用户同意，并明确记录操作前后状态。

### 第五步：抓取真实提交过程的调试输出

使用 DebugView 或调试器，在标准 UI 向量复测的同一时间段捕获真实服务端日志，重点搜索：

```text
model loaded from
n-gram loaded from
next-word n-gram loaded from
no next-word n-gram
[ZhiyiIME] next words:
client cannot show them
no runtime
neither the n-gram nor the decoder is loaded
```

建议保留完整时间窗，而不是只复制单行错误。记录应用、进程启动、模型加载、候选提交和预测返回的先后关系。

如果生产二进制没有足够日志，先如实记录“当前证据不足”，再考虑在隔离环境增加日志探针；不要直接替换更多真实安装文件。

### 第六步：根据日志分流，而不是继续猜测

| 观察结果 | 优先排查方向 |
|---|---|
| 没有合格提交或下一词调度日志 | 测试动作、`CommitSource`、上下文、TSF 触发链 |
| 有提交，但配置关闭或预测源不可用 | 基础配置、用户覆盖、`build_effective_config()` |
| 运行进程路径或哈希不对 | 实际进程生命周期、启动路径、是否仍为旧 EXE |
| 双模型未加载，出现路径或运行时错误 | 文件权限、模型哈希、运行资源、ONNX Runtime |
| 已加载双模型，但中文预测为空 | 抓取真实 `request.context`，与直接 Ngram 结果对照 |
| 有 `next words` 结果但 UI 不显示 | `next_words_done`、IPC、客户端能力、TSF presentation |
| 等待加载完成后正常 | 异步加载时序和使用说明，不必改模型 |

---

## 10. 最小修复原则

只有拿到证据后才决定修哪里：

- 若是操作方式问题：补使用说明，不改代码。
- 若是旧进程未切换：修正进程重启或提示逻辑，不重训模型。
- 若只是用户配置显式 `false`：先向用户说明。可优先让用户通过官方设置开启；若必须改用户 JSON，需另行备份并取得明确同意，因为这会改变此前“不改用户配置”的约束。
- 若是资源或运行时问题：补齐真实运行条件，不随意改评分权重。
- 若是上下文不符：先对照真实 `request.context` 和直接 Ngram，不盲目改模型。
- 若是 UI／IPC 问题：只修相应链路，不重写 Ngram 引擎。

如确需代码变更，应保持小补丁，并重新运行已有 10 项补丁测试和 ConfigStore 回归。若只是现场操作或进程问题，不应无故重新编译完整输入法、TSF 或设置程序。

---

## 11. 建议的验收标准

真正关闭此问题前，至少应有以下证据：

1. 实际运行的 `zhiyi-server.exe` 路径和 SHA-256 已确认。
2. 最终有效配置中古言模型路径正确，预测开关确实开启。
3. 原 `laya.ngram`、`ngram_weight`、`model_sentence_ngram_weight` 未被意外改变。
4. 真实日志确认官方 Ngram 和古言下一词 Ngram 均加载，或有明确证据说明为何另一个模型不需要加载。
5. 使用“先粘贴前文、再通过知意候选提交最后词”的方式完成真实 UI 复测。
6. 能区分并记录：引擎无结果、引擎有结果但 IPC 未送达、IPC 已送达但 UI 未展示。
7. 官方设置程序保存其他设置后，古言基础字段和最终有效路径仍保留。
8. 英文预测及普通候选行为没有引入新回归。
9. 若执行回滚，服务端和基础配置恢复原 SHA-256，用户配置不被修改。

---

## 12. 回滚信息

真实回滚命令为：

```powershell
cd C:\Users\SoSer\Documents\kimi\workspace\gram\novel_gram_stage5\build3
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\rollback.ps1"
```

回滚需要管理员权限。**不要在未获用户明确同意时直接执行。**建议先收集现场证据，再由用户决定是否回滚。

回滚后应核对：

- 服务端哈希与备份原文件一致；
- `data\default.json` 哈希与备份原文件一致；
- 用户配置没有被修改；
- 不在未知或新版安装目录中写入旧文件。

---

## 13. 环境约束与禁止事项

- 工作目录以 `C:\Users\SoSer\Documents\kimi\workspace\gram` 为主。
- 不操作真实安装目录、用户配置或系统组件，除非用户明确授权相应诊断／修复动作。
- 不注册／注销 TSF，不修改注册表、COM 或系统 IME。
- 不 push，不 Git commit。
- 不重训、不重分词、不重做完整安装包。
- 不把隔离探针通过描述成真实 UI 通过。
- 不把 `applied` 描述成模型已在真实进程加载。
- 不把任何优先假设写成已确认根因。
- 不为顺手修改而破坏 `build3` 的 11 文件清单和 manifest 哈希。

---

## 14. 建议首轮回报模板

完成第一轮只读诊断和标准复测后，建议按以下格式回报：

```text
1. 用户实际操作：
   是否候选提交最后词；测试应用；提交时间；等待时间。

2. 实际运行进程：
   PID；完整路径；启动时间；EXE SHA-256。

3. 基础配置：
   next_words；next_words_ngram；ngram；两个评分权重。

4. 用户覆盖：
   enable；next_words；是否存在 next_words_ngram；其他相关覆盖。

5. 模型文件：
   路径；是否存在；SHA-256；是否可读。

6. 真实日志：
   官方 Ngram 加载；古言 Ngram 加载；提交；调度；预测结果；IPC/UI 错误。

7. 标准向量结果：
   完整上下文；实际 Top-N；与“看、的、了、有、她”的差异。

8. 当前结论：
   已证实事实 / 已排除假设 / 仍待验证假设。

9. 建议最小下一步：
   只提出与现有证据直接对应的一步，不提前 redesign。
```

最重要的排查入口是：**真实有效配置、实际运行进程、标准候选提交方式，以及同一时间窗的 DebugView 日志。**
