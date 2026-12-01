# Anima Cockpit（Anima 驾驶舱）

<p align="center">
  <strong>面向本地 ComfyUI 局域网出图的极简手机端驾驶舱</strong><br/>
  ~30 KB 零 Gradle 原生 Android 壳 · 桌面/手机共享抽卡池 · 相册级全屏看图 · 朋友独立隔离空间
</p>

<p align="center">
  <a href="https://github.com/hirohana77/Anima-Cockpit/releases"><img alt="Release" src="https://img.shields.io/github/v/release/hirohana77/Anima-Cockpit?style=flat-square&color=4f6ef7" /></a>
  <img alt="Android" src="https://img.shields.io/badge/Android-7.0%2B%20(API%2024)-3ddc84?style=flat-square" />
  <img alt="APK Size" src="https://img.shields.io/badge/APK-~30%20KB%20(Zero%20Gradle)-6366f1?style=flat-square" />
  <a href="./LICENSE"><img alt="License" src="https://img.shields.io/badge/License-MIT-0ea5e9?style=flat-square" /></a>
</p>

---

## 界面预览

<table>
  <tr>
    <td align="center" width="25%">
      <img src="./docs/screenshots/01-pool-light.png" alt="抽卡首页" width="100%" /><br/>
      <sub><b>抽卡首页（浅色）</b><br/>实时状态 · 配方微标签 · 双列卡池</sub>
    </td>
    <td align="center" width="25%">
      <img src="./docs/screenshots/02-viewer-dark.png" alt="全屏手势看图器" width="100%" /><br/>
      <sub><b>全屏手势看图（深色）</b><br/>4K/原图切换 · 无缝切图 · 隐藏状态栏</sub>
    </td>
    <td align="center" width="25%">
      <img src="./docs/screenshots/03-craft-light.png" alt="配方工作台" width="100%" /><br/>
      <sub><b>配方工作台</b><br/>画幅/批量 · 提示词/服装库 · LoRA</sub>
    </td>
    <td align="center" width="25%">
      <img src="./docs/screenshots/04-gallery-light.png" alt="本地分类图库" width="100%" /><br/>
      <sub><b>本地分类图库</b><br/>我的/朋友分栏 · 4K 筛选 · 抽同款</sub>
    </td>
  </tr>
</table>

> 界面使用 Material 3 设计语言，完整支持**浅色 / 深色主题切换**与原生状态栏/导航栏融合。（演示截图采用模拟风景色卡填充，不含真实生成图）

---

## 3 分钟快速上手

### 第 1 步：安装 ComfyUI 插件并开启局域网监听

1. 将本仓库中的 `comfyui-plugin/AnimaCardPool` 整个文件夹复制到你的 `ComfyUI/custom_nodes/` 目录下。
2. 启动 ComfyUI 时开启局域网监听参数（若使用绘世/秋叶启动器，在「启动参数」中勾选「局域网访问」或追加以下参数）：
   ```bash
   python main.py --listen 0.0.0.0 --port 8188
   ```
3. 查看电脑的局域网 IP（Windows 命令行执行 `ipconfig`，查看 `IPv4 地址`，通常形如 `192.168.1.100`）。

### 第 2 步：安装 Android App 并连接

1. 前往 **[Releases](../../releases)** 下载最新版的 `AnimaCockpit.apk`（主人版，约 30 KB）并安装到手机。
2. 确保手机与电脑处于**同一 Wi-Fi**。首次打开 App 若未自动连通，点击页面中的 **「修改地址」**（或右上角 `⋮` → 连接设置）：
   - 直接输入电脑局域网 IP（如 `192.168.1.100`，App 会自动补全 `:8188/anima-mobile`）；
   - 或填写完整地址 `http://192.168.1.100:8188/anima-mobile`。
3. 保存后看到顶部绿色胶囊显示 **「已连接 · 空闲」** 即连接成功。

