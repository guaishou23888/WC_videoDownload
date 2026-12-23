#!/usr/bin/env python3
"""
微信视频号 / 朋友圈图文 下载器（视频 + 多图自动分流）
使用在线解析服务获取直链并下载

用法:
    python3 resolve_video.py --url "https://weixin.qq.com/sph/AO22ZztN3h"
    python3 resolve_video.py --url "https://weixin.qq.com/sph/A9pRpP1yNK" --output-dir E:/05-下载/Workbuddy-download

自动判断内容类型:
    - 视频 (h264VideoInfo/h265VideoInfo) -> 下载 mp4 到 output-dir
    - 图文多图 (picInfo)                  -> 下载全部原图到 output-dir/PIC/<作者>_<描述>_<日期>/

网络策略:
    解析服务 wx.defou.ai 部署在 Cloudflare，优先走本机系统代理（自动探测 7890 / 7897
    及环境变量代理），直连作为回退；finder.video.qq.com 等国内 CDN 直连优先。
    所有请求执行「多通道 x 多轮重试」，单一通道 TLS 抖动时自动切换，不影响下载。
"""

import argparse
import json
import os
import struct
import sys
import time
from urllib.parse import urlparse, parse_qs

import requests
import urllib3

urllib3.disable_warnings()

# 配置
RESOLVER_URL = "https://wx.defou.ai/api/fetch_video_profile"
DEFAULT_OUTPUT_DIR = "E:/05-下载/Workbuddy-download"
DEFAULT_PIC_DIR = DEFAULT_OUTPUT_DIR + "/PIC"
PROXY_PORTS = [7890, 7897]  # 本机 Clash Verge 常用端口，按优先级探测

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}
MEDIA_HEADERS = {
    "Referer": "https://channels.weixin.qq.com/",
    **HEADERS,
}


def parse_args():
    parser = argparse.ArgumentParser(description="微信视频号视频/图文下载器")
    parser.add_argument("--url", required=True, help="视频号/图文分享链接")
    parser.add_argument(
        "--quality",
        choices=["h264", "h265", "all"],
        default="h264",
        help="视频编码格式 (默认: h264，图文时忽略)",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help=f"视频输出目录 (默认: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--pic-dir",
        default=None,
        help=f"图片输出根目录 (默认: <output-dir>/PIC)",
    )
    parser.add_argument("--timeout", type=int, default=40, help="请求超时秒数")
    return parser.parse_args()


def _port_alive(port: int) -> bool:
    """用 TCP 连接快速判断本地代理端口是否监听（比 HTTP 探测更可靠）"""
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def _proxy_candidates(prefer_proxy: bool = False):
    """返回 [(名称, proxies_dict), ...]：只收录实际监听的代理，另加环境变量代理"""
    import socket

    proxies = []
    seen = set()
    for port in PROXY_PORTS:
        if _port_alive(port):
            p = f"http://127.0.0.1:{port}"
            proxies.append((f"代理:{port}", {"http": p, "https": p}))
            seen.add(p)
    # 兼容 WorkBuddy sandbox 等注入的环境代理
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        p = os.environ.get(key, "").strip()
        if p and p not in seen and p.startswith("http://"):
            host = urlparse(p).hostname or ""
            port = urlparse(p).port
            if host in ("127.0.0.1", "localhost") and port and _port_alive(port):
                proxies.append((f"环境代理:{port}", {"http": p, "https": p}))
                seen.add(p)
    direct = [("直连", {})]
    return proxies + direct if prefer_proxy else direct + proxies


def http_request(method: str, url: str, prefer_proxy: bool = False, retries: int = 3, **kwargs):
    """
    多通道 x 多轮重试：
      - prefer_proxy=True 用于 Cloudflare 等海外解析服务（代理优先，直连兜底）
      - prefer_proxy=False 用于国内 CDN（直连优先，代理兜底）
    任一通道成功即返回；HTTP 5xx 也视为失败并切通道重试。
    """
    cands = _proxy_candidates(prefer_proxy)
    if not cands:
        cands = [("直连", {})]
    last_err = None
    for attempt in range(1, retries + 1):
        for name, proxies in cands:
            try:
                kw = dict(kwargs)
                kw.setdefault("timeout", 40)
                kw.setdefault("verify", False)
                kw["proxies"] = proxies
                resp = requests.request(method, url, **kw)
                if resp.status_code >= 500:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                if attempt > 1 or name != cands[0][0]:
                    print(f"  [网络自愈] 第{attempt}轮经 {name} 成功")
                return resp
            except Exception as e:
                last_err = e
                continue
        if attempt < retries:
            time.sleep(1.5 * attempt)
    raise RuntimeError(
        f"网络请求失败（已尝试 {retries} 轮通道: {', '.join(n for n, _ in cands)}）: {last_err}"
    )


