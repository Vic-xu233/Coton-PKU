# Coton macOS 构建与发布说明

本页供维护者使用。下载、安装、首次登录和清除凭据请看 [首页](README.md)。[模型配置与源码运行](docs/USER_GUIDE.md) 另有说明。

## 发布前检查

- **确认发布范围。** 默认构建 Apple Silicon。Intel 需另行勾选构建，并单独验证。首发可只提供通过实机测试的 Apple Silicon 版，发布说明只列出已测试的系统和架构。
- **核对最低系统版本。** [Tauri 配置](desktop/src-tauri/tauri.conf.json) 与构建脚本默认统一以 **macOS 13.0 (Ventura)** 为最低目标（`COTON_MACOS_MIN_VERSION=13.0` / `MACOSX_DEPLOYMENT_TARGET=13.0`）：[stage-sidecar.sh](desktop/scripts/stage-sidecar.sh) 会按 `macosx_13_0_*` 平台标签拉取兼容的 `av`、`numpy`（Intel 构建还会一并拉取兼容的 `opencv-python`）二进制轮子，避免引入仅限 macOS 14+ 的符号（如 `_AVCaptureDeviceTypeContinuityCamera`）；[verify-bundled-source.py](desktop/scripts/verify-bundled-source.py) 会在打包后通过 `otool -l` 和 `nm -u` 自动校验所有内置 Mach-O 二进制的 `minos <= 13.0`。请先在目标 Mac 上实测安装、媒体解码与导出，再声明支持范围。
- **核对版本。** 对照 `desktop/package.json`、`desktop/src-tauri/tauri.conf.json`、`desktop/src-tauri/Cargo.toml`、`pyproject.toml` 和 `pku_sync/__init__.py`，核实安装包、界面、Git 标签和发布页的版本。工作流从 `desktop/package.json` 读取 DMG 文件名中的版本号。
- **检查隐私。** 在不含个人配置的干净源码目录中运行 `python scripts/audit_macos_release.py`。需要可导入项目依赖的 Python 和 Node.js。该脚本会检查部分敏感文件名、特定密钥格式、换行符和代码构建条件，不能覆盖所有泄露方式。提交前仍要检查暂存文件、提交历史和最终分发包，排除真实 `.env`、Cookie、令牌、日志、个人课件和测试账号。只保留没有真实凭据的 `.env.example`。
- **审查签名。** 默认流程使用临时签名。构建时的 `codesign --verify` 用于检查签名完整性，不代表已有 Developer ID 签名或 Apple 公证。发布说明应标明该包实际的签名与公证状态，并附 [Apple 安全提示说明](https://support.apple.com/zh-cn/guide/mac-help/mh40616/mac)。

## 通过 GitHub Actions 构建

在 GitHub 上新建空仓库。下列 PowerShell 示例适用于尚未初始化 Git 的发布目录。先完成隐私检查，在源码根目录执行。已有仓库沿用原分支和远端即可。

```powershell
git init -b main
git add .github desktop docs licenses pku_sync scripts tests
git add .env.example .gitattributes .gitignore LICENSE pyproject.toml README*.md THIRD_PARTY_NOTICES.md uv.lock
git status --short
git diff --cached --stat
```

在本机审阅实际提交内容，确认无敏感数据、无遗漏文件后，将下方占位地址替换为自己的仓库地址再执行。

```powershell
git commit -m "Prepare Coton for macOS"
git remote add origin https://github.com/OWNER/REPOSITORY.git
git push -u origin main
```

1. 打开 **Actions → Build Coton macOS DMG Release → Run workflow**，选择要构建的分支。默认构建 Apple Silicon，可选 Intel 和额外的完整测试。具体触发条件和步骤见 [macos-package.yml](.github/workflows/macos-package.yml)。
2. 确认打包、内置 Python 检查、媒体回归和签名校验通过。在本次运行的 **Artifacts** 中下载 `Coton-macOS-Apple-Silicon-DMG`，如有需要再下载 `Coton-macOS-Intel-DMG`。
3. 分别解压到不同文件夹，各自包含 `Coton-版本号-架构.dmg` 和 `SHA256SUMS.txt`。两种架构的校验文件同名，请避免覆盖。**工作流只生成构建产物，用户下载页需另行发布。**

## 在 Mac 本地构建

准备 Xcode Command Line Tools、Rust、Node.js 和 npm、uv。在源码根目录执行以下命令。

```bash
bash scripts/build_macos_local.sh
```

输出位于 `dist/`。脚本按构建机架构选择 Apple Silicon 或 Intel。应用内含独立 Python 3.11 运行时和核心依赖，可选的本机转写组件和模型需要另行下载。

## 验证与发布

1. 在新的 macOS 用户账号或干净的测试机上，使用浏览器下载待发布的 DMG。检查首次打开时的系统提示、教学网扫码、模型配置、单讲转写、精细整理和 PDF 导出。测试账号和密钥只在自己的测试环境使用。
2. 重启，确认配置能复用。分别清除教学网登录凭据和各模型 Key，退出后检查测试目录里对应的 `.env` 字段是否为空。不要把配置文件、终端中的密钥值或未脱敏日志附在公开报告中。
3. 将所有准备发布的 DMG 放进同一个空目录，在该目录运行 `shasum -a 256 Coton-*.dmg > SHA256SUMS.txt`，确保每行只包含校验值和文件名。签名、公证或重新打包后要重新生成校验值。
4. 打开 **Releases → Draft a new release**，选择与构建提交对应的标签。上传验证过的 DMG 和统一的 `SHA256SUMS.txt`。仅小范围试用时可选择 **Pre-release**。发布后再从下载页核对附件和校验值。详见 [GitHub 发行版说明](https://docs.github.com/zh/repositories/releasing-projects-on-github/managing-releases-in-a-repository)。

### 首次发布说明模板

将方括号中的内容替换为本次实测结果，删除不适用的条目。请把凭据提示保留在发布页，便于直接下载的用户看到。

```markdown
## Coton [版本号] · macOS

在 Mac 上同步北大教学网课程，把课堂回放整理成带板书截图的讲义，并可导出 PDF。

- 实测环境为 [芯片型号和 macOS 版本]。
- 本次提供 [与附件一致的 DMG 文件名] 和 SHA256SUMS.txt。
- 签名与公证情况为 [填写实际状态]。
- 当前版本清除登录凭据时，若文件写入失败仍可能显示成功。请退出后检查配置文件。其他已知问题见 [已知限制和解决办法]。

下载与芯片匹配的 DMG，将 Coton 拖到「应用程序」。遇到系统安全警告、文件损坏或校验不符时请先停止，按照仓库首页的安装说明核查。

**登录前请注意**　应用会将学号和密码或登录 Cookie、你保存的 API Key 及可选 Notion Token 以明文写入本机 .env。应用会尝试限制文件权限，没有使用钥匙串。建议在个人 Mac 上扫码登录。扫码仍会保存 Cookie，请勿分享配置文件。

云端服务会收到处理所需的音频、图片或文字，并可能产生费用。请先确认课程资料允许上传。清除凭据和卸载方法见仓库首页「隐私与凭据」与「文件位置与卸载」。
```

## 存储与升级

| 内容 | macOS 桌面版位置与处理方式 |
| --- | --- |
| 新安装的配置和课程 | `~/Library/Application Support/Coton/` 下的 `.env` 和 `data/`。若已指定数据目录，继续使用用户指定的位置。 |
| 已有用户 | 检测到 `~/Coton/` 时继续从原目录读取和写入。升级不会移动原文件或复制整套课程。 |
| 启动日志 | `~/Library/Logs/Coton/panel.log`。启动时若超过 5 MiB，旧文件替换 `panel.log.1`。指定独立配置目录时，日志保存在该目录。 |
| 可选本地语音识别 | 默认在 `~/Library/Application Support/Coton/Whisper/` 按处理器架构与 Python 版本安装组件。模型下载到该目录的 `models/hub/`。辅助缓存使用 `~/Library/Caches/Coton/`。指定 `PKU_DESKTOP_DATA_DIR` 时，组件及缓存跟随独立配置目录。 |
| 录播视频 | 启用本地保存后，同盘优先使用硬链接。跨盘导出需先在两个磁盘上留出空间。程序校验文件大小和 SHA-256 后，才用指向导出文件的符号链接替换内部副本。 |
| 安装包 | 用户自己管理下载的 DMG 和已挂载的磁盘映像。Coton 不再扫描下载目录或自动弹出映像。 |

可在 Finder 中按 ⌘⇧G 输入上述路径。旧版日志、已下载的 DMG 和其他程序共用的 Hugging Face 缓存保持原状。卸载应用前，可在模型配置页卸载专用 Whisper 组件并确认删除下载的模型。旧版本保存在全局缓存中的模型不会自动搬移。第一次使用新版独立模型目录时可能需要重新下载。

保存到移动硬盘后，播放或重新处理录像时需保持硬盘在线。复制、校验或创建链接失败时，课程目录中的原件会保留。程序不会用当前录像覆盖同名但内容不同的文件。切换保存目录仅影响后续新导出。已有的两份相同录像在该讲下次执行导出且校验一致时合并，升级时不会批量改写旧录像。删除单讲时，缺少归属记录的旧外部文件会保留。

精编笔记成功保存后，每讲首先保留笔记、历史版本和动态配图引用的全部抽帧，再选择最多 6 张不重复的备用图，合计软上限 16 张。只生成基础笔记、读取已有结果或精编失败时不裁剪。后续重新精编可选择的备用图片会减少。

## 构建时测量

默认在签名前清理独立 Python 副本中的标准库测试、开发头文件、静态库、重复字节码及部分示例和测试。保留 pip、动态库、证书、字体和运行期依赖。构建日志中的 `Python runtime` 一行给出裁剪前后的文件字节数。最终应用和 DMG 的大小应分别实测。可用 `COTON_PRUNE_RUNTIME=0 bash scripts/build_macos_local.sh` 在相同架构和锁文件下构建对照版本。两种构建都会检查打包后的解释器、音视频功能和应用签名。
