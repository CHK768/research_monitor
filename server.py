"""
产业新闻监控 — 高盛/大摩 AI 硬件观点聚合 + DeepSeek 市场影响分析
启动: python3 server.py  →  http://localhost:8765

数据源: Seeking Alpha RSS + MarketWatch RSS + DuckDuckGo 搜索
"""
import json, re, time, html, os
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.request import Request, urlopen
from urllib.parse import quote
from http.server import HTTPServer, BaseHTTPRequestHandler
import xml.etree.ElementTree as ET

PORT = 8765
DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(DIR, "news_cache.json")
CACHE_TTL = 7200  # RSS缓存2小时
SEARCH_CACHE_TTL = 86400  # 搜索结果缓存24小时

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
TOKEN_FILE = os.path.expanduser("~/.deepseek_token")

# ═══════════════ 搜索配置 ═══════════════
DDG_QUERIES = [
    # 投行/机构最新观点
    '"Goldman Sachs" AI semiconductor chip 2026',
    '"Morgan Stanley" AI semiconductor chip 2026',
    'Goldman Sachs Morgan Stanley AI hardware data center 2026',
    # 重大事件 × 产业链影响分析
    'NVIDIA Rubin architecture supply chain impact MLCC HBM',
    'NVIDIA AI GPU Blackwell Rubin analyst hardware semiconductor',
    'Broadcom ASIC AI chip market impact analysis',
    'HBM DRAM supply shortage 2026 analyst',
    'data center capex hyperscaler AI infrastructure 2026',
    'optical transceiver 1.6T AI upgrade cycle',
    # 中文源
    '英伟达 芯片 产业链 机构 分析 影响',
    'AI 硬件 半导体 研报 2026',
]

# 高盛/大摩关键词（用于打标签，不是过滤条件）
GS_KW = ["goldman sachs", "goldman's", "goldman", "高盛"]
MS_KW = ["morgan stanley", "morgan's", "大摩", "摩根士丹利", "morgan stanley's"]

AI_KW = [
    "ai ", "artificial intelligence", "nvidia", " amd ", "broadcom", " avgo ",
    "semiconductor", "chip ", "chips ", " gpu ", "hbm", "dram", "nand", "mlcc",
    "data center", "datacenter", "cloud", "server", "blackwell", "rubin", "asic",
    "optical", "transceiver", "networking", "cowos", " tsmc ", "intel",
    "micron", "sk hynix", "samsung", "accelerator", "inference", "training",
    "hyperscaler", "foundry", "capex", "lithography", "wafer",
    "光模块", "封装", "算力", "半导体", "芯片", "存储器", "英伟达", "寒武纪", "海光",
]

# ═══════════════ DuckDuckGo ═══════════════
def ddg_search(query):
    """DuckDuckGo Lite 搜索，返回 (title, url, snippet) 列表"""
    url = f"https://lite.duckduckgo.com/lite/?q={quote(query)}"
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ResearchBot/1.0)"})
        with urlopen(req, timeout=12) as r:
            html_data = r.read().decode("utf-8", errors="replace")

        # 解析 DDG Lite 结果
        results = []
        # 匹配 <a class="result-link" href="URL">Title</a>
        link_blocks = re.findall(
            r'<a[^>]*class="result-link"[^>]*href="([^"]+)"[^>]*>([^<]+)</a>',
            html_data
        )
        # 匹配 <td class="result-snippet">snippet</td>
        snippets = re.findall(
            r'class="result-snippet"[^>]*>([^<]+(?:<[^/][^>]*>[^<]*</[^>]+>)*[^<]*)</td>',
            html_data
        )
        snippets = [re.sub(r"<[^>]+>", "", s).strip() for s in snippets]

        for i, (href, title) in enumerate(link_blocks):
            snippet = snippets[i] if i < len(snippets) else ""
            results.append({
                "title": html.unescape(title.strip()),
                "link": href.strip(),
                "description": html.unescape(snippet),
            })
        return results
    except Exception as e:
        print(f"  [DDG] {str(e)[:60]}")
        return []


# ═══════════════ RSS ═══════════════
def fetch_rss(url):
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ResearchBot/1.0)"})
        with urlopen(req, timeout=12) as r:
            return r.read().decode("utf-8", errors="replace")
    except Exception:
        return None


