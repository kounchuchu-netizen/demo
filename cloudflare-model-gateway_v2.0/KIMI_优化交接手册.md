# Cloudflare LLM Gateway：优化与问题处理交接手册

**交接对象：Kimi**  
**日期：2026-12-04**  
**项目：cloudflare-model-gateway**  
**当前阶段：第一版已部署，DeepSeek 已验证可用，Gemini 故障待诊断**

---

# 一、项目目标：先明确不要做错方向

这个项目的目的，是为 ChatGPT 提供两个可按需调用的外部模型 API：

- Gemini Flash
- DeepSeek Flash

它们是 ChatGPT 自己使用的外部认知工具，而不是面向用户的多模型对话系统。

预期使用方式：

1. ChatGPT 根据当前讨论判断是否需要外部模型。
2. 一旦决定调用，同时向 Gemini 和 DeepSeek 发送请求。
3. 两者独立返回结果。
4. ChatGPT 自己判断是否采纳、部分采纳、核验或完全忽略。
5. 最终回答仍由 ChatGPT 负责。

外部模型主要用于信息补充、发散探索、头脑风暴、跨领域检索、体系构建、机制解释、竞争性假说、反例和独立判断。

不要求用户阅读两份模型回答，也不要求 ChatGPT 必须使用返回内容。

## 核心工程原则

**保持 Worker 简单，将思考和调用决策留给 ChatGPT。**

不要把项目扩展为复杂的 Agent 系统、多模型评审平台或通用 API 聚合平台。

特别注意：

- 不需要在 Worker 内部固定 Gemini 和 DeepSeek 的角色。
- 不需要 Worker 评估两个模型谁回答得更好。
- 不需要自动合并两份回答。
- 不需要自动进行第二轮模型互审。
- 不要静默切换模型或自动降级到另一家服务。
- 不要求模型维持连续会话或长期记忆。
- 不要为了增加功能而扩大接口复杂度。

---

# 二、项目位置与当前实现

GitHub：

https://github.com/kounchuchu-netizen/demo/tree/main/cloudflare-model-gateway

线上 Worker：

https://llm-chat-gateway.kounchuchu.workers.dev

当前主要文件：

- `src/gateway.js`：当前 Wrangler 指定的主入口。
- `src/index.js`：仓库中另有一份旧实现，目前不是 Wrangler 主入口。
- `wrangler.jsonc`：Worker 部署与环境配置。
- `package.json`：项目脚本及 Wrangler 依赖。
- `README.md`：部署和接口文档。
- `CHATGPT_使用手册.md`：ChatGPT 调用说明。
- `KIMI_优化交接手册.md`：此前的交接文档，应以本手册为更新依据。

当前 Wrangler 配置：

- Worker 名称：`llm-chat-gateway`
- 主入口：`src/gateway.js`
- DeepSeek 模型：`deepseek-flash`
- Gemini 模型：`gemini-4-hydrogen`
- 默认请求体限制：32 KiB
- 默认输出 Token 上限：8192
- CORS：`*`

已配置的 Secrets 名称：

- `DEEPSEEK_API_KEY`
- `GEMINI_API_KEY`

**绝对禁止读取、打印、提交或写入任何 Secret 的实际值。**只检查是否存在，不能输出其内容。

最近一次已记录的部署版本 ID：

`55a31c7b-6271-4d5b-abc2-27328718620f`

这是此前手册记录的版本号，不代表已经确认当前线上运行的就是该版本。后续部署应重新记录实际版本。

---

# 三、线上实际测试结果：以本次测试为准

2026-12-04，ChatGPT 通过外部 Node.js 执行环境，直接访问线上 Worker，并同时发起了健康检查、DeepSeek 和 Gemini 三个请求。

测试请求均为极短文本：

`Reply with exactly: OK`

输出上限为 8 tokens。

| 测试 | HTTP 状态 | 耗时 | 返回结果 |
|---|---:|---:|---|
| GET /health | 200 | 346 ms | `{"ok":true}` |
| DeepSeek Flash | 200 | 1051 ms | 正确返回 `OK` |
| Gemini | 502 | 17941 ms | 网关返回 `upstream_status: 503` |

## 已经确认的事情

