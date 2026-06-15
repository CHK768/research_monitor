#!/bin/bash
# 产业新闻监控 — 启动脚本
# 双击 .command 文件或在终端执行此脚本

cd "$(dirname "$0")"

# 检查是否已在运行
if lsof -ti:8765 > /dev/null 2>&1; then
    echo "⚠️ 端口 8765 已占用，正在重启..."
    lsof -ti:8765 | xargs kill -9 2>/dev/null
    sleep 1
fi

# 启动服务
python3 server.py &
sleep 2

echo "✅ 产业新闻监控已启动"
echo "   浏览器打开: http://localhost:8765"
echo ""
echo "   停止服务:   kill \$(lsof -ti:8765)"
echo "   查看日志:   (无日志，直接看浏览器)"