def parse_rss(xml_data):
    if not xml_data:
        return []
    try:
        root = ET.fromstring(xml_data)
        items = []
        for it in root.findall(".//item"):
            t = html.unescape(it.findtext("title", "") or "").strip()
            l = (it.findtext("link", "") or "").strip()
            d = html.unescape(it.findtext("pubDate", "") or "").strip()
            desc_raw = html.unescape(it.findtext("description", "") or "")
            desc = re.sub(r"<[^>]+>", " ", desc_raw)
            desc = re.sub(r"\s+", " ", desc).strip()
            items.append({"title": t, "link": l, "pub_date": d, "description": desc})
        return items
    except Exception:
        return []


def bank_match(text):
    return (any(k in text for k in GS_KW), any(k in text for k in MS_KW))


def ai_match(text):
    return any(k in text for k in AI_KW)


def parse_pub_date(s):
    try:
        return parsedate_to_datetime(s)
    except Exception:
        return datetime.now()


# ═══════════════ 收集 ═══════════════
def collect_news(force=False):
    # 非强制刷新：始终从缓存读，不触发网络抓取
    if not force:
        try:
            with open(CACHE_FILE) as f:
                c = json.load(f)
            return c["news"]
        except Exception:
            return []

    # 强制刷新：网络抓取 — 先加载已有缓存，再合并新文章
    existing = []
    try:
        with open(CACHE_FILE) as f:
            c = json.load(f)
        existing = c.get("news", [])
    except Exception:
        pass

    all_news = list(existing)  # 保留已有文章（含人工总结）
    seen = set(n["link"] for n in all_news if "link" in n)
    cutoff = datetime.now() - timedelta(days=7)

    # 1. RSS
    rss_sources = [
        ("https://seekingalpha.com/feed.xml", "Seeking Alpha"),
        ("https://feeds.marketwatch.com/marketwatch/topstories/", "MarketWatch"),
        ("https://www.cnbc.com/id/19854910/device/rss/rss.html", "CNBC Tech"),
        ("https://www.cnbc.com/id/10000664/device/rss/rss.html", "CNBC Investing"),
        ("https://www.cnbc.com/id/100727362/device/rss/rss.html", "CNBC Markets"),
    ]
    for url, name in rss_sources:
        items = parse_rss(fetch_rss(url))
        for it in items:
            txt = (it["title"] + " " + it["description"]).lower()
            if not ai_match(txt): continue
            gs, ms = bank_match(txt)
            k = it["link"]
            if k in seen: continue
            seen.add(k)
            it["source_bank"] = "Goldman Sachs" if gs else ("Morgan Stanley" if ms else "机构观点")
            it["source_site"] = name
            all_news.append(it)

    # 2. DuckDuckGo 搜索
    for q in DDG_QUERIES:
        results = ddg_search(q)
        for it in results:
            txt = (it["title"] + " " + it["description"]).lower()
            if not ai_match(txt): continue
            gs, ms = bank_match(txt)
            k = it["link"]
            if k in seen: continue
            seen.add(k)
            it["source_bank"] = "Goldman Sachs" if gs else ("Morgan Stanley" if ms else "机构观点")
            it["source_site"] = "DDG搜索"
            it["pub_date"] = datetime.now().strftime("%a, %d %b %Y %H:%M:%S GMT")
            all_news.append(it)
        time.sleep(0.3)

    # 合并后按日期倒序（最新在前）
    all_news.sort(key=lambda x: x.get("pub_date", ""), reverse=True)
    # 保留所有历史（不截断到7天），网络搜到的自然都是近几天的

    try:
        with open(CACHE_FILE, "w") as f:
            json.dump({"ts": time.time(), "news": all_news}, f, ensure_ascii=False)
    except Exception:
        pass
    return all_news


# ═══════════════ DeepSeek ═══════════════
def get_token():
    t = os.environ.get("DEEPSEEK_API_KEY", "")
    if t: return t
    try:
        with open(TOKEN_FILE) as f: return f.read().strip()
    except Exception: return ""