1. Worker 已经成功部署并可从外部访问。
2. `/health` 路由可用。
3. ChatGPT 当前的外部执行环境能够向 Worker 发起 HTTP 请求。
4. DeepSeek 的密钥配置、模型调用和响应转换链路已经完成一次真实端到端验证。
5. ChatGPT 可以在一次执行任务中并发发起两个模型请求，并分别取得结果。
6. Gemini 请求能够到达 Worker，但其上游请求仍然失败。

## Gemini 故障尚未确认的事情

目前只能确认：

- Worker 对外返回 HTTP 502。
- 错误体中的 `upstream_status` 为 503。
- 当前代码对 Gemini 的网络异常和 5xx 设置了有限重试。
- 本次请求总耗时约 17.9 秒。
- 网关没有向调用方返回 Google 的具体错误正文。

不能由此直接断定：

- API Key 无效。
- 模型名称错误。
- Google 项目没有权限。
- 额度耗尽。
- 模型已经下线。

这些都需要进一步证据。

Google 官方文档说明，Gemini API 的 503 可能属于暂时性的服务不可用，并建议通过指数退避与抖动进行有限重试；应根据具体错误内容确定原因，而不是直接更换模型。参考：

https://ai.google.dev/gemini-api/docs/troubleshooting

**当前最高优先级：查清 Gemini 503 的具体原因，不要先重写 Gemini 接口。**

---

# 四、第一优先级：Gemini 故障诊断

当前 `src/gateway.js` 的 Gemini 调用方式为：

`POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`

请求认证使用：

`x-goog-api-key`

这是当前项目采用的官方 Gemini Developer API 请求路径。

## 4.1 先修复错误诊断能力

当前代码在上游响应非 2xx 时，只返回：

`The model provider rejected the request.`

以及：

`upstream_status`

这不足以诊断当前问题。

建议修改为：

- 保留 Google 上游 HTTP 状态码。
- 解析上游 JSON 错误体。
- 返回经过筛选的 `error.status`。
- 返回经过长度限制和敏感信息过滤的 `error.message`。
- 如果存在 `Retry-After`，保留该信息。
- 如果存在安全的上游请求 ID，保留它。
- 记录本次请求尝试次数。
- 记录总耗时及最后一次请求耗时。

错误响应示意：

~~~json
{
  "error": {
    "message": "Upstream request failed.",
    "provider": "gemini",
    "upstream_status": 503,
    "upstream_code": "UNAVAILABLE",
    "upstream_message": "Sanitized provider error",
    "attempts": 3,
    "retry_after": null,
    "elapsed_ms": 17000
  }
}
~~~

字段可以根据 Google 实际返回结构调整，不必机械照抄示例。

**安全要求：**

- 不返回任何 API Key。
- 不返回认证请求头。
- 不回传完整请求体。
- 不默认保存用户原始消息。
- 对错误文本设置长度限制。
- 不把上游任意 HTML 或超长响应直接返回给客户端。

## 4.2 增加单次上游请求超时

目前 `fetchProvider` 没有明确设置超时。

增加可配置的单次请求超时，例如 20～30 秒。具体数值应结合 Cloudflare Worker 执行环境和 Gemini 实际响应速度确定。

超时后应：

- 中止当前请求。
- 返回清晰的超时状态。
- 不影响另一个模型的独立请求。
- 不把网络超时误报成 API Key 无效。

## 4.3 检查重试策略

当前代码：

- Gemini：最多 3 次尝试，包含首次请求。
- DeepSeek：1 次尝试。
- Gemini 5xx 和网络异常会重试。
- 采用约 1 秒、2 秒递增等待，并加入随机抖动。

建议保留有限重试的思路，但完善策略：

1. 仅针对可恢复错误重试，例如 408、429、500、502、503、504 及暂时性网络异常。
2. 不对 400、401、403 等明显的客户端错误进行重试。
3. 如果上游返回 `Retry-After`，合理尊重该字段，但设置最大等待时间。
4. 保留指数退避和随机抖动。
5. 明确限制最大尝试次数和总耗时。
6. 不进行无限重试。

注意：网络中断时，不能始终确定上游是否已经完成生成。重试可能造成重复调用，因此必须有限。

