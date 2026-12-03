# Cloudflare Model Gateway

一个轻量聊天接口，通过 model 选择 DeepSeek 或 Gemini。两个模型密钥都保存在 Cloudflare Worker Secrets 中，不由调用方提交。

## 接口

- 健康检查：GET /health
- 对话请求：POST /v1/chat/completions
- 请求体只接受 messages、model 和 max_tokens。model 可选 deepseek-flash 或 gemini-4-hydrogen；上游地址和密钥名固定在 Worker 代码中，调用方不能传入 URL 或认证头。
- 仅支持 system、user、assistant 三种角色和纯文本内容，不接受任意 URL、自定义上游认证头、工具调用或流式输出。
- Gemini 的原生响应会转换为 Chat Completions 响应格式，方便复用同一种客户端请求格式。

示例请求：

~~~json
{
  "model": "deepseek-flash",
  "messages": [
    { "role": "user", "content": "你好，请简要介绍你自己。" }
  ]
}
~~~

将 model 改为 gemini-4-hydrogen 即可选择 Gemini。

PowerShell 调用示例：

~~~powershell
$body = @{
  model = "deepseek-flash"
  messages = @(
    @{ role = "user"; content = "你好，请简要介绍你自己。" }
  )
} | ConvertTo-Json -Depth 10

Invoke-RestMethod -Method Post -Uri "https://<你的Worker域名>/v1/chat/completions" -ContentType "application/json" -Body $body
~~~

## 部署

在此目录执行：

~~~powershell
npm install
npx wrangler login
npx wrangler deploy
npx wrangler secret put DEEPSEEK_API_KEY
npx wrangler secret put GEMINI_API_KEY
~~~

两条 secret 命令都会提示输入密钥。只在 Cloudflare 的 Secret 输入提示中粘贴对应密钥，不要放进源码、Wrangler 配置或命令历史。初次部署到设置两个 Secret 之间，Worker 会对未配置的模型返回 503；每次设置 Secret 后 Wrangler 会发布新版本。

本次使用你指定的 DeepSeek 和 Gemini 密钥。若之后轮换，只需重新运行对应的 secret 命令。

本地开发时，可将 .dev.vars.example 复制为 .dev.vars，在本机填入测试用 MODEL_API_KEY，然后运行 npx wrangler dev。真实密钥不会被提交到 Git。

## 用量与访问

按你的要求，Worker 不设置每小时或每日额度，也不要求调用者认证。它仍保留单次请求体 32 KiB、消息长度和默认 8,192 输出 token 的技术上限；可以在 wrangler.jsonc 调整 MAX_BODY_BYTES 和 MAX_OUTPUT_TOKENS。

Worker 地址公开后，任何知道地址的人都可以调用并消耗对应模型账户。CORS 设置不是认证。

## 模型和密钥

- deepseek-flash 使用 DEEPSEEK_API_KEY，并调用 DeepSeek Chat Completions。
- gemini-4-hydrogen 使用 GEMINI_API_KEY，并调用 Gemini 原生 generateContent 接口；Gemini 密钥通过 x-goog-api-key 请求头发送。
- 可在 wrangler.jsonc 中调整 DEEPSEEK_MODEL、GEMINI_MODEL 和输出上限。只有被配置的两个模型名会被接受。

允许的浏览器来源由 ALLOWED_ORIGIN 控制，默认是 *。限制这个值只会控制浏览器是否能读取响应，不会阻止非浏览器客户端请求。