def batch_summarize_news(news):
    """调用 DeepSeek 为每条新闻生成一句话中文总结。批量处理，结果写回缓存。"""
    token = get_token()
    if not token:
        return
    # 只看那些还没有 summary 的
    need = [n for n in news if "summary" not in n or not n.get("summary")]
    if not need:
        return

    items = [f"{i+1}. {n['title']}\n   ({n['description'][:250] if n.get('description') else ''})"
             for i, n in enumerate(need)]
    batch = "\n\n".join(items)
    prompt = f"""请为以下每条 AI 硬件/半导体产业新闻，用一句话概括其对产业链的影响。用中文，每条不超过 30 字。严格按编号输出，格式：1. xxx\n2. xxx\n\n{batch}"""

    try:
        payload = {
            "model": "deepseek-chat",
            "messages": [
                {"role": "system", "content": "你是资深半导体分析师。用最精练的中文给出每条新闻的一句话总结。只输出编号+总结，不要任何额外文字。"},
                {"role": "user", "content": prompt}],
            "max_tokens": 800, "temperature": 0.1}
        req = Request(DEEPSEEK_URL, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {token}"})
        with urlopen(req, timeout=30) as r:
            text = json.loads(r.read().decode())["choices"][0]["message"]["content"]

        # 解析回复：按 "1. " 分割
        summaries = {}
        for line in text.strip().split("\n"):
            match = re.match(r"(\d+)\.\s*(.+)", line.strip())
            if match:
                idx = int(match.group(1)) - 1
                if 0 <= idx < len(need):
                    summaries[idx] = match.group(2).strip()

        # 写回 news 对象
        for i, s in summaries.items():
            need[i]["summary"] = s

        # 更新缓存
        try:
            with open(CACHE_FILE, "r") as f:
                cache = json.load(f)
            cache["news"] = news
            with open(CACHE_FILE, "w") as f:
                json.dump(cache, f, ensure_ascii=False)
        except Exception:
            pass

        print(f"  [Summarize] 完成 {len(summaries)}/{len(need)} 条")
    except Exception as e:
        print(f"  [Summarize] 失败: {e}")


def ask_deepseek(news):
    token = get_token()
    if not token:
        return "⚠️ 请先配置 DeepSeek Token: echo 'sk-xxx' > ~/.deepseek_token"
    if not news:
        return "近7天没有找到高盛/大摩关于AI硬件的新观点。请稍后再试。"

    lines = [f"{i+1}. [{n['source_bank']}] {n['title']}"
             + (f"\n   {n['description'][:200]}" if n.get("description") else "")
             for i, n in enumerate(news[:20])]

    prompt = f"""你是A股资深分析师。以下是近几天国际市场上关于AI硬件/半导体产业链的最新重要观点和分析：

{chr(10).join(lines)}

请用中文简要分析对A股相关板块的潜在影响（500字内），包含:
## 核心观点
## 对细分板块影响（AI芯片/光模块/封装PCB/存储器/被动元件）
## 量化打分(1-10分)
## 操作建议"""

    try:
        payload = {
            "model": "deepseek-chat",
            "messages": [
                {"role": "system", "content": "你是A股分析师，擅长解读外资投行观点对A股的影响。用简洁专业的中文回答。"},
                {"role": "user", "content": prompt}],
            "max_tokens": 1200, "temperature": 0.3}
        req = Request(DEEPSEEK_URL, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {token}"})
        with urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())["choices"][0]["message"]["content"]
    except Exception as e:
        return f"⚠️ DeepSeek 调用失败: {e}"


# ═══════════════ HTTP ═══════════════
HTML_PATH = os.path.join(DIR, "index.html")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        routes = {
            "/": self._html,
            "/api/news": lambda: self._json(collect_news()),
            "/api/refresh": lambda: self._json(collect_news(force=True)),
            "/api/analysis": self._analysis,
            "/api/summarize": self._summarize,
        }
        if self.path in routes:
            routes[self.path]()
        else:
            self.send_error(404)

    def _html(self):
        try:
            with open(HTML_PATH) as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(content.encode())
        except Exception:
            self.send_error(500)

    def _json(self, news):
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(
            {"count": len(news), "news": news, "updated": datetime.now().isoformat()},
            ensure_ascii=False).encode())

    def _analysis(self):
        news = collect_news()
        a = ask_deepseek(news)
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(
            {"analysis": a, "news_count": len(news),
             "updated": datetime.now().isoformat()},
            ensure_ascii=False).encode())

    def _summarize(self):
        news = collect_news()
        batch_summarize_news(news)
        self._json(news)

    def log_message(self, fmt, *args):
        pass


def main():
    import socket
    print(f"\n📡 产业新闻监控  http://localhost:{PORT}")
    print(f"   数据源: Seeking Alpha + MarketWatch + CNBC")
    print(f"   DeepSeek: {'已配置' if get_token() else '未配置'}\n")

    # 启动时自动刷新一次（RSS抓取新文章）
    print("[Startup] 自动刷新新闻...")
    try:
        collect_news(force=True)
    except Exception as e:
        print(f"[Startup] 刷新失败（不影响启动）: {e}")

    server = HTTPServer(("0.0.0.0", PORT), Handler)
    server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.serve_forever()


if __name__ == "__main__":
    main()
