# Coton · Course to Notes

**把北大教学网的课堂回放，一键整理成带板书截图与矢量公式的复习讲义。**

- **省时省钱**：自己注册 API Key，无中间商，一节 2 小时课堂回放综合成本仅 **约 ¥0.7**,生成时间约8分钟；也支持免费本机 Faster-Whisper（音转文），**小于 ¥0.2/课** （主要是AI笔记加工的费用），或先不配 AI 仅同步课程与下载课件。
- **专为复习打磨（v2.0.0）**：离线 KaTeX 矢量公式渲染、PDF 课件 **0 Token** 本地视觉对齐（8 秒错配提醒与重选）、自动板书截图与流程图解、一键导出 PDF 与**按学期打包 ZIP**。
- **省心可靠**：纯本地运行、零落盘流式处理回放；教学网 Cookie 实时存活探测与扫码过期提示；多学期切换且历史课程防误删。
- **开箱即用**：提供 **macOS 桌面版** 与 **Windows 便携绿色版 / 源码版**，均无需预先安装 Python 或配置开发环境。

<p align="center">
  <strong>👉 <a href="https://github.com/Vic-xu233/Coton-PKU/releases/latest">前往下载最新版（v2.0.0 · macOS & Windows）</a></strong>
  &nbsp;&nbsp;|&nbsp;&nbsp;
  <a href="https://github.com/Vic-xu233/Coton-PKU/releases">查看全部历史版本</a>
</p>