def resolve_content(url: str, timeout: int = 40) -> dict:
    """调用在线解析服务，返回统一结构（视频或图文）"""
    print(f"[1/3] 正在解析内容...")
    print(f"  URL: {url}")

    resp = http_request(
        "POST",
        RESOLVER_URL,
        prefer_proxy=True,
        json={"url": url},
        headers={"Content-Type": "application/json"},
        timeout=timeout,
    )
    try:
        data = resp.json()
    except Exception:
        raise RuntimeError(f"解析服务返回非 JSON (HTTP {resp.status_code}): {resp.text[:200]}")

    # 兼容两种错误形态：{"error": "..."} 或 {"errCode": !=0, "errMsg": "..."}
    if "error" in data and not data.get("data"):
        raise RuntimeError(f"解析服务错误: {data['error']}")
    if data.get("errCode") not in (None, 0):
        raise RuntimeError(f"解析错误: {data.get('errMsg', 'unknown')}")
    if not data.get("data") or not data["data"].get("feedInfo"):
        raise RuntimeError(f"解析无有效内容: {json.dumps(data, ensure_ascii=False)[:300]}")

    feed = data["data"]["feedInfo"]
    author = data["data"].get("authorInfo", {}).get("nickname", "未知作者")
    pics = [p.get("url", "") for p in feed.get("picInfo", []) if p.get("url")]
    h264 = feed.get("h264VideoInfo", {}).get("videoUrl", "")
    h265 = feed.get("h265VideoInfo", {}).get("videoUrl", "")

    info = {
        "author": author,
        "description": feed.get("description", ""),
        "content_type": "image" if (pics and not (h264 or h265)) else "video",
        "pic_urls": pics,
        "h264_url": h264,
        "h265_url": h265,
        "cover_url": feed.get("coverUrl", ""),
        "duration": feed.get("durationSeconds", "?"),
        "like_count": feed.get("likeCountFmt", "?"),
        "comment_count": feed.get("commentCountFmt", "?"),
        "forward_count": feed.get("forwardCountFmt", "?"),
    }
    print(f"  类型: {'图文多图 (' + str(len(pics)) + '张)' if info['content_type'] == 'image' else '视频'}")
    return info


