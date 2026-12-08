# 知意 1.7.4 古言下一词补丁

本补丁只替换现有知意 1.7.4 安装中的 `zhiyi-server.exe`，并在用户配置中设置独立的古言下一词模型。它不替换 TSF、`.ime`、资源 DLL、设置程序或安装器，不修改注册表，也不改变 IPC 协议。

## 模型职责

- `laya.ngram`：保留知意原来的 `zh.ngram` 和用户已有设置，继续服务普通拼音候选及长句评分。
- `laya.next_words_ngram`：新增，只服务中文提交后的古言下一词联想。
- `laya.next_words`：设为 `true`。
- 没有古言下一词模型时，中文联想留空，不回退到神经中文预测；英文仍走原生 decoder 流程。
- 不把 `ngram_weight` 或 `model_sentence_ngram_weight` 改为 0。

## 使用前

1. 确认当前安装为知意 1.7.4。
2. 保留本目录中的 `zhiyi-server.exe`、`apply.ps1`、`rollback.ps1`、`patch_common.psm1` 和 `manifest.json`。
3. 第三阶段模型默认从以下工作区位置读取，不重复放进补丁包：

   `novel_gram_stage3/deliverable/guyan_ngram_stage3/models/guyan_16books.ngram`

   模型 SHA-256 必须为：

   `89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81`

## 应用补丁

在本目录启动 Windows PowerShell，执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\apply.ps1"
```

脚本会自动请求管理员权限并显示 UAC。正常应用需要管理员权限，因为要替换活动安装目录中的服务端。

如果模型已移到其他位置：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\apply.ps1" -ModelPath "D:\models\guyan_16books.ngram"
```

脚本会：

- 只读取 64 位 HKLM 卸载项中的 `InstallLocation` 来定位活动 1.7.4 目录；拒绝不可靠或不符合版本的目录。
- 只读取 `HKCU\Software\ZhiyiIME\DataDirectory` 来识别用户数据位置，实际数据目录是其下的 `zhiyi`；默认是 `%USERPROFILE%\zhiyi`。
- 校验补丁 EXE、文件版本和模型 SHA-256。
- 把原版 EXE 和配置备份到 `<用户数据>\guyan-ngram-patch\backup\`。
- 把模型复制为 `<用户数据>\models\guyan_16books.ngram`。
- 使用官方 `zhiyi-installer-helper.exe`，只停止当前会话中完整路径匹配的目标服务端；不会按进程名强杀所有服务端。
- 原子替换服务端并只合并两个必要配置字段，然后校验结果；若服务端原本在运行，按官方机制重新启动。
- 失败时尝试恢复服务端和配置。模型与备份会保留，便于排查和重试。

重复执行是幂等的，不会重复备份或重写已正确的配置。

> `-InstallDirectory` 与 `-UserDataDirectory` 是隔离测试接口。只有二者同时显式指定且不带 `-RealInstallation` 时，脚本才进入隔离模式：不读注册表、不控制进程、不请求管理员。不要把真实目录用于这种测试模式。

## 确认生效

### 1. 配置

打开实际用户数据目录中的 `default.json`，应看到：

```json
{
  "laya": {
    "next_words": true,
    "next_words_ngram": "<用户数据>\\models\\guyan_16books.ngram"
  }
}
```

同时，原来的 `laya.ngram`、`ngram_weight`、`model_sentence_ngram_weight` 及其他设置应保持原值。不要照抄示例去覆盖整份配置。

### 2. 应用日志和模型加载日志

应用与回滚记录位于 `<用户数据>\guyan-ngram-patch\apply.log` 和 `rollback.log`。

引擎通过 `OutputDebugStringW` 输出加载信息。可用 DebugView 或调试器查看，成功时应分别出现：

```text
n-gram loaded from <官方 zh.ngram 路径>
next-word n-gram loaded from <用户数据>\models\guyan_16books.ngram
```

这两条日志分别对应普通评分模型和中文下一词模型。

### 3. 实际输入

按 `ui_test_vectors.md` 操作。每组先粘贴前文，再通过知意拼音输入并提交最后词；不能直接粘贴完整上下文就假定触发联想。六组预期 Top-5 已与本次生产引擎探针及直接古言 Ngram 核对。

使用 `manual_acceptance.md` 记录连续联想、数字键、Esc、英文、混合文本以及普通拼音和长句体验。上述 UI 和交互项目没有在本阶段代为验收。

## 回滚

在本目录执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\rollback.ps1"
```

恢复活动安装目录中的 EXE 同样需要管理员权限，脚本会请求 UAC。

- 当前 EXE 是本补丁：恢复原备份并校验 SHA-256。
- 当前 EXE 已是记录的原版：跳过 EXE，只检查配置。
- 当前 EXE 是未知文件或官方新版：**绝不覆盖它**，只清理仍等于补丁值的配置字段，并明确输出跳过状态。
- 配置采用字段级合并，保留补丁后用户修改的无关设置；用户后来已改动的两个补丁字段也不会被强行覆盖。
- 模型、原版备份、状态及日志均保留，不删除。

官方升级后补丁不会自动迁移到新版本，新增字段可由未修改的官方程序安全忽略。若要再次使用本补丁，必须回到受支持的 1.7.4 目标并重新校验、应用；不要手工把旧 EXE 放进新版目录。

## 已验证范围

详见 `test_results.md` 和 `test_results.json`。生产构建、双模型加载、27 组中文预测、无模型负例、英文流程、8 组普通评分对照、配置重载，以及临时目录中的应用／回滚／失败／升级模拟均已自动验证。

没有执行真实安装补丁、真实回滚、TSF 注册或注销，也没有代替用户完成实际打字 UI 验收。