> **免安装体验**：也可以直接在手机浏览器打开 `http://<电脑局域网IP>:8188/anima-mobile`；使用原生 APK 可额外获得**隐藏状态栏真全屏看图、分层侧滑返回与系统直下载**体验。

### 第 3 步：日常操作速查

1. **调配方**：底部切到 **「配方」**，选择画幅比例（`9:16` / `2:3` / `1:1` / `16:9`）、单次抽卡张数、提示词/角色/服装库与 LoRA 配方（与桌面端实时同步）。
2. **一键抽卡**：回到 **「抽卡」**，点右下角 **「立即抽卡」**；顶栏状态胶囊实时显示进度，点击可放大看采样过程。
3. **挑图与 4K 放大**：
   - **长按任意卡片**进入批量多选，底部一键 **留档原图 / 4K 放大 / 删除**；
   - **单击卡片**打开全屏看图器，支持原生相册级手势：

| 手势 / 操作 | 效果 |
| --- | --- |
| **左右滑动** | 三槽位 1:1 跟手无缝切图，后台 GPU 解码升级高清原图，零闪烁 |
| **单击画面** | 切换纯黑沉浸模式（同步隐藏上下栏与手机系统栏） |
| **双击 / 双指捏合** | 定点 2.5× 缩放 / 双指最高 5× 自由缩放与拖拽 |
| **上滑 / 点右上 `i`** | 拉起详情抽屉，查看分辨率、Seed、LoRA 与完整提示词并一键复制 |
| **下拉画面** | 跟手缩放淡出关闭看图器 |

4. **图库复用**：底部切到 **「图库」** 可按日期 / `4K` / 画幅检索历史成品，点开大图支持 **复制提示词** 或 **一键「抽同款」**。

---

## 进阶：朋友独立隔离空间（`:8199` 访客模式）

想把自己的显卡算力借给朋友抽卡，又不想暴露个人图库与 ComfyUI 桌面后台？插件内置了独立隔离的 **朋友访客网关（默认端口 `:8199`）**：

| 能力项 | 主人空间（`:8188`） | 朋友隔离空间（`:8199`） |
| --- | --- | --- |
| **抽卡池 & 配置** | 主卡池 `#1`（与桌面同步） | 独立卡池 `#2` & 独立配置 |
| **输出保存目录** | `output/图片/Anima/ANIMA12/` | `output/图片/Anima/Friends/` |
| **本地图库访问** | 可看「全部 / 我的 / 朋友」 | **彻底屏蔽**（路由不注册） |
| **ComfyUI 后台与实时预览** | 完全可用 | **彻底屏蔽**，不泄漏主人采样画面 |
| **配方与收藏修改** | 可读写 | 仅只读使用，不可改动主人偏好 |

### 开启步骤

1. **主机端配置**：打开主人版 App 右上角 `⋮` → **「朋友入口管理」**，确认 `:8199` 访客服务已开启，可按需设置**访问口令**与单次最大抽卡张数（热生效，免重启）。
2. **网络互通与防火墙锁定（推荐）**：
   - 局域网内直接给朋友 `http://<电脑IP>:8199/anima-mobile`；
   - 异地联机推荐使用 **EasyTier / Tailscale** 虚拟组网，并在主机以管理员 PowerShell 运行插件自带的隔离脚本，封锁虚拟网段访问 `:8188`、仅放行 `:8199`：
     ```powershell
     .\comfyui-plugin\AnimaCardPool\lock_easytier_firewall.ps1 -EasyTierSubnet "10.126.126.0/24"
     ```
3. **朋友端安装**：在 **[Releases](../../releases)** 下载 **`AnimaCockpit_Friend.apk`**，修改地址填入你的 `:8199` 服务地址即可使用。

---

## 常见问题（FAQ）

- **Q：提示「未连上 ComfyUI」或连接超时？**
  - 确认启动命令带 `--listen 0.0.0.0`；确认手机和电脑在同一局域网（路由器未开 AP 隔离）；检查 Windows 防火墙是否放行了 TCP `8188`（朋友版为 `8199`）入站。
