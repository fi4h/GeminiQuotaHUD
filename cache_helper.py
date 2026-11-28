"""
GeminiQuotaHUD - 缓存查看与直达助手
负责安全统计 Antigravity IDE 本地缓存占用，并提供安全打开目录功能 (坚决不做自动删除)
"""

import os
from pathlib import Path
from typing import Dict, List


def get_cache_directories() -> List[Path]:
    """获取本机 Antigravity 相关的主缓存目录路径"""
    home = Path.home()
    appdata = os.getenv("APPDATA")
    
    candidates = [
        home / ".gemini" / "antigravity" / "cache",
        home / ".gemini" / "antigravity",
    ]
    
    if appdata:
        candidates.extend([
            Path(appdata) / "Antigravity IDE" / "Cache",
            Path(appdata) / "Antigravity IDE" / "Code Cache",
        ])
        
    return [p for p in candidates if p.exists()]


def calculate_dir_size(path: Path) -> int:
    """计算单个目录的字节大小 (递归)"""
    total = 0
    try:
        for entry in path.rglob("*"):
            if entry.is_file():
                try:
                    total += entry.stat().st_size
                except (OSError, PermissionError):
                    continue
    except (OSError, PermissionError):
        pass
    return total


def format_size(bytes_size: int) -> str:
    """人性化格式化文件大小"""
    if bytes_size < 1024:
        return f"{bytes_size} B"
    elif bytes_size < 1024 * 1024:
        return f"{bytes_size / 1024:.1f} KB"
    elif bytes_size < 1024 * 1024 * 1024:
        return f"{bytes_size / (1024 * 1024):.1f} MB"
    else:
        return f"{bytes_size / (1024 * 1024 * 1024):.2f} GB"


def get_cache_summary() -> Dict:
    """获取所有缓存目录的大小总览"""
    home = Path.home()
    primary_cache = home / ".gemini" / "antigravity" / "cache"
    if not primary_cache.exists():
        primary_cache = home / ".gemini" / "antigravity"

    total_bytes = 0
    dirs = get_cache_directories()
    for d in dirs:
        total_bytes += calculate_dir_size(d)

    return {
        "primary_dir": str(primary_cache),
        "total_bytes": total_bytes,
        "size_str": format_size(total_bytes),
        "dir_count": len(dirs)
    }


def open_cache_folder(target_dir: str = None):
    """通过系统资源管理器打开缓存目录 (安全直达，绝不自动删除)"""
    home = Path.home()
    path_to_open = target_dir or str(home / ".gemini" / "antigravity" / "cache")
    if not os.path.exists(path_to_open):
        path_to_open = str(home / ".gemini" / "antigravity")
        
    if os.path.exists(path_to_open):
        try:
            os.startfile(path_to_open)
            print(f"[CacheHelper] 已在文件资源管理器中打开: {path_to_open}")
            return True
        except Exception as e:
            print(f"[CacheHelper] 打开目录失败: {e}")
            return False
    return False


if __name__ == "__main__":
    summary = get_cache_summary()
    print("缓存总览:", summary)
