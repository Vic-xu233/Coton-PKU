# Third-Party Notices / 第三方开源组件与上游项目声明

**Coton (Course to Notes)** 自身源码采用 MIT License（详见 `LICENSE`），并严格遵守各上游项目与随 macOS `.dmg` 安装包分发第三方组件的开源许可协议。

## 1. 上游核心项目（Upstream Project）
- **项目名称**：PKU All in One（基于 `v0.1.68`）
- **上游仓库**：https://github.com/Suiseiseki-2016/PKU-All-in-One
- **许可协议**：MIT License（完整保留于根目录 `LICENSE`）
- **原版权声明**：`Copyright (c) 2026 PKU All in One Contributors`

## 2. 随源码分发的第三方字体与前端组件（Bundled Fonts & Assets）
- **文泉驿微米黑（WenQuanYi Micro Hei）**
  - **包内路径**：`pku_sync/panel/wqy-microhei.ttc`（用于 PDF 讲义中文排版渲染）
  - **上游项目**：http://wenq.org/wqy2/index.cgi?MicroHei
  - **版权归属**：WenQuanYi Project Contributors / Google Inc.（Droid Sans Fallback）/ FireFly
  - **许可协议**：双重许可（Apache License 2.0 或 GPL v3 with Font Exception）；本项目选用 **Apache License 2.0** 分发，完整许可全文见 `licenses/APACHE-2.0.txt`。
- **KaTeX（v0.16.11，离线数学公式排版引擎与 WOFF2 字体）**
  - **包内路径**：`pku_sync/panel/static/katex/`（`katex.min.js`、`katex.min.css`、`fonts/*.woff2`）
  - **上游项目**：https://github.com/KaTeX/KaTeX
  - **版权归属**：Copyright (c) 2013-2020 Khan Academy and other contributors
  - **许可协议**：MIT License

## 3. macOS 桌面外壳（Tauri 2 & Rust）
- **Tauri Framework**（https://tauri.app/）
  - **许可协议**：Apache License 2.0 或 MIT License（任选其一，详见 `licenses/APACHE-2.0.txt`）

---

## 4. macOS `.dmg` 内置预编译运行时与多媒体动态库

为实现 macOS 用户“零 Python 开箱即用”，`Coton.app/Contents/Resources/resources/runtime/` 中随包分发了以下预编译第三方组件；Coton 自身源码仍保持 MIT License，用户亦可自由替换以下共享动态库，或直接使用源码自行构建。

### 4.1 Python 3.11 Independent Standalone Runtime（via `uv` / `python-build-standalone`）
- **包内路径**：`Coton.app/Contents/Resources/resources/runtime/`
- **许可协议**：Python Software Foundation License Version 2（完整全文见 `licenses/PSF-2.0.txt`）
- **源码与官方地址**：https://www.python.org/ 与 https://github.com/astral-sh/python-build-standalone

### 4.2 PyAV 及其随附 FFmpeg / x264 / x265 共享动态库（`.dylib`）
- **包内路径**：`Coton.app/Contents/Resources/resources/runtime/lib/python3.11/site-packages/av/`
- **PyAV Python 绑定**：BSD-3-Clause（详见 `av-*.dist-info/licenses/LICENSE.txt`）
- **FFmpeg 共享库**（`libavcodec`、`libavformat`、`libavutil`、`libavfilter`、`libavdevice`、`libswscale`、`libswresample`，以共享动态库方式链接）：
  - **许可协议**：**GNU Lesser General Public License v3.0 or later (LGPL-3.0-or-later)**
  - **完整许可全文**：`licenses/LGPL-3.0.txt` 与 `licenses/GPL-3.0.txt`
- **随附编码共享库**（`libx264`、`libx265`）：
  - **许可协议**：**GNU General Public License v2.0 or later (GPL-2.0-or-later)**
  - **完整许可全文**：`licenses/GPL-2.0.txt`
- **对应源码获取地址（Corresponding Source）**：
  - PyAV：https://github.com/PyAV-Org/PyAV
  - PyAV FFmpeg 构建脚本与源码：https://github.com/PyAV-Org/pyav-ffmpeg
  - FFmpeg 官方源码：https://ffmpeg.org/download.html
  - x264 源码：https://code.videolan.org/videolan/x264
  - x265 源码：https://bitbucket.org/multicoreware/x265_git

### 4.3 OpenCV-Python 及其随附 FFmpeg 共享库
- **包内路径**：`Coton.app/Contents/Resources/resources/runtime/lib/python3.11/site-packages/cv2/`
- **许可协议**：OpenCV 主体为 Apache License 2.0（`licenses/APACHE-2.0.txt` 与 `cv2/LICENSE.txt`）；随附 FFmpeg 动态库遵循 LGPL（详见 `cv2/LICENSE-3RD-PARTY.txt`）。
- **对应源码获取地址**：https://github.com/opencv/opencv-python 与 https://github.com/opencv/opencv

### 4.4 其他核心 Python 依赖
各依赖包（FastAPI、Uvicorn、HTTPX、Cryptography、pypdf、pypdfium2、ReportLab、OpenAI、MCP SDK、zhconv 等）的完整版权与许可文件均完整保留于 `Coton.app/Contents/Resources/resources/runtime/lib/python3.11/site-packages/*.dist-info/licenses/` 目录内。