- **致谢与开源协议**：Coton（Course to Notes）由 `kiwi_Vic` 基于 [Suiseiseki-2016/PKU-All-in-One](https://github.com/Suiseiseki-2016/PKU-All-in-One) v0.1.68 利用Gemini独立开发和维护，与PKU及上游项目均无隶属关系，项目原作者构建了免部署在线云端网页版工作台：https://pku.aeoluswu.info ，并为新注册用户提供了免费生成次数，本人在次数用完后基于作者的源代码clone构建了此本地版本，实现压缩包解压开箱即用等多种功能升级和细节优化。技术支持：下载安装包打开脚本页面后左下有邮箱。
## 导出讲义效果预览

以下均为 Coton 根据真实课堂回放自动生成的精编考点讲义 PDF 实拍样例（支持考点速览、对比表格、自动流程图解与数学公式排版）：

<p align="center">
  <img src="docs/images/showcase-01-overview.png" alt="考点速览与对比表格" width="46%" align="top" />
  &nbsp;&nbsp;
  <img src="docs/images/4.png" alt="精编考点讲义" width="46%" align="top" />
</p>

<p align="center">
  <img src="docs/images/showcase-02-flowchart.png" alt="知识流程与结构图解" width="46%" align="top" />
  &nbsp;&nbsp;
  <img src="docs/images/3.png" alt="公式渲染、结构图解与易错提醒" width="46%" align="top" />
</p>

---

## 一、下载与打开

前往 [**Releases 最新版**](https://github.com/Vic-xu233/Coton-PKU/releases/latest)，在页面底部的 **Assets** 中按你的系统下载对应文件（如某版本仅显示 `Source code`，表示该版本不含预打包安装包）：

| 你的系统 | 推荐下载的文件 | 特点与安装方式 |
| --- | --- | --- |
| **macOS**（Apple M 系列，macOS 13+） | `Coton-版本号-Apple-Silicon.dmg` | 免装任何运行环境；双击打开后把 **Coton** 拖进「应用程序」即可使用 |
| **Windows 64 位**（推荐，零基础） | `Coton-win64-portable.zip` | 内置精简 Python 3.11 与核心依赖；解压到 D 盘（如 `D:\Coton`）后双击 **`一键启动_Coton.vbs`**，数据与缓存不占 C 盘 |
| **Windows 64 位**（已有 Python / 轻量） | `Coton-source.zip` | 体积仅约 7.5 MB；首次双击弹出一次初始化向导（自选官方源或国内镜像，自动创建隔离 `.coton-venv`），第二次起与便携版一致 |

- **Windows 体验说明**：双击 `一键启动_Coton.vbs` 无黑框直接打开浏览器工作台；用完直接关闭网页，5 秒后后台自动安全退出（有转写或笔记任务运行中会自动延后退出，不中断任务）。
- **版本更新机制**：左侧边栏检测到新版时仅作提示、**绝不静默更新**；Windows 用户主动点击「下次启动时更新」后，下一次启动才会拉取轻量的 `Coton-source.zip` 仅覆盖代码，保留 `.env`、`data/` 与已安装环境；macOS 用户直接下载新 `.dmg` 拖入「应用程序」覆盖即可。

<details>
<summary>首次打开遇到系统安全拦截（macOS「无法验证开发者」/ Windows SmartScreen）怎么办？</summary>

- **macOS**：当前开源构建使用临时签名、未做 Apple 公证。若提示「无法验证开发者」，请先核对来源与下方 SHA-256 校验值，确认信任后再参考 [Apple 官方打开说明](https://support.apple.com/zh-cn/guide/mac-help/mh40616/mac)（或在「系统设置 → 隐私与安全性」点击「仍要打开」）。
- **Windows**：未签名的开源 `.vbs` 脚本首次双击时，Windows SmartScreen 可能会弹出一次蓝色提示。核对来源与校验值无误后，点「更多信息 → 仍要运行」即可。
- 如遇校验值不符、文件提示已损坏或报毒，请立即停止运行并通过 Issues 或邮件反馈。

</details>

---

## 二、5 分钟配置并生成第一份讲义

打开 Coton 后，按界面左侧顺序完成 3 步即可出稿：

1. **连接教学网**
   进入「教学网连接」，推荐使用 **「北京大学」App 扫码登录**（免输密码），也支持学号密码或浏览器 Cookie 登录。进入「我的课程」，等待课程目录同步完成。
   > 只想查课程、下课件和看作业 DDL 的同学，做到这一步就已经可以直接使用，无需配置 AI。

2. **配置 AI 模型（BYOK）**
   进入「模型配置」，填入你自己的 API Key，测试连通后点击「保存模型配置并应用」：
   - **推荐省钱组合（约 ¥0.7 / 节 2 小时课）**：前往 **DeepSeek** 与 **阿里云百炼** 控制台申请 API Key，各充值 **5–10 元** 即可使用很久（例如用阿里云百炼 `qwen-audio-3.1-asr-flash` 转写语音 + `qwen3-vl-plus` 识别板书，用 DeepSeek 整理精编讲义；百炼语音与视觉可共用同一个 Key）。阿里百炼控制台：https://bailian.console.aliyun.com/ 在页面左下点击api_key 注册/创建/支付后可用，deepseek开放平台 https://platform.deepseek.com/ 页面比阿里简洁很多，直接注册账号后创建API即可。
   - **免费离线转写（可选）**：也可切换为本机 **Faster-Whisper**（需额外安装组件并下载模型；Windows 下可在网页内自动检测 NVIDIA 显卡并按需一键装卸 CUDA 12，无需另装系统 CUDA Toolkit）。

3. **试整理一讲并导出**
   在「我的课程」里选一门有课堂回放的课，点击 **「转写并精细整理」**。先核对转写、公式和板书/课件配图，满意后再批量处理、导出 PDF 或按学期一键打包 ZIP。

---

## 三、隐私、存储与卸载

> [!IMPORTANT]
> **关于凭据保存方式**：为了下次打开免于重填，Coton 会把登录凭据（学号、Cookie 或密码）与你填写的 API Key / Notion Token 以**明文**保存在本机 `.env` 文件中（macOS 会尝试设为 `0600` 权限，Windows 遵循用户目录权限，未使用系统钥匙串或 Windows 凭据管理器）。**请仅在个人电脑上使用，切勿分享 `.env` 或整个配置/解压目录。**

- **数据流向**：登录与同步直连北大统一身份认证与教学网；使用云端模型时，相应服务商会收到处理所需的音频片段、截图、课件或转写文本（即使本机转写，选用云端整理笔记时文本/图片仍会发给对应服务商）。请遵守学校与任课教师版权要求，勿对外传播课程录播、课件或师生信息。
- **一键清除**：教学网凭据可在「教学网连接 → 清除登录凭据」清空；模型密钥可在「模型配置」逐项点「清除已存 Key」后保存；完全退出后删除 `.env` 即可清空全部配置且保留 `data/` 笔记。

<details>
<summary>查看完整的隐私说明、Notion 清除方法与疑似泄露处理建议</summary>

| 你的操作 | 本机 `.env` 中可能保存的内容 |
| --- | --- |
| 扫码登录或手动提供 Cookie | 学号和教学网会话 Cookie（扫码免输密码，但有效 Cookie 仍可用于访问账号） |
| 学号和密码登录 | 学号和统一身份认证密码 |
| 保存模型配置 | 文本、视觉和语音服务的 API Key（如 DeepSeek、阿里云百炼） |
| 配置 Notion 同步 | Notion 访问令牌（Token） |

- 常规文件权限无法阻挡以你当前账号运行的其他程序、更高权限账户或同步/备份副本读取明文 `.env`。
- **教学网清除补充**：当前版本在文件写入失败时仍可能提示清除成功，重要场合请退出后[核对配置文件](docs/USER_GUIDE.md#3-连接教学网与同步课程)。
- **Notion 清除**：在 Notion 端撤销不再需要的授权，退出 Coton 后清空 `.env` 中的 `NOTION_TOKEN`。
- **怀疑泄露**：立即修改受影响的密码、使相关会话失效，并到对应服务商撤销或轮换泄露的 API Key / Notion Token，检查异常调用与费用（仅删本地文件无法撤销已泄露凭据）。

</details>

### 文件位置与卸载

| 内容 | macOS 桌面版（访达按 `⌘⇧G` 前往，`⌘⇧.` 显示隐藏文件） | Windows（均在解压目录内，不写 C 盘） |
| --- | --- | --- |
| 配置与课程数据 | `~/Library/Application Support/Coton/`（已有旧 `~/Coton/` 则沿用） | `<解压目录>\.env` 与 `<解压目录>\data\` |
| 运行日志 | `~/Library/Logs/Coton/` | `<解压目录>\data\panel.log` |
| 本机转写模型与临时缓存 | `~/Library/Application Support/Coton/Whisper/` 与 `~/Library/Caches/Coton/` | `<解压目录>\data\models\huggingface\hub\` 与 `<解压目录>\data\tmp\` |

默认不长期保留完整录像，精编讲义完成后会自动清理未引用的冗余抽帧（如开启了本地保存录像，请另行检查你选定的导出目录）。卸载前先备份学习资料（勿混入 `.env`），按需先在「模型配置」里卸载本机 Whisper：**macOS** 将应用移到废纸篓并按需清理上述目录；**Windows** 关闭网页待后台退出后直接删除整个解压目录即可。

---

## 四、开发者与进阶信息

### 源码运行与命令行 / MCP

需要 Python 3.11+ 与 [`uv`](https://docs.astral.sh/uv/)：

```bash
uv sync                       # 安装核心依赖
uv run pku-sync panel         # 启动本地 Web 工作台（默认 127.0.0.1:8791）
uv run pku-sync doctor        # 运行环境与配置自检
uv run pku-sync mcp serve     # 启动本地 stdio MCP Server（接入 Claude Code / Codex 等）
```

### 进阶文档与校验工具

- **进阶手册**：[模型配置、源码运行与命令行手册](docs/USER_GUIDE.md) · [Windows 使用与打包说明](README_使用说明.md) · [macOS 构建与发布说明](README_macOS构建与发布说明.md) · [配置样例](.env.example)
- **分支说明**：`main` 为主分支与 macOS 构建源码；`windows` 包含 Windows 便携打包与启动脚本。

<details>
<summary>如何用 SHA-256 校验下载文件？</summary>

校验值用于确认下载文件完整无篡改，不能代替开发者身份验证：
- **macOS**：在「终端」输入 `shasum -a 256 `（末尾带空格），拖入 `.dmg` 后回车，与发布页 `SHA256SUMS.txt` 逐字比对。
- **Windows**：在 PowerShell 执行 `Get-FileHash .\Coton-win64-portable.zip -Algorithm SHA256`（或替换为 `Coton-source.zip`），与 `SHA256SUMS.txt` 逐字比对（不区分大小写）。

</details>

---

## 反馈、致谢与许可

- **问题反馈**：请通过 [GitHub Issues](https://github.com/Vic-xu233/Coton-PKU/issues) 或邮件 `coton2026@126.com` 提供 Coton 版本、操作系统版本、芯片/显卡型号、复现步骤和脱敏报错。**请勿上传 `.env`、二维码、Cookie、API Key、未遮挡登录报错、完整日志或个人课程数据**；涉及账号安全请优先邮件联系。
- **致谢与开源协议**：Coton（Course to Notes）由 `kiwi_Vic` 基于 [Suiseiseki-2016/PKU-All-in-One](https://github.com/Suiseiseki-2016/PKU-All-in-One) v0.1.68 利用Gemini独立开发和维护，与北京大学及上游项目均无官方隶属关系。本项目沿用 [MIT 许可证](LICENSE)，完整保留上游版权声明，感谢上游作者及贡献者。随包第三方组件许可见 [第三方声明](THIRD_PARTY_NOTICES.md)。