Google 官方建议针对暂时性错误进行指数退避，并明确不应重试无效请求、无效密钥等客户端错误。

## 4.4 不要立即更换模型或 Endpoint

目前 `gemini-4-hydrogen` 是项目中配置的模型名。

在检查 Google 的实际错误信息、当前模型 API 文档和模型可用性之前：

- 不要擅自换成其他 Gemini 模型。
- 不要改成第三方 API 中转。
- 不要把 503 自动解释成 Key 无效。
- 不要删除 Gemini 支持。

应先确认实际失败原因，再决定是否需要调整模型参数、项目设置或模型名称。

## 4.5 Gemini 响应转换

当前代码通过 `toChatCompletion()` 将 Gemini 原生响应转换成 OpenAI 风格响应。

目前主要转换：

- 文本内容。
- Finish Reason。
- Token 使用量。
- 响应 ID。

这对于普通文本调用基本够用。

但如果以后启用 Google Search Grounding，需要保留相应的来源与 Grounding 元数据，不能在转换时全部丢弃。

本阶段先解决 503，不必为了尚未使用的多模态能力重写响应转换。

---

# 五、第二优先级：修正项目文件和文档的一致性

当前仓库有几个明确的不一致。

## 5.1 `.dev.vars.example` 不存在

README 声称本地开发时可以复制：

`.dev.vars.example`

但仓库中实际没有该文件。

README 还使用了 `MODEL_API_KEY`，而当前 `src/gateway.js` 实际使用：

- `DEEPSEEK_API_KEY`
- `GEMINI_API_KEY`

需要补齐正确的 `.dev.vars.example`。

示意：

~~~env
DEEPSEEK_API_KEY=replace_with_local_test_key
GEMINI_API_KEY=replace_with_local_test_key
~~~

只放占位符，不要放真实密钥。

## 5.2 增加 `.gitignore`

当前项目目录中没有找到 `.gitignore`。

至少排除：

- `.dev.vars`
- `.env`
- `.env.*`
- `node_modules/`
- Wrangler 本地状态和其他可能包含凭据的本地文件。

注意：如果 `.env.example` 或 `.dev.vars.example` 是需要提交的模板文件，应通过明确规则保留。

## 5.3 核对 `src/index.js`

当前 `wrangler.jsonc` 的 `main` 指向：

`src/gateway.js`

但仓库中还存在 `src/index.js`。

`src/index.js` 是另一套不同架构的实现，包含：

- 可配置的 Provider。
- 可配置的 Upstream URL。
- Durable Object 使用量限制相关代码。
- 另一套请求校验和转发逻辑。

它不是当前部署入口。

要求：

1. 确认 `src/index.js` 是否为遗留文件。
2. 不要把它与 `src/gateway.js` 的逻辑混合。
3. 不要因为它包含额外功能就直接切换 Wrangler 入口。
4. 如果确定无用，可以删除或移动到明确的 legacy 目录。
5. 保证项目只有一套明确的生产入口。

## 5.4 修正 `CHATGPT_使用手册.md`

文档必须与实际接口一致：

- `/health` 当前只返回 `{"ok":true}`，不返回模型列表。
- `/health` 只能说明 Worker 入口可用，不能证明两个上游模型都可用。
- 当前接口只接受 `system`、`user`、`assistant` 三种角色。
- 当前不支持 `developer` 角色。
- 不支持 `stream`。
- 不支持工具调用和多模态输入。
- 不支持模型搜索工具配置。
- Gemini 已经存在 503 故障，不能描述成两个模型都已验证通过。

尤其是现有使用手册写了 `system、developer、user、assistant`，这与实际校验逻辑不一致。

需要决定是：
- 修改文档，只声明当前真实支持的角色；
- 或者在代码中实现 `developer` 到 `system` 的安全兼容转换，再进行测试。

不能让文档和接口继续互相矛盾。

---

# 六、第三优先级：完善最小接口可靠性

当前接口：

- `GET /health`
- `POST /v1/chat/completions`

请求体采用 OpenAI Chat Completions 风格。

示例：

~~~json
{
  "model": "deepseek-flash",
  "messages": [
    {
      "role": "system",
      "content": "请独立分析问题，提供有价值的解释路径。"
    },
    {
      "role": "user",
      "content": "当前需要探索的问题"
    }
  ],
  "max_tokens": 2048
}
~~~

