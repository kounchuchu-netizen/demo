# Cloudflare LLM Gateway 使用手册（交给 ChatGPT）

更新日期：2026-12-04

## 这是什么

这是一个部署在 Cloudflare Workers 的 OpenAI Chat Completions 风格入口，供 ChatGPT 在需要额外视角时调用 Gemini 或 DeepSeek。模型输出是辅助材料：可以参考、继续核验或忽略；最终分析由 ChatGPT 负责。简单确定的问题通常不需要调用。

## 地址与模型

- Worker：https://llm-chat-gateway.kounchuchu.workers.dev
- 健康检查：GET https://llm-chat-gateway.kounchuchu.workers.dev/health
- 对话接口：POST https://llm-chat-gateway.kounchuchu.workers.dev/v1/chat/completions
- Gemini 模型：gemini-4-hydrogen
- DeepSeek 模型：deepseek-flash

模型名由 Worker 环境变量配置。/health 只返回 {"ok":true}，只能说明 Worker 入口可访问，不能证明任一上游模型可用，也不返回模型列表。

## 最小请求

请求头：

    Content-Type: application/json

请求体：

    {
      "model": "gemini-4-hydrogen",
      "messages": [
        {"role": "user", "content": "Reply with exactly: OK"}
      ],
      "max_tokens": 8
    }

把 model 改成 deepseek-flash 可调用 DeepSeek。messages 只接受 system、user、assistant 三种角色和纯文本 content，不接受 developer 角色。

PowerShell 示例：

    $payload = @{
      model = 'gemini-4-hydrogen'
      messages = @(@{ role = 'user'; content = 'Reply with exactly: OK' })
      max_tokens = 8
    } | ConvertTo-Json -Compress

    try { Invoke-RestMethod -Method Post -Uri 'https://llm-chat-gateway.kounchuchu.workers.dev/v1/chat/completions' -ContentType 'application/json' -Body $payload } catch { $_.ErrorDetails.Message }

## 当前限制与错误处理

- 不支持 stream=true、工具调用、模型搜索配置或多模态输入；不支持的字段会返回 400。
- 请求体上限默认 32 KiB，输出 token 上限默认 8192，Worker 会对请求的 max_tokens 限幅。
- Gemini 适配目前以文本消息为主；不要假设图片、工具调用或其他多模态结构已被完整转译。
- 单次上游请求默认超时 25 秒，总预算默认 60 秒。最终超时返回 504，upstream_code 为 TIMEOUT。
- Gemini 仅对 408、429、500、502、503、504 和暂时性网络异常最多尝试 3 次，采用指数退避和随机抖动；DeepSeek 不重试。Retry-After 过长或总预算不足时不会立即重试。若 429 明确表示每日额度已经耗尽，则第一次即返回，不再重试。
- 上游拒绝请求时，错误体可能包含 provider、upstream_status、upstream_code、经过脱敏和长度限制的 upstream_message、retry_after、attempts 及耗时。应结合这些字段判断原因，不要仅凭 503 推断密钥无效或模型下线。
- 不会因 Gemini 失败而自动改调 DeepSeek，也不会在 Worker 内合并两个模型的结果。
- 已确认的调用策略是“双通道，失败时单用”：一侧失败时，ChatGPT 可以仅用另一侧的结果继续，但应明确说明哪一侧不可用及原因；不得把单模型结果表述成双模型共识，也不得把 DeepSeek 结果冒充为 Gemini 结果。

## 安全与密钥

Worker 的上游凭据只配置在 Cloudflare Secrets 中，名称为 GEMINI_API_KEY 和 DEEPSEEK_API_KEY。请求方不需要、也不应提供或保存这些密钥。

当前 Worker 没有入站身份验证，CORS 允许任意来源；把它视为公开入口。不要在客户端代码、提示词、仓库或日志中写入密钥。

## 当前验收状态（2026-12-04）

- 当前诊断版本已部署，实际版本 ID：8df767fd-9f33-4be6-bac7-cc211ab954d1。
- 本地语法检查、Wrangler 部署预检和 8 项模拟测试通过；模拟测试覆盖重试、非重试错误、日额度不重试、超时、脱敏和 DeepSeek 非思考模式。
- GET /health 实测 200，仅证明 Worker 入口可用。
- 最小并发请求中，DeepSeek 返回 200 和 OK；Gemini 返回 200，但 max_tokens=8 时 finish_reason 为 length、正文为空，因此不能把这轮记为 Gemini 文本输出成功。
- 中文并发验收中，DeepSeek 返回 200 和正常中文结果；Gemini 返回 Worker 502、上游 429 RESOURCE_EXHAUSTED。上游正文明确表示 gemini-4-hydrogen 免费层每日 20 次请求额度已用尽，并给出重试时间。
- 日额度不重试版本部署后，线上复核到相同日额度错误时 attempts 为 1，上游耗时约 113 ms，确认没有继续重试。
- 当前 429 的额度原因已确认，但它不能证明此前 503 也由额度导致。Gemini 在充足输出预算下的正常中文文本验收仍待额度恢复后完成。
- 两个模型请求由调用端通过 Promise.allSettled 并发执行；实测总耗时小于两边耗时之和，Gemini 失败未影响 DeepSeek 返回。
- 无效模型和无效 JSON 均实测返回 400；上游超时已通过模拟测试，未伪装成线上超时实测。
- Secrets 名称 DEEPSEEK_API_KEY 和 GEMINI_API_KEY 已确认存在，未读取或记录密钥值。