- **Q：重启 ComfyUI 后部分历史卡片消失了？**
  - 一采临时图位于 ComfyUI `temp/` 目录，重启会自动清空。前端已默认屏蔽失效的临时空卡，**已点击「留档」的原图与已生成的 4K 成品会永久保留**在 `output/` 中不受影响。
- **Q：更新插件前端页面需要重装 APK 吗？**
  - **不需要**。App 壳仅负责原生能力与连接管理，页面实时从你的电脑加载；更新 `mobile/index.html` 后手机端刷新即可生效。
- **Q：下载的 4K 原图保存在手机哪里？**
  - 通过 Android 系统 `DownloadManager` 无损保存至手机系统 **`Download/`（下载）** 目录，相册会自动扫描显示。

---

## 目录结构

```text
Anima-Cockpit/
├── .github/workflows/release-apk.yml   # GitHub Actions 自动编译签名与发布双版本 Release
├── docs/screenshots/                   # README 演示截图
├── android/                            # 原生 Android App 源码（零 Gradle，纯命令行直编）
│   ├── AndroidManifest.xml
│   ├── build.sh                        # Linux / macOS / CI 构建脚本（支持 owner / friend）
│   ├── build.ps1                       # Windows PowerShell 构建脚本（支持 owner / friend）
│   ├── res/
│   └── src/com/anima/cockpit/
└── comfyui-plugin/
    └── AnimaCardPool/                  # ComfyUI 自定义节点与移动端双空间服务端
        ├── __init__.py
        ├── nodes.py
        ├── mobile_server.py            # 主空间 (:8188) 与任务组装/WebSocket 镜像
        ├── friend_gateway.py           # 朋友独立隔离网关 (:8199)
        ├── gallery_api.py              # 本地分类图库增量索引、WebP 缩略图与 PNG 元数据解析
        ├── lock_easytier_firewall.ps1  # Windows 防火墙隔离脚本（可选）
        ├── mobile_templates.json
        ├── js/card_pool.js
        └── mobile/index.html           # Material 3 移动端单文件 Web UI
```

---

## 从源码构建 APK（零 Gradle）

无需安装 Android Studio 或 Gradle，仅需 **JDK 17** 与 **Android SDK**（`build-tools;34.0.0`、`platforms;android-34`），约 **15 秒**即可直出签名 APK：

### Linux / macOS
```bash
export ANDROID_HOME=/path/to/android-sdk

# 编译主人版（默认）→ android/build/AnimaCockpit.apk
EDITION=owner bash android/build.sh

# 编译朋友访客版 → android/build_friend/AnimaCockpit_Friend.apk
EDITION=friend DEFAULT_URL="http://10.126.126.1:8199/anima-mobile" bash android/build.sh
```

### Windows (PowerShell)
```powershell
$env:ANDROID_HOME = "C:\path\to\android-sdk"

# 主人版
.\android\build.ps1 -Edition owner

# 朋友访客版
.\android\build.ps1 -Edition friend -DefaultUrl "http://10.126.126.1:8199/anima-mobile"
```

如需使用正式签名证书，通过环境变量传入即可（未配置时自动生成临时测试签名）：
`ANDROID_KEYSTORE_PATH` / `ANDROID_KEY_ALIAS` / `ANDROID_STORE_PASS` / `ANDROID_KEY_PASS`。

---

## 自动发版（GitHub Actions）

- 推送代码到 `main` 或发起 PR 时，自动编译校验主人版与朋友版 APK 并上传构建产物；
- 推送 `v*` 标签（如 `git tag -a v1.0.6 -m "v1.0.6" && git push origin v1.0.6`）时，自动使用仓库私有 Secrets 签名打包 `AnimaCockpit-<tag>.apk`、`AnimaCockpit_Friend-<tag>.apk` 与 `SHA256SUMS.txt` 并发布至 GitHub Releases。

---

## License

[MIT](./LICENSE)