Gemini 调用时将 `model` 替换成：

`gemini-4-hydrogen`

## 6.1 请求校验

当前已经具备：

- 请求体 32 KiB 上限。
- 最多 32 条消息。
- 单条消息 12000 字符上限。
- 消息总计 20000 字符上限。
- 模型白名单。
- 输出 Token 上限。
- 纯文本消息校验。
- 固定上游地址。
- 不允许调用方传入任意 URL 或上游认证头。

这些限制总体合理，建议保留。

不要为追求所谓 OpenAI 全兼容而接受任意参数。

## 6.2 输出和耗时信息

建议为正常响应增加少量便于诊断的元数据，或者通过响应 Header 返回：

- 实际模型名称。
- 上游 Provider。
- 总耗时。
- 请求 ID。
- Token 使用量。

不要为了这些信息改变标准的 `choices` 和 `usage` 结构。

如果需要增加非标准元数据，使用明确的扩展字段，不能破坏 OpenAI 风格客户端解析。

## 6.3 错误状态

建议区分：

| 情况 | 返回方式 |
|---|---|
| 请求格式错误 | 400 |
| 内容类型错误 | 415 |
| 请求体超限 | 413 |
| 模型未配置 | 503 |
| 上游认证或请求错误 | 网关错误，并保留安全诊断字段 |
| 上游暂时不可用 | 502，并保留上游状态 |
| 上游请求超时 | 明确的超时错误 |
| Worker 内部异常 | 500 |

不要把所有错误都压缩成同一个泛化消息，否则后续很难诊断。

---

# 七、第四优先级：调用行为与模型参数

## 7.1 双模型并行由 ChatGPT 负责

当前 Worker 每次请求只选择一个模型。

这是正确的设计，不需要立即改变。

ChatGPT 会从外部 Node.js 执行环境同时向 Worker 发出两次 POST：

- 一次选择 `gemini-4-hydrogen`。
- 一次选择 `deepseek-flash`。

调用端可以采用 `Promise.allSettled()`，分别取得两份结果。

要求：

- 两个请求真正并行。
- 一方失败不影响另一方。
- 保留各自状态、耗时、模型名和返回内容。
- 不因一方超时而丢弃另一方的成功结果。
- 不在 Worker 内部合并结果。
- 不自动从 Gemini 降级到 DeepSeek，反之亦然。

初期不需要新增 `/compare` 或 `/dual` 接口。

## 7.2 DeepSeek 思考模式

当前代码明确设置：

~~~json
{
  "thinking": {
    "type": "disabled"
  }
}
~~~

这是为了保持 Flash 调用响应敏捷。

DeepSeek 官方文档确认 `deepseek-flash` 支持思考模式和非思考模式，默认情况下思考模式开启；显式设置 disabled 可以关闭。

参考：

https://api-docs.deepseek.com/guides/thinking_mode/

目前建议保留非思考模式默认值。

不必因为 ChatGPT 本身正在进行复杂推理，就要求外部模型也进行长篇推理。它们更重要的贡献是快速提供不同信息、解释和思路。

如果未来确实需要更深入的独立判断，再增加可选参数，不要改变默认行为。

## 7.3 Gemini 思考配置

目前 Gemini 没有明确指定思考级别。

先测量实际响应速度和输出质量。不要在未确认 `gemini-4-hydrogen` 支持的参数之前，直接添加推理级别配置。

---

# 八、第五优先级：搜索能力（后续扩展）

搜索是后续值得实现的能力，但不要与当前 Gemini 503 故障混为一谈。

当前 Worker：

- 只接受 `messages`、`model`、`max_tokens`。
- 不接受 `tools` 字段。
- 不会因为 Prompt 写了“请搜索”就自动开启真实搜索。
- Gemini 响应转换会丢失部分 Grounding 元数据。

所以目前不能把普通文本生成等同于真实网络搜索。

## 8.1 DeepSeek 搜索

DeepSeek 官方在 2026-11-13 发布了应用能力 API 扩展。

`deepseek-flash` 已支持：

