# Coton 使用手册

通过 DMG 安装的用户可以直接打开 Coton，从下文的模型配置开始。首次使用请先阅读 [macOS 安装说明](../README.md#下载与安装) 和 [隐私与凭据](../README.md#隐私与凭据)。只同步课程、查看通知或下载课件时，可以直接进入「教学网连接」。

## 1. 从源码运行

开发者需要 Python 3.11 或更高版本和 [uv](https://docs.astral.sh/uv/)。在项目根目录运行以下命令。

```bash
uv sync --locked
uv run pku-sync panel
```

默认只监听本机回环地址，按顺序尝试 8791、8792 和 8793。使用启动时显示的地址打开工作台。源码模式通常使用当前目录的 `.env`，显式设置 `PKU_ENV_FILE` 时以指定路径为准。建议把真实配置放在代码仓库外，仓库中只保留 [配置样例](../.env.example)。不要在准备上传的干净发布目录中登录或写入密钥。

## 2. 模型配置

在「模型配置」里填写所需的模型和接口。请在测试前核对接口地址与密钥归属，尤其是从一个服务商切换到另一个服务商时。若多个服务共用密钥，请确认它们都指向可信且匹配的接口。

| 功能 | 常用配置 | 使用建议 |
| --- | --- | --- |
| 文本整理 | `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`NOTES_MODEL` | 可接入 DeepSeek 等兼容接口。选填 `REFINE_MODEL` 可为精细整理等任务另选模型 |
| 视觉识别 | `VISION_ENABLED`、`VISION_BASE_URL`、`VISION_API_KEY`、`VISION_MODEL` | 需要识别板书或投影时，选择支持图片输入的模型 |
| 百炼转写 | `TRANSCRIPTION_BACKEND=dashscope`、`DASHSCOPE_API_KEY`、`ASR_MODEL` | 课堂音频分段发给服务商，模型以账号已开通的服务为准 |
| OpenAI 兼容转写 | `TRANSCRIPTION_BACKEND=openai`、`ASR_BASE_URL`、`ASR_API_KEY`、`ASR_MODEL` | 选择支持音频转写的接口。未单独配置时可能复用文本服务的地址或密钥 |
| 本机转写 | `TRANSCRIPTION_BACKEND=local`、`WHISPER_MODEL` | 在桌面版的模型配置页安装组件和模型。首次下载需要网络和磁盘空间 |

源码模式使用本机转写时，运行 `uv sync --locked --extra local-asr`，再用 `uv run --extra local-asr pku-sync panel` 启动，确保保留可选依赖。使用本机转写只决定音频由谁处理。若课程资料不允许上传，还应检查文本、视觉模型与外部同步设置。

连接测试可能向所填服务商发起请求。点击「保存模型配置并应用」后，密钥会以明文保存在本机 `.env`。要移除密钥，逐项点击「清除已存 Key」并保存。清空输入框或关闭某项功能会保留原有密钥。

## 3. 连接教学网与同步课程

1. 在「教学网连接」使用「北京大学」App 扫码，或输入学号和统一身份认证密码。建议优先扫码。
2. 验证成功后，扫码方式会向本机 `.env` 写入学号和会话 Cookie，密码方式会写入学号和密码。登录期间还可能存在短时内存缓存，关闭软件不会删除已保存的配置。
3. 打开「我的课程」查看当前学期课程、课件、通知与作业。扫码会话过期后，需重新扫码。某门课没有开放课堂回放时，无法从该课获得录播。

要断开本机登录，点击「教学网连接」中的「清除登录凭据」。如果需要确认磁盘上的凭据已经清除，请退出应用，私下检查实际使用的 `.env` 中 `PKU_PASSWORD` 和 `PKU_BB_COOKIE` 是否为空。不要把文件内容或截图发给他人。

## 4. 整理与导出

在「我的课程」选择讲次。点击「转写并精细整理」可连续生成基础笔记和精细讲义。已有基础笔记时，可用「一键精细整理」。先核对专业名词、公式和板书配图，再通过阅读器导出 PDF。默认的流式处理仍会保存整理结果和部分图片。存储位置及保留规则见 [macOS 存储与升级](../README_macOS构建与发布说明.md#存储与升级)。

如需将内容同步到 Notion，可配置 `NOTION_TOKEN`，或使用自建 OAuth 应用运行 `uv run pku-sync notion login`。授权令牌同样以明文保存在 `.env`。请只授权必要页面，并确认课程资料允许同步。停用时请检查本地令牌及 Notion 端授权。

## 5. AI 客户端与 MCP

仅连接你信任的客户端。客户端可能读取本机课程内容并转交其使用的模型。在「AI 接入 (MCP)」中查看连接方式，或从源码目录运行以下命令。

```bash
# 直接运行 stdio MCP Server
uv run pku-sync mcp serve

# 自动写入宿主配置（支持 claude / codex 等）
uv run pku-sync mcp configure claude
```

可用工具包括以下几项。

- `list_courses`　列出本地课程与已就绪讲次统计
- `read_lecture`　按讲次读取转写笔记与精细讲义
- `search_course_knowledge`　在本地课程库中进行关键词检索
- `read_course_material`　读取本地已同步课件（含 PDF 文本提取）
- `get_assignments_and_grades`　读取作业要求、提交状态与成绩
- `submit_course_work`　辅助准备/预览课程作业提交草稿
- `organize_course_content`　触发本地课程整理或导出

## 6. 命令行与开发

运行 `uv run pku-sync --help` 查看可用命令。在以下命令后追加 `--help` 可查看单项参数。同步和处理命令可能访问教学网、下载文件或产生模型费用。

```bash
uv run pku-sync setup                        # 初始化教学网账号与 MCP
uv run pku-sync discover                     # 查看账号可见课程
uv run pku-sync sync                         # 同步公告、课件、作业与录播索引
uv run pku-sync download                     # 下载已索引的课堂录像
uv run pku-sync process                      # 转写、抽帧并生成笔记
uv run pku-sync coursetable                  # 查看课表
uv run pku-sync grades                       # 查看成绩
uv run pku-sync submit list --course "课程名"  # 替换课程名后列出可提交作业
uv run pku-sync doctor                       # 检查配置和依赖
```

工作台代码位于 [pku_sync/panel](../pku_sync/panel/)，音频转写见 [transcription.py](../pku_sync/transcription.py)，模型选择见 [ai_provider.py](../pku_sync/ai_provider.py)，桌面应用与打包脚本位于 [desktop](../desktop/)。修改前端时先编辑 `static/modules/` 下的源文件，再用 `uv run python -m pku_sync.panel.bundle_frontend` 更新 `app.js`。

在独立开发目录中执行检查，发布流程见 [macOS 构建与发布说明](../README_macOS构建与发布说明.md)。

```bash
uv sync --locked --extra dev
uv run python -m compileall -q pku_sync
uv run python -m pku_sync.panel.bundle_frontend --check
uv run python scripts/check_frontend_js.py
uv run --locked --extra dev pytest -q
```
