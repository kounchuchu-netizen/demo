# Cloudflare LLM Gateway 优化交接手册（交给 Kimi）

更新日期：2026-12-04

## 目标与产品约束

用户要的是给 ChatGPT 增加 Gemini 与 DeepSeek API 作为可选的内部思考工具，不是向用户展示多模型辩论。ChatGPT 可在开放探索、补遗漏、生成竞争解释等任务中调用；简单任务可不调用。两个模型的输出可参考、核验或忽略，最终判断仍由 ChatGPT 负责。

保持调用简单，避免为了“多模型协作”而重复传送长上下文或连续多轮请求。不要静默切换模型，除非用户明确选择自动降级策略。

## 项目与线上状态

- 项目目录：C:\Users\SoSer\Desktop\lit\cloudflare-model-gateway
- Worker：llm-chat-gateway
- 线上地址：https://llm-chat-gateway.kounchuchu.workers.dev
- Worker 入口：wrangler.jsonc 指向 src/gateway.js
- 主要文件：src/gateway.js、src/index.js、wrangler.jsonc、package.json
- 最近已知部署版本：55a31c7b-6271-4d5b-abc2-27328718620f
- Secrets 名称：GEMINI_API_KEY、DEEPSEEK_API_KEY。绝不读取、打印或写入其值。

## 当前实现

- GET /health 返回可用模型名。
- POST /v1/chat/completions 接收 OpenAI 风格的 messages。
- Gemini 请求直接发往 Google Gemini Developer API：generativelanguage.googleapis.com/v1beta/models/{model}:generateContent。
- DeepSeek 请求发往 api.deepseek.com/chat/completions。
- 默认模型名：Gemini gemini-4-hydrogen；DeepSeek deepseek-flash。
- 请求体默认上限 32 KiB；输出 token 默认上限 8192。
- 不支持 stream=true。
- Gemini 转换目前主要支持文本消息；工具调用和多模态输入不应视为已完整支持。
- Gemini 5xx 或网络异常最多尝试 3 次（初次请求加两次重试），等待约 1 秒、2 秒并加随机抖动；DeepSeek 单次请求。
- 最终上游错误会保留 upstream_status，但会丢弃 Google 错误正文。
- Worker 当前没有入站认证，CORS 为 *。这是已知的公开入口行为；用户此前接受其滥用风险。不要把任何 Key 写入客户端或文档。

## 已知事实与未验证事项

- gemini-4-hydrogen 是 Google AI Studio 文档列出的有效模型代码，并列为 Gemini API 可用模型；不要把它当成明显拼写错误。
- Gemini 最小文本请求已返回 upstream_status 503。Worker 对外表现为 502 是网关的错误映射。
- 原请求内容很短，只有一条用户消息，max_tokens 为 8；大负载不符合这次症状。
- Worker 直接请求 Google 官方 Gemini API，不经过第三方聚合中转。
- DeepSeek 的最小请求此前返回 200。
- 重试改动部署前 node --check 通过，Cloudflare 部署命令成功。
- 重试改动部署后没有完成端到端模型请求或 health 检查。不要声称重试已被实测成功。

## 建议优化顺序

### 1. 先补足低风险诊断

对 Gemini 错误仅回传经筛选的字段：HTTP 状态、Google error.status、Google error.message、Retry-After（若存在）、安全的上游 request ID（若存在）和本地尝试次数。不要记录 API Key、Authorization、完整请求体或用户原文。先确认错误结构后再决定是否改模型或项目设置。

### 2. 检查重试策略

当前 3 次有限重试是为短暂 5xx/网络异常准备的。可评估是否尊重 Retry-After，并为每次尝试设置合理超时。保持有限次数、指数退避和抖动；避免无间隔循环。网络中断时上游是否已完成生成可能不确定，重试可能产生重复调用。

### 3. 只有用户明确选择后再做模型降级

可提供配置式 fallback（例如 Gemini 失败后改走已配置的 DeepSeek），但应在响应中明确标出实际使用的模型，并让调用者能关闭 fallback。自动切换会改变调用语义，不能悄悄启用。

### 4. 按用户实际需要扩展协议

目前重点是简洁的文本 Chat Completions 兼容层。只有确认使用场景后再增加流式、图片、工具调用或长上下文转译，避免把范围扩成通用代理。

## 建议验收步骤

1. 检查 src/gateway.js 与 wrangler.jsonc，确认线上模型名、Secrets 名称、部署版本一致。
2. 运行 node --check src/gateway.js。
3. 请求 GET /health，确认 HTTP 200 和模型列表。
4. 各发送一条极短的 Gemini、DeepSeek 请求；记录 HTTP 状态、耗时、尝试次数、最终模型和筛选后的上游错误字段。不要打印 Secrets。
5. 若 Gemini 仍是 503，保留 Google 返回的错误详情，等待后重试；除非证据指出模型或项目访问问题，不要先改 endpoint。

## 部署提示

此前 npm run deploy 因本地未安装 wrangler 失败；npm exec -- wrangler deploy 成功并发布到上述 Worker。Cloudflare Wrangler 已完成登录。若凭证过期，先通过 wrangler 的登录流程恢复授权；部署后核对版本 ID。Secret 列表只查看名称，不要读取 Secret 值。