- Web Search。
- URL Reading。
- 搜索引用。
- 根据思考模式使用不同搜索方式。

在 Chat Completions API 中，非思考模式也可以开启 `deepseek_web_search` 工具。

官方资料：

https://api-docs.deepseek.com/updates/

https://api-docs.deepseek.com/api/create-chat-completion/

当前代码的 `thinking: disabled` 与非思考模式搜索能力并不冲突，但 Worker 尚未转发相应工具配置。

## 8.2 Gemini 搜索

Gemini API 有 Google Search Grounding 能力。

后续需要核实当前模型是否支持对应工具参数，并正确转换原生请求。

应保留：
- Grounding Metadata。
- 来源 URI。
- 来源标题。
- 引用片段或相关元数据。
- 与回答对应的引用信息。

不能只返回文本而丢失来源。

## 8.3 建议的统一调用表达

如果后续实现搜索，可以考虑让 ChatGPT 传递一个高层能力标记：

~~~json
{
  "web_search": true
}
~~~

由 Worker 根据 Provider 转换为各自原生 API 参数。

不要简单地把一套 Provider 的工具调用 JSON 原样转发给另一家。

也不要接受任意工具 URL 或任意上游请求。

搜索功能暂时不要求在本轮修复中完成。先解决 Gemini 故障和当前接口一致性。

---

# 九、访问和安全策略：遵循用户已经确认的取舍

当前 Worker：

- 不要求调用者提供身份认证。
- CORS 默认允许 `*`。
- 没有每日或每小时调用额度。
- 没有限制总模型费用。
- 设置了单次请求大小及输出上限。

这意味着任何知道 Worker 地址的人都可以调用并消耗上游模型额度。

用户此前已经了解并接受这种公开入口风险。

**本次不要擅自增加复杂认证、用户账户系统、OAuth 或多层授权流程，也不要擅自改变用户已经选择的访问策略。**

但必须确保：

1. 上游密钥始终只保存在 Cloudflare Secrets。
2. 不让调用者提交上游 API Key。
3. 固定上游域名和路径。
4. 不接受任意 URL。
5. 不接受自定义上游认证头。
6. 保留请求大小和输出上限。
7. 不记录密钥、认证头或完整对话内容。
8. CORS 不被误认为身份认证。
9. 任何新增功能都不应意外暴露上游凭据。

如果确实需要提出额外入口限制，应当说明实际风险及其影响，交由用户决定，不能自行改变当前策略。

---

# 十、暂时不要实现的功能

以下内容目前没有足够的实际需要：

| 功能 | 当前决定 |
|---|---|
| Worker 内部双模型聚合 | 不需要 |
| 自动模型分流 | 不需要 |
| 自动模型降级 | 不需要 |
| 模型回答评价与投票 | 不需要 |
| 自动第二轮互审 | 不需要 |
| 长期对话记忆 | 不需要 |
| 多 Agent 任务管理 | 不需要 |
| 流式输出 | 暂不需要 |
| 图片与多模态转译 | 暂不需要 |
| 通用工具调用代理 | 暂不需要 |
| 完整 OpenAI API 兼容 | 不需要 |
| 复杂调用历史数据库 | 不需要 |

如果将来出现明确的使用需求，再逐项增加。

---

# 十一、推荐的实际处理顺序

请按以下顺序进行，不要同时开展所有改造。

## P0：查明 Gemini 503

1. 检查当前 `src/gateway.js`。
2. 为 Gemini 上游错误增加安全诊断信息。
3. 增加单次请求超时。
4. 检查有限重试策略。
5. 部署诊断版本。
6. 重新测试 Gemini 极短请求。
7. 根据实际 Google 错误内容确定原因。

验收标准：能够明确判断失败来自服务暂时不可用、模型访问、项目配置、请求格式还是其他原因；不能仅返回一个 503。

## P1：修正文档和代码一致性

1. 增加 `.gitignore`。
2. 增加正确的 `.dev.vars.example`。
3. 修正 README 中错误的环境变量名。
4. 核对并处理未被引用的 `src/index.js`。
5. 修正 ChatGPT 使用手册的角色、接口和健康检查描述。
6. 增加基本本地检查命令。

