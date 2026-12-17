# Third-Party Notices / 第三方开源组件与上游项目声明

**Coton (Course to Notes)** 自身源码采用 MIT License（详见 `LICENSE`），并严格遵守各上游项目与随包分发第三方组件的开源许可协议。

## 1. 上游核心项目（Upstream Project）
- **项目名称**：PKU All in One（基于 `v0.1.68`）
- **上游仓库**：https://github.com/Suiseiseki-2016/PKU-All-in-One
- **许可协议**：MIT License（完整保留于根目录 `LICENSE`）
- **原版权声明**：`Copyright (c) 2026 PKU All in One Contributors`

## 2. 随源码分发的第三方字体与前端组件（Bundled Fonts & Assets）
- **文泉驿微米黑（WenQuanYi Micro Hei）**
  - **包内路径**：`pku_sync/panel/wqy-microhei.ttc`（用于 PDF 讲义兼容版中文排版渲染）
  - **上游项目**：http://wenq.org/wqy2/index.cgi?MicroHei
  - **版权归属**：WenQuanYi Project Contributors / Google Inc.（Droid Sans Fallback）/ FireFly
  - **许可协议**：双重许可（Apache License 2.0 或 GPL v3 with Font Exception）；本项目选用 **Apache License 2.0** 分发，完整许可全文见 `licenses/APACHE-2.0.txt`。
- **KaTeX（v0.16.11，离线数学公式排版引擎与 WOFF2 字体）**
  - **包内路径**：`pku_sync/panel/static/katex/`（`katex.min.js`、`katex.min.css`、`fonts/*.woff2`）
  - **上游项目**：https://github.com/KaTeX/KaTeX
  - **版权归属**：Copyright (c) 2013-2020 Khan Academy and other contributors
  - **许可协议**：MIT License

## 3. 运行时依赖说明
- 源码包（`Coton-source.zip`）不包含预编译的第三方二进制动态库；相关 Python 依赖（FastAPI、Uvicorn、HTTPX、PyAV、OpenCV 等）及可选本地语音加速组件（`faster-whisper`、`ctranslate2`、`onnxruntime`、NVIDIA CUDA 12 运行库）均由用户在本地按需安装，各自遵循其上游许可协议。
