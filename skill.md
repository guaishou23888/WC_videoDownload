---
name: wc-video-downloader
description: 下载微信视频号/朋友圈内容到本地硬盘，视频与图文多图自动分流。触发条件：用户提供 weixin.qq.com/sph/xxx 格式分享链接并要求下载。视频存 E:/05-下载/Workbuddy-download，图文多图存 E:/05-下载/Workbuddy-download/PIC/<作者>_<描述>_<日期>/。无需微信登录态、无需证书、无需手动配代理。
metadata:
  version: "1.1.0"
  date: "2026-12-19"
---

# WC Video Downloader - 微信视频号 / 图文下载器

一个轻量级的微信视频号内容下载技能，采用两步解析法获取直链，**视频与图文多图自动分流**，无需登录、无需证书、无需手动配代理。

## ✨ 特性

- **零配置**：无需安装证书，无需登录微信，无需手动开代理
- **内容自动分流**：有 `h264VideoInfo` → 下 mp4；有 `picInfo`（图文）→ 自动下载全部原图
- **直连优先 + 代理回退**：解析服务与 finder.video.qq.com 均为国内可直连资源，默认直连；失败时自动探测 7897/7890 代理端口回退
- **在线解析**：复用公开解析服务 wx.defou.ai
- **多编码支持**：视频同时支持 H.264（兼容版）和 H.265（省空间版）
- **进度显示 / 完整性验证**：视频实时进度 + ffmpeg 验证；图片逐张校验文件头与分辨率
- **智能命名**：按作者 + 描述 + 日期归类，图片按 `01.jpg` 顺序编号

## 🔧 工作原理

### 两步解析法

```
weixin.qq.com/sph/xxx (视频号分享链接)
         ↓
POST /api/fetch_video_profile
         ↓
wx.defou.ai (Cloudflare Worker)
         ├─ 第一步：调用元宝接口
         │     POST https://yuanbao.tencent.com/api/weixin/get_parse_result
         │     → 返回 exportId + token
         │
         └─ 第二步：查询 Feed 信息
               POST https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info
               → 返回 H.264/H.265 视频直链
         ↓
finder.video.qq.com/251/.../stodownload?...
         ↓
    ┌────────┴────────┐
    ↓                 ↓
h264VideoInfo      picInfo (图文多图)
    ↓                 ↓
本地保存为 MP4    保存到 PIC/<作者>_<描述>_<日期>/01.jpg...
```

### 技术细节

**第一步：元宝接口解析**
- 端点：`https://yuanbao.tencent.com/api/weixin/get_parse_result`
- 入参：
  - `type`: video_channel_url
  - `url`: 视频号分享链接
  - `scene`: 1
- 出参：`wx_export_id` (exportId) 和 `playable_url` (含 token)

**第二步：Feed信息查询**
- 端点：`https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info`
- 入参：`generalToken` 和 `exportId`
- 出参：完整的视频元数据，包括 H.264/H.265 视频直链

**关键点：**
- 不需要微信登录态
- 不依赖本机微信客户端
- 无需安装中间人证书
- 视频URL有时效性（约5分钟），需尽快下载

## 🚀 使用方法

### 自动触发（推荐）
直接给我链接即可，脚本自动判断视频还是图文多图：
> "下载这个 https://weixin.qq.com/sph/AO22ZztN3h"（视频）
> "下载此朋友圈图片 https://weixin.qq.com/sph/A9pRpP1yNK"（图文多图）

### 手动执行
```bash
# 视频
"C:/Users/Administrator/AppData/Local/Programs/Python/Python313/python.exe" \
  ~/.workbuddy/skills/wc-video-downloader/scripts/resolve_video.py \
  --url "https://weixin.qq.com/sph/AO22ZztN3h"

# 图文多图（同样命令，自动识别）
"C:/Users/Administrator/AppData/Local/Programs/Python/Python313/python.exe" \
  ~/.workbuddy/skills/wc-video-downloader/scripts/resolve_video.py \
  --url "https://weixin.qq.com/sph/A9pRpP1yNK"
```
> 注：用系统 Python（已装 `requests`），不要用 WorkBuddy 内置 `python3`（可能缺 requests）。

### 参数说明

