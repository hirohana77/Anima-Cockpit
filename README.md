# Anima Cockpit（Anima 驾驶舱）

面向本地 **ComfyUI** 局域网出图的轻量级手机端驾驶舱，包含：

- **`android/`**：极简原生 Android WebView 壳（~29 KB，零 Gradle / 零第三方 SDK，纯命令行直编），提供原生侧滑分层返回、状态栏/导航栏主题融合、真全屏看图器（自动隐藏状态栏与挖孔避让）以及系统下载管理。
- **`comfyui-plugin/AnimaCardPool/`**：ComfyUI 配套插件，提供桌面端与移动端共享抽卡池、远程 4K 放大队列、实时采样预览、本地分类相册流（支持读取 PNG 内嵌提示词与“抽同款”）以及响应式移动端 Web UI。

---

## 核心特性

### 1. 手机端抽卡驾驶舱（Web UI + ComfyUI 后端）
- **共享抽卡池**：桌面端与手机端实时同步（WebSocket），支持批量勾选、留档原图、4K 放大、批量删除与失效缓存自动过滤。
- **实时状态胶囊 & 采样预览**：顶栏实时反映队列执行状态与采样缩略图，可点击放大查看采样过程。
- **抽卡配方与角色控制**：内置画幅比例、张数、LoRA 配方组、按作品分类检索角色及预设皮肤切换。
- **本地分类图库**：增量扫描输出目录，按日期/规格（4K/2K/原图）/画幅比例筛选，支持解析 PNG 内嵌提示词并一键复制或抽同款。
- **相册级全屏手势看图器**：
  - 跟随全局浅色/深色主题，单击切换纯黑沉浸模式；
  - 三槽位横向 1:1 跟手无缝轮播，后台 GPU 解码升级高清原图，切图零闪烁；
  - 支持定点双击 2.5× 缩放、双指 5× 限位缩放、下拉跟手淡出关闭、上滑展开元数据详情抽屉。

### 2. 轻量原生 Android App（`AnimaCockpit.apk`）
- **极简体积**：最终签名 APK 仅约 **29 KB**，最低支持 **Android 7.0（API 24）**，适配至 **Android 14/15（API 34+）**。
- **原生体验**：
  - 浅/深色状态栏与底部导航栏动态融合，持久化主题消除冷启动闪黑；
  - 看图器自动隐藏系统状态栏并延伸至挖孔屏边缘，精准透传安全区域给前端；
  - 分层返回手势（详情抽屉 → 看图器 → 底部弹窗 → 取消多选 → 返回首页 → 双击退出）；
  - 系统 `DownloadManager` 原图/4K 无损下载，自动净化特殊字符文件名。

---

## 目录结构

```text
Anima-Cockpit/
├── .github/workflows/release-apk.yml   # GitHub Actions 自动编译签名与发布 Release
├── android/                            # 原生 Android App 源码（纯命令行直编）
│   ├── AndroidManifest.xml
│   ├── build.sh                        # Linux / macOS / CI 构建脚本
│   ├── build.ps1                       # Windows PowerShell 构建脚本
│   ├── res/
│   └── src/com/anima/cockpit/
└── comfyui-plugin/
    └── AnimaCardPool/                  # ComfyUI 自定义节点与移动端服务端
        ├── __init__.py
        ├── nodes.py
        ├── mobile_server.py
        ├── gallery_api.py
        ├── mobile_templates.json
        ├── js/card_pool.js
        └── mobile/index.html
```

---

## 快速开始

### 第一步：安装 ComfyUI 插件
1. 将本仓库中的 `comfyui-plugin/AnimaCardPool` 文件夹复制到你的 `ComfyUI/custom_nodes/` 目录下。
2. 启动 ComfyUI 时开启局域网监听参数（例如 `--listen 0.0.0.0 --port 8188`）。
3. 在同一 Wi-Fi 下的手机或电脑浏览器中打开 `http://<你的电脑局域网IP>:8188/anima-mobile` 即可直接访问。

### 第二步：安装 Android App（推荐）
1. 前往本仓库的 **[Releases](../../releases)** 页面下载最新的 `AnimaCockpit-v*.apk` 并安装。
2. 首次打开 App 时，若默认地址未连通，点击页面中的 **「修改地址」**（或右上角菜单 → 连接设置），输入你的电脑局域网 IP（如 `192.168.1.100`）或完整地址 `http://192.168.1.100:8188/anima-mobile` 即可。

---

## 从源码构建 APK（零 Gradle）

无需安装 Android Studio 或 Gradle，仅需 **JDK 17** 与 **Android SDK**（含 `build-tools;34.0.0`、`platforms;android-34`）：

### Linux / macOS
```bash
export ANDROID_HOME=/path/to/android-sdk
bash android/build.sh
```

### Windows (PowerShell)
```powershell
$env:ANDROID_HOME = "C:\path\to\android-sdk"
.\android\build.ps1
```

若要使用自己的正式发布签名，设置环境变量即可（未设置时自动生成临时测试签名）：
- `ANDROID_KEYSTORE_PATH`
- `ANDROID_KEY_ALIAS`
- `ANDROID_STORE_PASS`
- `ANDROID_KEY_PASS`

---

## 自动发版（GitHub Actions）

本仓库通过 `.github/workflows/release-apk.yml` 实现全自动透明构建与发版：
- 推送代码到 `main` 或发起 PR 时，自动编译验证 APK 并上传构建产物；
- 推送 `v*` 版本标签（例如 `git tag v1.0.5 && git push origin v1.0.5`）时，自动使用仓库私有 Secrets 中的签名证书打包 `AnimaCockpit-<tag>.apk` 与 `SHA256SUMS.txt` 并发布到 GitHub Releases。

---

## License

[MIT](./LICENSE)
