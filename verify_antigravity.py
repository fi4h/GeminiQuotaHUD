"""
GeminiQuotaHUD - 阶段 1 验证脚本 1
Antigravity IDE 本地配额动态探测与 RPC 查询
"""

import os
import sys
import json
import psutil
import httpx
from datetime import datetime, timezone
from pathlib import Path


def desensitize_token(token: str) -> str:
    """对敏感 Token 进行脱敏处理"""
    if not token:
        return "None"
    if len(token) <= 8:
        return "****"
    return f"{token[:4]}****{token[-4:]}"


def find_antigravity_ls_info():
    """
    通过 psutil 扫描本机运行的 Antigravity 进程，
    动态定位 Language Server / agy hub 的端口和 CSRF Token。
    """
    home = Path.home()
    gemini_base = home / ".gemini"
    
    # 策略 1: 扫描正在运行的 agy.exe 或 language_server.exe
    ls_candidates = []
    
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            name = (proc.info['name'] or '').lower()
            cmdline = proc.info['cmdline'] or []
            cmd_str = ' '.join(cmdline).lower()
            
            if 'agy' in name or 'language_server' in name or 'agy.exe' in cmd_str:
                ls_candidates.append((proc, name, cmdline))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # 遍历候选进程解析端口与配置
    for proc, name, cmdline in ls_candidates:
        pid = proc.pid
        hub_port = None
        app_data_dir = "antigravity"
        token = None
        http_port = None
        https_port = None
        
        for arg in cmdline:
            if arg.startswith("--hub-port="):
                hub_port = arg.split("=")[1]
            elif arg.startswith("--app_data_dir="):
                app_data_dir = arg.split("=")[1]
            elif arg.startswith("--csrf_token="):
                token = arg.split("=")[1]
            elif arg.startswith("--http_server_port="):
                http_port = int(arg.split("=")[1])
            elif arg.startswith("--https_server_port="):
                https_port = int(arg.split("=")[1])

        # 若是 agy --hub，从 daemon/hub_<port>.json 获取精确配置
        if hub_port:
            daemon_json = gemini_base / app_data_dir / "daemon" / f"hub_{hub_port}.json"
            if daemon_json.exists():
                try:
                    with open(daemon_json, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        return {
                            "pid": data.get("pid", pid),
                            "http_port": data.get("httpPort"),
                            "https_port": data.get("httpsPort"),
                            "csrf_token": data.get("csrfToken"),
                            "version": data.get("lsVersion", "unknown"),
                            "source": f"daemon json (hub_{hub_port}.json)"
                        }
                except Exception as e:
                    pass

        # 若直接在命令行携带了 token 与端口
        if token and (http_port or https_port):
            return {
                "pid": pid,
                "http_port": http_port or https_port,
                "https_port": https_port,
                "csrf_token": token,
                "version": "standalone",
                "source": "process cmdline"
            }

    # 策略 2: 兜底从 ~/.gemini/antigravity/daemon 目录下寻找活跃的 hub_*.json
    daemon_dir = gemini_base / "antigravity" / "daemon"
    if daemon_dir.exists():
        for json_file in daemon_dir.glob("hub_*.json"):
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    target_pid = data.get("pid")
                    if target_pid and psutil.pid_exists(target_pid):
                        return {
                            "pid": target_pid,
                            "http_port": data.get("httpPort"),
                            "https_port": data.get("httpsPort"),
                            "csrf_token": data.get("csrfToken"),
                            "version": data.get("lsVersion", "unknown"),
                            "source": f"active daemon file ({json_file.name})"
                        }
            except Exception:
                continue

    return None


def fetch_antigravity_quota(http_port: int, csrf_token: str):
    """
    通过 HTTP POST 向 127.0.0.1 发送只读 Connect-RPC 查询
    """
    url = f"http://127.0.0.1:{http_port}/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "X-Codeium-Csrf-Token": csrf_token,
    }
    
    # 强制 trust_env=False 忽略任何代理环境变量，纯本地通信直连
    with httpx.Client(trust_env=False, timeout=5.0) as client:
        response = client.post(url, headers=headers, json={})
        response.raise_for_status()
        return response.json()


def parse_and_display_quota(quota_data: dict, info: dict):
    """解析并友好展示配额模型池信息"""
    print("=" * 65)
    print("  GeminiQuotaHUD - Antigravity IDE 本地配额实测验证")
    print("=" * 65)
    print(f"进程状态 : 运行中 (PID: {info['pid']})")
    print(f"数据来源 : {info['source']}")
    print(f"本地端口 : {info['http_port']}")
    print(f"认证凭据 : {desensitize_token(info['csrf_token'])}")
    print("-" * 65)

    groups = quota_data.get("response", {}).get("groups", [])
    if not groups:
        print("未获取到模型配额组数据。")
        return

    now = datetime.now(timezone.utc)

    for group in groups:
        display_name = group.get("displayName", "未知模型组")
        desc = group.get("description", "")
        print(f"\n📦 【{display_name}】")
        if desc:
            print(f"   说明: {desc}")

        buckets = group.get("buckets", [])
        for b in buckets:
            bucket_name = b.get("displayName", b.get("bucketId", "未知额度池"))
            window = b.get("window", "")
            fraction = b.get("remainingFraction", 0.0)
            percent = fraction * 100
            reset_time_str = b.get("resetTime")

            # 倒计时计算
            reset_info = "未知"
            if reset_time_str:
                try:
                    reset_dt = datetime.fromisoformat(reset_time_str.replace("Z", "+00:00"))
                    diff = reset_dt - now
                    total_seconds = int(diff.total_seconds())
                    if total_seconds > 0:
                        days = total_seconds // 86400
                        hours = (total_seconds % 86400) // 3600
                        mins = (total_seconds % 3600) // 60
                        if days > 0:
                            reset_info = f"剩余 {days}天 {hours}小时刷新 ({reset_time_str})"
                        else:
                            reset_info = f"剩余 {hours}小时 {mins}分钟刷新 ({reset_time_str})"
                    else:
                        reset_info = "即将刷新"
                except Exception:
                    reset_info = reset_time_str

            # 进度条渲染
            bar_len = 20
            filled_len = int(bar_len * fraction)
            bar = "█" * filled_len + "░" * (bar_len - filled_len)

            print(f"   - {bucket_name} ({window}):")
            print(f"     剩余: [{bar}] {percent:6.2f}%")
            print(f"     重置: {reset_info}")

    print("\n" + "=" * 65)
    print("✅ 验证成功：成功获取并解析 Antigravity IDE 真实配额数据！")
    print("=" * 65)


def main():
    print("正在扫描本机 Antigravity Language Server / agy hub 进程...")
    info = find_antigravity_ls_info()
    
    if not info:
        print("-" * 60)
        print("💡 [提示] IDE 未运行 (未在进程中检测到 Antigravity Language Server)")
        print("请先启动 Antigravity IDE，然后再运行此脚本。")
        print("-" * 60)
        sys.exit(0)
        
    print(f"找到活跃进程! 本地端口: {info['http_port']}, 凭据: {desensitize_token(info['csrf_token'])}")
    print("正在向 127.0.0.1 发送只读 Connect-RPC 查询...")
    
    try:
        data = fetch_antigravity_quota(info['http_port'], info['csrf_token'])
        parse_and_display_quota(data, info)
    except httpx.HTTPStatusError as e:
        print(f"❌ HTTP 错误: {e.response.status_code} - {e.response.text}")
    except Exception as e:
        print(f"❌ 请求失败: {e}")


if __name__ == "__main__":
    main()
