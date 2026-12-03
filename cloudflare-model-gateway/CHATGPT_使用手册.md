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

模型名由 Worker 环境变量配置；若线上 health 内容不同，以线上配置为准。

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

把 model 改成 deepseek-flash 可调用 DeepSeek。messages 使用常见的 system、developer、user、assistant 角色。

PowerShell 示例：

    $payload = @{
      model = 'gemini-4-hydrogen'
      messages = @(@{ role = 'user'; content = 'Reply with exactly: OK' })
      max_tokens = 8
    } | ConvertTo-Json -Compress

    try { Invoke-RestMethod -Method Post -Uri 'https://llm-chat-gateway.kounchuchu.workers.dev/v1/chat/completions' -ContentType 'application/json' -Body $payload } catch { $_.ErrorDetails.Message }

## 当前限制与错误处理

- 不支持 stream=true；此时会返回 400。
- 请求体上限默认 32 KiB，输出 token 上限默认 8192，Worker 会对请求的 max_tokens 限幅。
- Gemini 适配目前以文本消息为主；不要假设图片、工具调用或其他多模态结构已被完整转译。
- Gemini 5xx 或网络异常最多尝试 3 次，采用约 1 秒、2 秒的递增等待并加入随机抖动；DeepSeek 不重试。
- 如果最终错误带 upstream_status: 503，表示重试后上游仍返回 503。稍后重试，或明确把 model 改为 deepseek-flash。
- 当前 Worker 只回传上游状态码，没有完整回传 Google 错误正文；不要据此推断具体的项目权限或服务故障原因。

## 安全与密钥

Worker 的上游凭据只配置在 Cloudflare Secrets 中，名称为 GEMINI_API_KEY 和 DEEPSEEK_API_KEY。请求方不需要、也不应提供或保存这些密钥。

当前 Worker 没有入站身份验证，CORS 允许任意来源；把它视为公开入口。不要在客户端代码、提示词、仓库或日志中写入密钥。

## 当前验收状态

- Cloudflare 部署成功；已记录版本 ID：55a31c7b-6271-4d5b-abc2-27328718620f。
- 部署前 JavaScript 语法检查通过。
- DeepSeek 的最小请求曾返回 200。
- Gemini 的最小请求曾得到 Worker 502，附 upstream_status: 503。
- 有限重试版本部署后尚未完成新的端到端模型请求验证；不要把这次重试验证描述成成功。
- Secrets 名称已确认配置，密钥值未放入本手册。
