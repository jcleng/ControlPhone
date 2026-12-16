# ControlPhone Flatpak 打包

将 Linux 版 ControlPhone（Python + PySide6 + PyAV）打包为 Flatpak。**不需要编译 Qt / FFmpeg**：
使用 freedesktop 25.08 runtime 自带的 Python 3.13，直接安装 PySide6-Essentials、PyAV、numpy 的
官方预编译 wheel；adb、scrcpy-server、recovery helper、键盘 APK 一并打进 `/app`。

## 文件

| 文件 | 说明 |
|---|---|
| `io.github.jcleng.ControlPhone.yaml` | Flatpak manifest（运行时 `org.freedesktop.Platform//25.08`） |
| `controlphone-wrapper` | 启动脚本：设置 `PYTHONPATH`、`ADB`、可写数据目录后启动 `python3 -m controlphone` |
| `io.github.jcleng.ControlPhone.desktop` | 桌面入口 |
| `io.github.jcleng.ControlPhone.metainfo.xml` | AppStream 元数据 |
| `icons/io.github.jcleng.ControlPhone.{png,svg}` | 图标 |

App ID 暂用 `io.github.jcleng.ControlPhone`（按仓库地址 `github.com/jcleng/ControlPhone` 取）。
如果要改名，记得同时改 manifest 的 `id`、desktop / metainfo 文件名与内容、wrapper 里没有引用 app id。

## 依赖来源（已固定版本与 SHA-256）

- Runtime/SDK：`org.freedesktop.Platform//25.08`、`org.freedesktop.Sdk//25.08`
  （自带 Python 3.13、xcb/xkbcommon/wayland/glvnd、DejaVu 等基础字体）
- wheel（安装到 `/app/lib/python3.13/site-packages`）：
  - `PySide6-Essentials 6.12.1`（QtCore/QtGui/QtWidgets 与 Qt 库、xcb+wayland 插件）
  - `shiboken6 6.12.1`
  - `av 19.1.0`（自带 FFmpeg 库，H.264 解码）
  - `numpy 2.5.5`
- 字体：Noto Sans CJK Regular（简体/繁体中文兜底；拉丁/越南语由 runtime 自带 DejaVu 覆盖）
- `scrcpy-server` v5.0：官方 release `scrcpy-server-v5.0`（SHA-256 `26cbc9ad…`，与官方 `SHA256SUMS.txt` 一致）
- `adb`：Google Android platform-tools `r37.0.3` Linux zip（固定版本 URL，解压出 `adb`）
- 仓库内资源：`linux/controlphone/`、`public/js/lang/`、`native/recovery/cprec-arm64|cprec-arm`、
  `native/keyboard/ControlPhoneKeyboard.apk`、`LICENSE`

manifest 的 `controlphone` 模块用 `type: dir` 指向本仓库根目录（`flatpak/..`），并用 `skip` 排除
`.git`、`linux/.venv`、`linux/tests`、`data`、`vendor` 等；因此 **直接在仓库里构建即可**，改完代码重新
构建就会带上最新代码。若要把 flatpak 目录拆成独立仓库（像 `savagewind-flatpak` 那样），把
`- type: dir` 改成 git source 指向 ControlPhone 仓库即可，其它不用动。

## 构建（在宿主机执行）

