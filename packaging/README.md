# Windows 打包（Nuitka + Inno Setup）

本目录只放打包资产，不含应用逻辑；应用运行/开发说明见仓库根目录 [README.md](../README.md)。

| 文件 | 用途 |
|---|---|
| `build_windows.ps1` | Windows 本地/CI 构建：Nuitka standalone → `dist/AncientBookDeskew.dist/`，可选 `-Installer` 继续编译安装包 |
| `installer.iss` | Inno Setup 6 脚本：安装包（开始菜单/桌面快捷方式、卸载、版本号） |
| `app.ico` | 应用与安装包图标（16–256 多尺寸） |
| `ci/github-actions-build-windows.yml.template` | CI 参考模板（仓库平台未定，**不放在 `.github/`**，按实际平台改写后启用） |

## 1. 前置条件（Windows 10/11 x64）

| 项 | 版本 | 说明 |
|---|---|---|
| Python | **3.11.x 64 位** | 项目目标运行时；3.12/3.13 未做验证 |
| Nuitka | **≥ 2.4**（推荐最新 2.x） | 使用 `--windows-console-mode`、`pyside6` 插件 |
| 依赖 | `requirements.txt` | PySide6 / opencv-python-headless / numpy / Pillow |
| C 编译器 | MSVC 2022 Build Tools（推荐）或 MinGW64 | 无 MSVC 时 Nuitka 会提示下载 MinGW（`--assume-yes-for-downloads` 已开启） |
| Inno Setup | **6.3+** | 仅 `-Installer` 需要；`ArchitecturesAllowed=x64compatible` 需 6.3 及以上 |

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install -U nuitka zstandard ordered-set
```

> `zstandard` / `ordered-set` 是 Nuitka 的常用依赖（onefile 压缩与编译加速），一并安装可避免 CI 反复下载。
> Nuitka 的编译缓存位于 `%LOCALAPPDATA%\Nuitka\Nuitka\Cache`（命令行无 `--cache-dir` 选项），CI 可缓存该目录加速。

## 2. 本地构建

```powershell
# 只构建 standalone 目录（dist\AncientBookDeskew.dist\AncientBookDeskew.exe）
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1

# 构建前先跑 56 项测试，再出安装包
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -WithTests -Installer

# 换 Python 解释器 / 指定版本号 / 指定 ISCC 路径
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 `
  -PythonExe "C:\Python311\python.exe" -Version 1.0.1 `
  -ISCC "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" -Installer
```

产物：

```text
dist\
  AncientBookDeskew.dist\        # standalone 目录（整目录可压缩分发）
    AncientBookDeskew.exe
  nuitka-report.xml              # 依赖/体积诊断报告
  installer\
    AncientBookDeskew-1.0.0-setup.exe
```

脚本会打印 exe/安装包的**大小与 SHA-256**，并在构建后做一次 3 秒启动冒烟（起不来会给 WARN）。

### 版本号来源

- 单一来源：`core/io/sidecar.py` 的 `APP_VERSION`（当前 `1.0.0-mvp`）。
- 脚本自动去掉 `-mvp` 之类后缀并补足 4 段（`1.0.0.0`）写入 exe 文件属性与安装包 `VersionInfo`。
- 发版时只改 `APP_VERSION`，或显式传 `-Version 1.1.0` 覆盖。

## 3. CI 构建

1. 复制 `ci/github-actions-build-windows.yml.template` 到平台的 workflow 目录（GitHub 为 `.github/workflows/build-windows.yml`），按平台改写触发条件与产物上传。
2. Runner 需 `windows-2022`（自带 MSVC 2022 Build Tools 与 Python 3.11）。
3. 步骤对应关系：`setup-python 3.11 x64` → `pip install -r requirements.txt -r requirements-dev.txt nuitka zstandard ordered-set` → `choco install innosetup --no-progress -y` → `pwsh packaging/build_windows.ps1 -WithTests -Installer` → 上传 `dist/AncientBookDeskew.dist`（zip）与 `dist/installer/*.exe`。
4. 打 tag（如 `v1.0.0`）时模板会创建 Release 并附带安装包；非 tag 构建只上传 artifact。

## 4. 已知限制 / 未验证项

- **必须在 Windows 上构建**：Nuitka 不支持从 Linux/macOS 交叉编译出 Windows 可执行文件；本目录脚本在 Linux 环境下**只做了语法与文件引用检查**，实际构建需在 Windows 或 CI 上执行。
- **未做代码签名**：`AncientBookDeskew.exe` 与安装包未签名，首次运行可能出现 SmartScreen/杀软提示；正式分发建议购买证书后用 `signtool` 或 Inno 的 `SignTool` 指令签名。
- **体积**：PySide6 + OpenCV + NumPy 的 standalone 目录通常在 150–300 MB 量级，安装包经 lzma2 压缩后约 60–120 MB；如需减小可后续评估 `--onefile`（启动更慢）或裁剪 Qt 插件。
- **安装向导语言**：Inno Setup 6 官方不含简体中文语言文件，默认使用英文向导（应用名、快捷方式、卸载项均为中文）。若已安装非官方中文语言包，按 `installer.iss` 的 `[Languages]` 注释替换一行即可切换。
- **用户数据位置**：设置与日志写在 `%APPDATA%\FengZheng\AncientBookDeskew\`（Qt `AppConfigLocation`/`AppDataLocation`），卸载**不会**删除，重装可继续使用；需要清空时手动删除该目录。
- **多页 TIFF / PDF**：见应用已知限制（PDF 导入会明确报 `E_IMPORT_UNSUPPORTED`），打包不改变这些行为。
- **CI 模板未在本仓库执行过**：模板中的 `actions/*` 版本与缓存策略需按目标平台确认后再启用。

## 5. 常见问题

| 现象 | 处理 |
|---|---|
| 运行时报 `ImportError: DLL load failed while importing cv2` | 追加 `--include-package-data=cv2`（或 `--include-package=cv2`）后重编 |
| 启动即退出、无窗口 | 用 `--windows-console-mode=force` 临时构建带控制台版本看报错；检查 `dist\AncientBookDeskew.dist` 内是否有 `PySide6\plugins\platforms\qwindows.dll` |
| 杀软误报 | 未签名可执行文件的常见现象；正式分发前签名，或向厂商提交误报 |
| Nuitka 下载 MinGW 很慢 | 安装 VS 2022 Build Tools（含 C++ 工作负载）后重试，默认优先使用 MSVC |
| 想缩小体积 | 先看 `dist\nuitka-report.xml` 里体积最大的模块；不要盲目 `--onefile`（启动会明显变慢） |

## 6. 安装包行为

| 项 | 值 |
|---|---|
| 安装目录 | `C:\Program Files\AncientBookDeskew`（需管理员权限） |
| 快捷方式 | 开始菜单（程序 + 使用说明 + 卸载）、桌面（可选，默认勾选） |
| 卸载 | 控制面板/设置 → 应用；保留用户设置与日志 |
| 最低系统 | Windows 10 x64（`MinVersion=10.0`，仅 64 位） |
| 安装后 | 可选直接启动应用 |