def _detect_image_type(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"GIF8":
        return "gif"
    if data[:4] in (b"\x00\x00\x00\x1c", b"\x00\x00\x00\x20") and data[4:8] == b"ftyp":
        return "heic"
    return "bin"


def _jpg_size(data: bytes):
    i = 2
    while i < len(data) - 9:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5 : i + 9])
            return w, h
        if m in (0xD8, 0xD9, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", data[i + 2 : i + 4])[0]
        i += 2 + ln
    return None


def _safe_name(s: str, max_len: int = 24) -> str:
    return "".join(c for c in s if c not in r'<>:"/\|?*')[:max_len].strip()


def download_images(info: dict, pic_root: str) -> dict:
    """下载图文全部原图到 PIC/<作者>_<描述>_<日期>/01.jpg ..."""
    kw = "".join(c for c in info["description"] if c.isalnum() or c in " _-")[:16].strip()
    author = _safe_name(info["author"])
    folder = f"{author}_{kw}_{time.strftime('%Y%m%d')}"
    outdir = os.path.join(pic_root, folder)
    os.makedirs(outdir, exist_ok=True)
    pics = info["pic_urls"]

    print(f"\n[2/3] 正在下载 {len(pics)} 张图片...")
    print(f"  目录: {outdir}")
    results, total_bytes, ok = [], 0, 0
    for i, u in enumerate(pics, 1):
        try:
            resp = http_request("GET", u, headers=MEDIA_HEADERS, timeout=60)
            resp.raise_for_status()
            content = resp.content
            ext = _detect_image_type(content)
            if ext == "bin":
                print(f"  [{i:02d}/{len(pics)}] ✗ 非图片内容 ({len(content)} bytes)")
                results.append({"path": None, "status": "error"})
                continue
            fn = f"{i:02d}.{ext}"
            out = os.path.join(outdir, fn)
            with open(out, "wb") as f:
                f.write(content)
            total_bytes += len(content)
            ok += 1
            dim = _jpg_size(content) if ext == "jpg" else None
            dim_str = f" {dim[0]}x{dim[1]}" if dim else ""
            print(f"  [{i:02d}/{len(pics)}] {ext.upper()} {len(content)/1024:.0f} KB{dim_str}")
            results.append({"path": out, "status": "ok"})
        except Exception as e:
            print(f"  [{i:02d}/{len(pics)}] ✗ {e}")
            results.append({"path": None, "status": "error"})

    print(f"  ✓ 完成: {ok}/{len(pics)} 张，共 {total_bytes/1024/1024:.1f} MB")
    return {
        "directory": outdir,
        "files": [r["path"] for r in results if r["path"]],
        "success": ok > 0 and all(r["status"] == "ok" for r in results),
        "count": ok,
    }


def download_video(video_url: str, output_path: str, quality: str) -> str:
    """下载视频文件（直连优先，代理回退）"""
    print(f"\n[2/3] 正在下载 ({quality.upper()}版本)...")
    print(f"  目标: {output_path}")

    try:
        head = http_request("HEAD", video_url, headers=MEDIA_HEADERS, timeout=15)
        total_size = int(head.headers.get("Content-Length", 0))
        if total_size:
            print(f"  预计大小: {total_size / 1024 / 1024:.1f} MB")
    except Exception:
        total_size = 0

    resp = http_request("GET", video_url, headers=MEDIA_HEADERS, stream=True, timeout=300)
    resp.raise_for_status()
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    downloaded = 0
    with open(output_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            if chunk:
                f.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    print(
                        f"\r  进度: {downloaded/1048576:.1f}MB / {total_size/1048576:.1f}MB "
                        f"({downloaded/total_size*100:.1f}%)",
                        end="",
                        flush=True,
                    )
                else:
                    print(f"\r  已下载: {downloaded/1048576:.1f}MB", end="", flush=True)
    print()
    print(f"  ✓ 完成: {os.path.getsize(output_path)/1048576:.1f} MB")
    return output_path


def validate_video(path: str) -> bool:
    """使用 ffmpeg 验证视频文件完整性"""
    import subprocess

    ffmpeg = r"C:\Users\Administrator\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe"
    if not os.path.exists(ffmpeg):
        ffmpeg = "ffmpeg"
    print(f"\n[3/3] 验证视频完整性...")
    try:
        result = subprocess.run(
            [ffmpeg, "-i", path, "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            for line in result.stderr.split("\n"):
                if "Duration:" in line or "Stream #" in line:
                    print(f"  {line.strip()}")
            return True
        print(f"  ✗ 验证失败: {result.stderr[-200:]}")
        return False
    except FileNotFoundError:
        print("  ⚠ ffmpeg未安装，跳过验证")
        return True
    except Exception as e:
        print(f"  ⚠ 验证出错: {e}")
        return True


def generate_filename(author: str, description: str, quality: str, video_url: str = "") -> str:
    """生成文件名；加入直链短哈希，避免同作者/空描述/同分钟的不同视频撞名误判为已存在"""
    import hashlib

    safe_author = _safe_name(author, 40)
    keywords = "".join(c for c in description if c.isalnum() or c in " _-")[:20].strip()
    timestamp = time.strftime("%Y%m%d_%H%M")
    uid = hashlib.md5(video_url.encode("utf-8")).hexdigest()[:6] if video_url else ""
    parts = [safe_author, "视频号", keywords, f"H{quality}", timestamp]
    if uid:
        parts.append(uid)
    filename = "_".join(p for p in parts if p) + ".mp4"
    return filename[:200]


def main():
    args = parse_args()
    os.makedirs(args.output_dir, exist_ok=True)
    pic_root = args.pic_dir or os.path.join(args.output_dir, "PIC")

    try:
        info = resolve_content(args.url, args.timeout)
        print(f"\n{'='*50}")
        print(f"内容信息:")
        print(f"  作者: {info['author']}")
        print(f"  描述: {info['description'][:80]}")
        if info["content_type"] == "video":
            print(f"  时长: {info['duration']}秒")
        else:
            print(f"  图片数: {len(info['pic_urls'])}")
        print(f"  点赞: {info['like_count']} | 评论: {info['comment_count']} | 转发: {info['forward_count']}")
        print(f"{'='*50}\n")

        # 分支一：图文多图
        if info["content_type"] == "image":
            res = download_images(info, pic_root)
            print(f"\n{'='*50}")
            print(f"下载结果: {res['count']} 张图片 -> {res['directory']}")
            print(f"{'='*50}")
            print(json.dumps({
                "success": res["success"],
                "content_type": "image",
                "directory": res["directory"],
                "files": res["files"],
                "info": info,
            }, ensure_ascii=False))
            return

        # 分支二：视频
        results = []
        for q, url_key in [("h264", "h264_url"), ("h265", "h265_url")]:
            if args.quality not in (q, "all"):
                continue
            video_url = info[url_key]
            if not video_url:
                if q == "h264":
                    print("  ⚠ H.264版本不可用")
                continue
            filename = generate_filename(info["author"], info["description"], "H" + q.upper().replace("H", ""), video_url)
            output_path = os.path.join(args.output_dir, filename)
            if os.path.exists(output_path):
                print(f"  跳过已存在: {filename}")
                results.append({"quality": q, "path": output_path, "status": "skipped"})
            else:
                path = download_video(video_url, output_path, q)
                valid = validate_video(path)
                results.append({"quality": q, "path": path, "status": "ok" if valid else "error"})

        print(f"\n{'='*50}")
        print("下载结果:")
        for r in results:
            icon = "✓" if r["status"] == "ok" else ("⊘" if r["status"] == "skipped" else "✗")
            print(f"  {icon} [{r['quality'].upper()}] {os.path.basename(r['path'])}")
        print(f"{'='*50}")
        print(json.dumps({
            "success": bool(results) and all(r["status"] in ["ok", "skipped"] for r in results),
            "content_type": "video",
            "files": [r["path"] for r in results if r["status"] == "ok"],
            "info": info,
        }, ensure_ascii=False))

    except Exception as e:
        print(f"\n✗ 错误: {e}", file=sys.stderr)
        print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()