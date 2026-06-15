# 产业新闻监控 — AI 硬件/半导体产业链

高盛/大摩 AI 硬件观点聚合 + DeepSeek 市场影响分析。

**数据源**: Seeking Alpha RSS + MarketWatch RSS + CNBC + DuckDuckGo 搜索

## 启动

```bash
bash start.sh
# 或
python3 server.py
```

浏览器打开: **http://localhost:8765**

## API

| 端点 | 说明 |
|------|------|
| `GET /` | 监控面板页面 |
| `GET /api/news` | 获取新闻列表 (JSON) |
| `GET /api/refresh` | 强制刷新抓取 |
| `GET /api/analysis` | DeepSeek AI 分析 |
| `GET /api/summarize` | DeepSeek 批量生成一句话总结 |

## 配置

DeepSeek AI 分析需要 Token:

```bash
echo 'sk-xxx' > ~/.deepseek_token
# 或设置环境变量
export DEEPSEEK_API_KEY=sk-xxx
```

## 技术栈

- Python 3 (标准库，无第三方依赖)
- DuckDuckGo Lite 搜索
- DeepSeek API (可选)