验收标准：按照 README 从头部署和本地运行时，不会因文件缺失或变量名错误而失败；文档描述与真实接口一致。

## P2：完善接口可靠性

1. 完善错误分类。
2. 增加耗时和模型元数据。
3. 检查 Gemini 响应转换。
4. 核对请求限制和边界情况。
5. 增加必要的最小测试。

验收标准：两家 API 的成功、失败、超时和异常返回都能被调用方可靠识别。

## P3：搜索能力

1. 研究 DeepSeek Web Search 和 URL Reading。
2. 研究 Gemini Google Search Grounding。
3. 设计最小统一的搜索能力参数。
4. 分别适配两家原生接口。
5. 保留来源与引用元数据。
6. 不影响普通非搜索请求。

验收标准：明确要求搜索时，确实发生实际搜索，并能够取得引用来源；普通请求不额外触发搜索。

---

# 十二、部署与验收要求

每次修改后都应执行与改动规模相称的验证。

最低限度：

1. `node --check src/gateway.js`
2. 检查 `wrangler.jsonc`。
3. 确认 Secrets 只检查名称，不读取值。
4. 部署 Worker。
5. 获取实际部署版本 ID。
6. 调用 `GET /health`。
7. 分别调用 DeepSeek 和 Gemini。
8. 检查 HTTP 状态、耗时、模型名、输出和 Token 用量。
9. 检查错误路径，例如无效模型、无效 JSON 和超时。
10. 不把部署成功误认为模型调用成功。

## 必须完成的端到端测试

使用同一份短中文任务，同时向两个模型发送请求。

例如：

> 请分别提出三种解释某个历史现象的可能机制，每种说明核心逻辑和成立条件，不必选出唯一答案。

由调用端并发执行：

~~~javascript
const results = await Promise.allSettled([
  callWorker("gemini-4-hydrogen", messages),
  callWorker("deepseek-flash", messages)
]);
~~~

检查：

- 是否真正并发。
- 两边是否独立返回。
- 是否能正确处理单方失败。
- 返回的内容是否可供 ChatGPT 直接读取。
- 中文输出是否正常。
- 是否没有不必要的长篇输出。
- 耗时是否符合预期。

不要把这项测试变成模型能力排名。目的是验证通道和调用体验。

---

# 十三、给 Kimi 的执行要求

请先完整检查当前项目与本手册，再开始修改。

具体要求：

1. 以当前 `src/gateway.js` 和线上测试结果为事实基线。
2. 不要直接推翻现有架构。
3. 优先处理 P0 和 P1。
4. 不要擅自增加未要求的大型功能。
5. 不要更换已经确认的模型名称和 API Endpoint，除非诊断证据表明必须更换。
6. 不要读取、输出或提交任何 Secret。
7. 不要把 Gemini 的 503 解释成 Key 无效，除非获得对应证据。
8. 不要把 `/health` 200 当作两个上游模型均已可用。
9. 不要擅自增加 Worker 内部双模型聚合或自动降级。
10. 每次修改说明修改文件、原因、影响和测试结果。
11. 有证据支持时才修改，不要为了完成清单而无意义重构。
12. 如发现本手册与当前线上部署或最新源码不一致，先指出差异，再基于实际情况处理。

**最终交付应包含：**

- 修改后的代码。
- 更新后的 README 和 ChatGPT 使用手册。
- 必要的本地开发模板及 `.gitignore`。
- Gemini 故障诊断结果。
- 每项测试的真实状态和结果。
- 实际部署版本 ID。
- 尚未解决的问题清单。

不要只交付一份“代码已经修改”的说明。必须区分已经修改、已经部署、已经实测成功和仍待验证的事项。

---

# 十四、最终目标

最终希望实现的是：

**ChatGPT 在需要时可以通过一个稳定、简洁的 Worker 接口，同时调用 Gemini Flash 和 DeepSeek Flash；不需要用户手动复制问题，不需要模型之间互相管理，也不需要用户阅读它们的原始回答。**

Worker 只负责可靠转发和返回结果。

ChatGPT 负责调用判断、任务 Prompt、并行调度、结果审查和最终分析。

这是一条轻量、可选、低摩擦的外部能力调用通道，不是一个需要长期维护的复杂多 Agent 系统。