```bash
# 1. 如未添加 flathub 源
flatpak remote-add --if-not-exists --user flathub https://flathub.org/repo/flathub.flatpakrepo

# 2. 安装 runtime 与 SDK（25.08）
flatpak install --user flathub org.freedesktop.Platform//25.08 org.freedesktop.Sdk//25.08

# 3. 在 ControlPhone 仓库根目录执行。
#    两个常见环境问题：
#    a) --state-dir 默认是当前目录下的 .flatpak-builder；flatpak-builder 要求
#       state-dir、build-dir、--repo 在同一文件系统，否则报
#       "The state dir ... is not on the same filesystem as the target dir"。
#       → 把三者都放 /tmp 下（下面命令已处理）。
#    b) 某些环境（如 NixOS 或 fuse 受限环境）下 fusermount3 无法挂载 rofiles-fuse，
#       报 "failed to access mountpoint ... Permission denied" / "Failure spawning
#       rofiles-fuse" → 加 --disable-rofiles-fuse 跳过 rofiles-fuse（不影响打包结果）。
flatpak-builder --force-clean --user --install-deps-from=flathub \
  --disable-rofiles-fuse \
  --state-dir=/tmp/controlphone-state \
  --repo=/tmp/controlphone-repo /tmp/controlphone-build \
  flatpak/io.github.jcleng.ControlPhone.yaml

# 4. 本地安装并运行（同样带 --state-dir 与 --disable-rofiles-fuse）
flatpak-builder --user --install --force-clean \
  --disable-rofiles-fuse \
  --state-dir=/tmp/controlphone-state /tmp/controlphone-build \
  flatpak/io.github.jcleng.ControlPhone.yaml
flatpak run io.github.jcleng.ControlPhone

# 也可以在仓库内直接构建（build-dir / .flatpak-builder 已在 manifest 的 skip 里）：
# flatpak-builder --user --install --force-clean --disable-rofiles-fuse \
#   build-dir flatpak/io.github.jcleng.ControlPhone.yaml

# 可选：打成单文件包分发
flatpak build-bundle /tmp/controlphone-repo /tmp/ControlPhone.flatpak \
  io.github.jcleng.ControlPhone
```

## 沙箱权限与行为

- `--socket=x11 --socket=wayland --share=ipc`：X11 与 Wayland 都可用。
- `--device=dri`：GPU/OpenGL。
- `--device=all`：访问 `/dev/bus/usb`，使沙箱内的 `adb` 能发现 USB 手机。
- `--share=network`：WiFi / 无线调试 ADB、LAN 扫描、访问 `127.0.0.1:5037` 的 adb server。
- `--filesystem=home`：QFileDialog 选 APK/文件、选择截图目录、导入旧版 `config.json`。
- 数据目录：`~/.var/app/io.github.jcleng.ControlPhone/data/controlphone/`（`config.json`、`linux-ui.json`、`logs/`、`uploads/`）。截图默认在 `~/.var/app/io.github.jcleng.ControlPhone/data/screenshots/`。
- wrapper 会把宿主机的 `~/Downloads`、`~/Desktop`、`~/Documents`、`~/Pictures` 软链到沙箱私有 home（若对应目录存在且尚未存在），方便 Qt 文件对话框和“导入旧数据”。

### adb 说明

- 沙箱内使用随包自带的 `adb`（`/app/bin/adb`），不会调用宿主 `/usr/bin/adb`。
- 如果宿主机已经运行着 adb server（同一 127.0.0.1:5037），自带 adb 会直接连它；若两者版本不一致，adb 客户端可能会重启该 server（标准 adb 行为）。建议先 `adb kill-server` 再启动 Flatpak 版，让包内 adb 统一管理。
- USB 真机需要宿主机已装好 adb udev 规则（普通 adb 能用即可），并确认 `flatpak override --show io.github.jcleng.ControlPhone` 中 `--device=all` 生效。
- 之前连接过的 WiFi ADB 设备（如 `127.0.0.1:5555`）在 `--share=network` 下可直接用。
- adb 密钥在沙箱私有 home：`~/.var/app/io.github.jcleng.ControlPhone/.android/`，不会改动宿主 `~/.android`。

## 已知限制（首版 manifest）

- 不含 `scrcpy` 桌面程序本体，因此右键菜单里的“Mở bằng scrcpy gốc”和“Chế độ OTG (scrcpy)”在沙箱内不可用（会提示未找到 scrcpy）；主界面的 Python scrcpy-server 会话、网格/放大、控制都不受影响。需要时可在 manifest 增加 scrcpy 二进制模块，或在宿主机单独用 scrcpy。
- 只提供 x86_64 预编译 wheel；aarch64 需要改 wheel 文件名/SHA（仓库里 PySide6-Essentials 6.12.1 有 aarch64 wheel，av/numpy 也可选）。
- 旧数据自动发现逻辑已适配 Flatpak：`dataimport.find_previous` 同时扫描沙箱 `$HOME` 和 passwd 里的宿主 home；首次启动且数据目录为空时会询问是否导入，也可在设置里手动选 `config.json`。
- Flatpak 的 `--filesystem=home` 是为了文件选择/旧数据导入方便；更严格可用 portal，但当前 Qt 的非原生文件对话框在无 home 权限时看不到宿主文件。