| 参数 | 必填 | 默认值 | 说明 |
|------|------|--------|------|
| `--url` | ✓ | - | 视频号/图文分享链接 (weixin.qq.com/sph/xxx) |
| `--quality` | | h264 | 视频编码格式：h264/h265/all（图文时忽略） |
| `--output-dir` | | E:/05-下载/Workbuddy-download | 视频输出目录 |
| `--pic-dir` | | `<output-dir>/PIC` | 图片输出根目录，实际存其下 `<作者>_<描述>_<日期>/` |
| `--timeout` | | 40 | 请求超时秒数 |

## 📦 文件结构

```
~/.workbuddy/skills/wc-video-downloader/
├── skill.md                    # 技能说明文档
├── README.md                   # 项目文档
├── LICENSE                     # MIT License
└── scripts/
    └── resolve_video.py        # 核心下载脚本
```

## 🎯 使用示例

### 示例 1：基本下载
```bash
python3 ~/.workbuddy/skills/wc-video-downloader/scripts/resolve_video.py \
  --url "https://weixin.qq.com/sph/AO22ZztN3h"
```

输出：
```
[1/3] 正在解析视频...
  URL: https://weixin.qq.com/sph/AO22ZztN3h

==================================================
视频信息:
  作者: 佳佳玻璃
  描述: #玻璃瓶生产厂家#香水化妆品瓶#玻璃行业
  时长: ?秒
  点赞: 134 | 评论: 10 | 转发: 261
==================================================

[2/3] 正在下载 (H264版本)...
  目标: E:/05-下载/Workbuddy-download/佳佳玻璃_视频号_H264.mp4
  预计大小: 11.1 MB
  进度: 11.1MB / 11.1MB (100.0%)
  ✓ 完成: 11.1 MB

[3/3] 验证视频完整性...
  Duration: 00:01:21.55
  Stream #0:0[0x1](und): Video: h264 (High), 1024x576, 30 fps
```

### 示例 2：批量下载
```bash
for url in "https://weixin.qq.com/sph/xxx1" "https://weixin.qq.com/sph/xxx2"; do
    python3 ~/.workbuddy/skills/wc-video-downloader/scripts/resolve_video.py \
      --url "$url" --quality all
done
```

## ⚠️ 注意事项

1. **时效性**：直链（视频与图片）有效期约 5 分钟，脚本每次现解析现下载，勿复用旧链接
2. **网络**：解析服务与 `finder.video.qq.com` 为国内资源，默认直连即可；本机代理端口会变（7897/7890），脚本自动探测回退，无需手工设置
3. **内容分流**：判断依据是解析返回的 `picInfo` 且无视频直链；纯图文走图片分支，视频号走视频分支
4. **图片格式**：按文件头自动识别 JPG/PNG/WEBP/GIF/HEIC，扩展名随之而定，非缩略图原图保存
5. **可用性**：依赖第三方解析服务 `wx.defou.ai`，如返回 HTTP 500 `missing wx_export_id` 多为分享链接过期或非公开，让用户重复制新链接
6. **版权**：请仅下载您有权访问的内容，尊重创作者权益

## 📝 开发说明

### 添加新平台支持

如需支持其他视频平台，可在脚本中添加新的解析函数：

```python
def resolve_platform(url: str) -> dict:
    """解析平台特定逻辑"""
    # 实现解析逻辑
    pass
```

### 自定义解析服务

如果自有解析服务，只需修改脚本顶部的常量：

```python
RESOLVER_URL = "https://your-resolver.com/api/fetch_video_profile"
```

## 🙏 致谢

- [ltaoo/wx_channels_download](https://github.com/ltaoo/wx_channels_download) - 开源的微信视频号下载工具，本项目借鉴其在线解析架构
- [wangdefou/wx_channels_download](https://github.com/wangdefou/wx_channels_download) - Cloudflare Workers 部署的在线解析服务
- [guaishou23888/WC_videoDownload](https://github.com/guaishou23888/WC_videoDownload) - GitHub 开源仓库

## 📄 License

MIT License - 详见 [LICENSE](LICENSE) 文件

---

**免责声明**：本工具仅供技术交流和学习研究使用，请遵守相关法律法规，勿用于非法用途。
