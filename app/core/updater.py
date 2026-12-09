"""检查更新：查 GitHub 最新 release；支持下载安装包并校验 SHA-256。

仓库还没建好之前，请求会 404 —— 这种情况按“暂无更新源”处理，
不弹窗、不打扰，只在日志里留一行。

下载只做“取回 + 校验 + 落盘”，不会替用户运行安装器：
没有校验文件就拒绝下载，校验不过就删掉，绝不把来路不明的 exe 交给用户。
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request

from . import diag

REPO = "Escanorrepo/LumiBatt"
API = "https://api.github.com/repos/{repo}/releases/latest"
TIMEOUT = 6
CHUNK = 64 * 1024


def _tag_tuple(tag):
    """'v1.6.9' / '1.6.9' → (1, 6, 9)；位数不够补 0，非数字段当 0。"""
    parts = []
    for chunk in str(tag or "").lstrip("vV").split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def release_info(current, repo=REPO, timeout=TIMEOUT):
    """返回 release 字典：newer/tag/url/notes/assets；失败时 tag 为 None。"""
    url = API.format(repo=repo)
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "LumiBatt-update-check",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError,
            ValueError) as exc:
        diag.note("updater.check", "检查更新失败（仓库可能还没发布）", exc)
        return {"newer": False, "tag": None, "url": None, "notes": "",
                "assets": []}
    if not isinstance(data, dict):
        return {"newer": False, "tag": None, "url": None, "notes": "",
                "assets": []}
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return {"newer": False, "tag": None, "url": None, "notes": "",
                "assets": []}
    assets = []
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        assets.append({
            "name": str(item.get("name") or ""),
            "url": str(item.get("browser_download_url") or ""),
            "size": int(item.get("size") or 0),
            "digest": str(item.get("digest") or ""),
        })
    return {
        "newer": _tag_tuple(tag) > _tag_tuple(current),
        "tag": tag,
        "url": data.get("html_url"),
        "notes": str(data.get("body") or ""),
        "assets": assets,
    }


def latest(current, repo=REPO, timeout=TIMEOUT):
    """兼容旧调用：返回 (是否有新版, 最新版本号, 发布页)。"""
    info = release_info(current, repo, timeout)
    return info["newer"], info["tag"], info["url"]


def _read_text(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={
        "User-Agent": "LumiBatt-updater",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _checksum_from_assets(assets, filename, timeout=TIMEOUT):
    """安装包的预期 SHA-256：优先 GitHub 自带的 digest，其次校验文件。

    拿不到就返回 None；调用方必须拒绝下载，不能“先跑再说”。
    """
    for a in assets:
        digest = str(a.get("digest") or "")
        if digest.lower().startswith("sha256:"):
            return digest.split(":", 1)[1].strip().lower()
    sums = next((a for a in assets
                 if "sha256" in a["name"].lower()
                 or "checksum" in a["name"].lower()), None)
    if sums is None or not sums.get("url"):
        return None
    try:
        text = _read_text(sums["url"], timeout)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    for line in text.splitlines():
        bits = line.strip().split()
        if len(bits) >= 2 and bits[-1].lstrip("*") == filename:
            return bits[0].lower()
    return None


def download_release(info, dest_dir, timeout=60, progress=None, cancel=None):
    """下载匹配的安装包并校验；成功返回 {path, sha256, tag}。

    没有安装包或没有 SHA-256 时抛 ValueError —— 由界面转成“暂时不能更新”。
    progress(done, total) 用于更新窗口的进度条；cancel 是 threading.Event。
    """
    assets = info.get("assets") or []
    installer = next((a for a in assets
                      if a["name"].lower().endswith(".exe")
                      and "setup" in a["name"].lower()), None)
    if installer is None or not installer.get("url"):
        raise ValueError("发布页里没有 Setup 安装包")
    expected = _checksum_from_assets(assets, installer["name"], timeout)
    if not expected:
        raise ValueError("发布页没有 SHA-256 校验文件，拒绝下载")

    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(installer["name"]))
    tmp = dest + ".part"
    total = int(installer.get("size") or 0)
    digest = hashlib.sha256()
    done = 0
    try:
        req = urllib.request.Request(installer["url"], headers={
            "User-Agent": "LumiBatt-updater",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp, \
                open(tmp, "wb") as fp:
            while True:
                if cancel is not None and cancel.is_set():
                    raise ValueError("下载已取消")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                fp.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress is not None:
                    try:
                        progress(done, total or done)
                    except Exception:
                        pass
        if total and os.path.getsize(tmp) != total:
            raise ValueError("安装包大小不符，已丢弃下载文件")
        actual = digest.hexdigest()
        if actual.lower() != expected.lower():
            raise ValueError("SHA-256 校验不通过，已丢弃下载文件")
        os.replace(tmp, dest)
        return {"path": dest, "sha256": actual, "tag": info.get("tag") or ""}
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as exc:
                diag.note("updater.cleanup", "清理未完成的更新包失败", exc)


def run_installer(path):
    """静默拉起 Inno Setup；安装程序会 taskkill 旧实例，安装完自动重启。"""
    import subprocess

    if not path or not os.path.exists(path):
        return False
    try:
        flags = 0
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            [path, "/SILENT", "/NORESTART"],
            close_fds=True,
            creationflags=flags,
        )
        return True
    except Exception as exc:
        diag.note("updater.install", "启动安装包失败", exc)
        return False


def human_size(num):
    num = int(num or 0)
    if num >= 1024 * 1024:
        return f"{num / 1024 / 1024:.1f} MB"
    if num >= 1024:
        return f"{num / 1024:.0f} KB"
    return f"{num} B"


def open_release(url):
    """旧入口保留：只给发布页，不下载。"""
    return url
