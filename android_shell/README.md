# 大焱资料管理系统 PDA 客户端（android_shell）说明文档

## 1. 概述

本工程是一个极简 Android WebView 壳，用来把内网的 BOM3 系统页面（`/material/inbound`）装进 APK 里，并**补上网页本身做不到的原生能力**：接收优博讯等 PDA 扫描头的 Intent 输出。

背景：扫描器使用「Intent 输出」时，条码是发在 Android Intent（广播 / 启动 Activity）里的，网页 JS 无法监听原生广播；通用打包工具（如 lw.Web2Android）没有原生桥，因此扫码永远不会生效。本壳在原生层接收扫描结果后调用网页里的约定函数，网页侧逻辑原样复用。

- 包名：`com.bom3.shell`
- 最低系统：Android 6.0（API 23），目标版本 API 34
- 当前版本：versionCode 10 / versionName 1.7.0
- 体积：约 321 KB

## 2. 功能特性

| 功能 | 说明 |
|---|---|
| Intent 扫码接收 | 动态注册 4 个常见扫描广播 Action，同时 Manifest 挂 `ACTION_DECODE_DATA`，广播/启动 Activity 两种输出方式都能收 |
| 条码字段兜底 | 优先 `barcode_string`，其次 `barcode`、`SCAN_BARCODE1`、`data` 等，最后遍历全部字符串 extra，兼容不同固件 |
| 扫码注入 | 收到条码后调用网页 `window.__bomPdaScan(条码)`，复用网页的 P/N 截取、去重、查询、核对面板 |
| 原生去重 | 800ms 内同码只处理一次，避免广播与 Activity 双通道重复触发 |
| 断点缓存 | 页面未加载完成时先暂存条码，`onPageFinished` 后自动补发 |
| 启动页 | 原生启动页（logo + 应用名 + 进度），页面加载完成后淡出，最少停留 700ms |
| 键盘模拟兜底 | 扫描器改回键盘模式也能用（网页侧有全局按键捕获，不依赖输入框焦点） |
| 文件下载 | 站内 GET 下载链接走系统 DownloadManager，自动带登录 Cookie |
| Blob 导出保存 | 页面「fetch → Blob → a.download」导出的 Excel/CSV/ZIP，经 JS 桥分块交给原生写入「下载/BOM3」，解决 WebView 点导出无反应 |
| 在线更新 | 启动/回到前台时按 6 小时周期请求服务端 `/api/app/version`，发现新版本弹窗提示，下载后校验 MD5 并拉起系统安装器 |
| 拍照识别 | `<input type="file">` 走系统图片选择/相机，供无摄像头的 http 环境使用 |
| 会话保持 | Cookie 持久化，切后台再回来不用重新登录 |
| 基础交互 | 返回键回退网页，实体菜单键修改服务器地址，作业期间不熄屏 |
| 底部快捷栏 | 4 个可自定义入口（单击跳转、长按改名改路径）+ 刷新按钮，任何页面都在 |

## 3. 目录结构

```
android_shell/
├─ assets/
│  ├─ logo.png                 # 应用图标源图（任意尺寸，脚本自动补方形并生成各密度）
│  └─ splash.png               # 可选：启动页主图，没有则用 logo.png
├─ app/src/main/
│  ├─ AndroidManifest.xml      # 包名、权限、版本号、启动扫描 intent-filter
│  ├─ java/com/bom3/shell/
│  │  ├─ MainActivity.java     # 全部逻辑：WebView、扫码接收、启动页、下载、地址配置、在线更新
│  │  └─ ApkProvider.java      # 最小 ContentProvider，把更新包以 content:// 交给系统安装器
│  └─ res/
│     ├─ layout/splash.xml     # 启动页布局
│     ├─ values/strings.xml    # 应用名、启动页副标题
│     ├─ values/colors.xml     # 启动页配色
│     ├─ values/styles.xml     # 主题与窗口底色
│     ├─ mipmap-*/ic_launcher.png   # 构建时生成
│     └─ drawable/splash_image.png  # 构建时生成
├─ build.ps1                   # 一键构建脚本（默认构建后自动发布到服务端 updates/）
├─ bom3.keystore               # 签名文件（首次构建生成，务必保留）
└─ dist/BOM3-PDA-1.7.0.apk     # 产物
```

服务端侧更新包目录（与 `android_shell/` 同级）：

```
updates/
├─ BOM3-PDA-1.7.0.apk          # 构建脚本自动复制，也可手动放入
└─ version.json                # 更新说明/强制更新配置，构建脚本自动生成（UTF-8 无 BOM）
```

## 4. 环境依赖

- Windows 10/11 + PowerShell 5.1
- JDK 8 及以上（本机为 JDK 21，需含 `javac`、`keytool`）
- Android SDK：
  - `platforms;android-34`（提供 `android.jar`）
  - `build-tools;35.0.0`（提供 `aapt2`、`d8`、`zipalign`、`apksigner`）

> 注意：`build-tools;34.0.0` 的 `d8` 在处理本工程匿名内部类时会抛空指针，必须用 35.0.0。

SDK 默认路径为 `%LOCALAPPDATA%\Android\sdk`；如装在别处，设置环境变量 `ANDROID_SDK_ROOT`。JDK 路径在 `build.ps1` 顶部的 `$env:JAVA_HOME` 处指定。

## 5. 构建

```powershell
powershell -ExecutionPolicy Bypass -File f:\TA\bom3\android_shell\build.ps1
```

脚本流程：生成图标/启动图 → `aapt2 compile` → `aapt2 link` → `javac` → `d8` → 写入 `classes.dex` → `zipalign` → `apksigner` 签名 → 发布到服务端 `updates/`。

产物：`android_shell/dist/BOM3-PDA-<版本号>.apk`。

默认构建完会自动把 APK 复制到 `..\updates\` 并生成 `version.json`（客户端靠它拿到更新说明与强制更新标记）。只想本地出包、不发布时加 `-NoPublish`：

```powershell
powershell -ExecutionPolicy Bypass -File f:\TA\bom3\android_shell\build.ps1 -NoPublish
```

## 6. 安装

方式一：把 APK 拷到 PDA，用文件管理器打开安装（需允许「未知来源」）。

方式二：USB 连接后命令行安装（覆盖安装用 `-r`）：

```powershell
& "$env:LOCALAPPDATA\Android\platform-tools\adb.exe" install -r "f:\TA\bom3\android_shell\dist\BOM3-PDA-1.7.0.apk"
```

## 7. 首次启动与服务器地址

1. 打开「大焱资料管理系统」，首次启动弹出服务器地址输入框，默认 `http://218.59.244.81:55004/`。
2. 填 `http://<服务器IP>:5004/material/inbound` 后点「打开」。
3. 之后要改地址：按 PDA 实体**菜单键**（KEYCODE_MENU）；没有该键的机型可清除应用数据恢复首次引导。
4. 地址会自动补齐 `http://` 并去掉结尾多余斜杠。

## 8. 扫描器配置（优博讯 Intent 输出）

扫描设置 → 输出设置：

| 配置项 | 值 |
|---|---|
| 输出方式 | Intent 输出 |
| Action | `android.intent.ACTION_DECODE_DATA` |
| 键值名 / Extra Key | `barcode_string` |
| 应用包名（若有该栏） | `com.bom3.shell` |
| 扫描到输入框 / 键盘模拟 | 关闭（两种模式互斥，同时开会重复） |

若固件只支持「启动 Activity」方式，无需额外配置：APK 已声明 `ACTION_DECODE_DATA` 的 intent-filter，扫描会直接送到本页。

## 9. 自定义

| 想改什么 | 改哪里 |
|---|---|
| 软件名 | `res/values/strings.xml` 的 `app_name` |
| 启动页副标题 | `res/values/strings.xml` 的 `splash_subtitle` |
| 应用图标 | 替换 `assets/logo.png`（自动生成 48/72/96/144/192 五档） |
| 启动页主图 | 放 `assets/splash.png`（建议 ≥512×512），不提供则用 logo |
| 启动页配色 | `res/values/colors.xml` |
| 启动页排版/页脚 | `res/layout/splash.xml` |
| 默认服务器地址 | `MainActivity.java` 的 `DEFAULT_URL` |
| 底部快捷入口默认值 | `MainActivity.java` 的 `DEFAULT_SLOTS`（运行时长按按钮也能改） |
| 版本号 | `AndroidManifest.xml` 的 `versionCode/versionName` + `build.ps1` 顶部同名变量（需同时改，保持一致） |

改完重新执行构建脚本即可。

### 9.1 底部快捷栏

App 底部固定 5 个按钮：前 4 个是自定义入口，最后一个是「刷新」。

| 操作 | 效果 |
|---|---|
| 单击自定义按钮 | 跳转到该按钮配置的页面（站内路径自动拼上服务器地址） |
| 长按自定义按钮 | 弹窗编辑「名称 + 路径」，例如名称「线束扫描」、路径 `/wire/scan_entry` |
| 单击「刷新」 | 重新加载当前页面（登录态不会丢） |
| 长按「刷新」 | 修改服务器地址，等价于实体菜单键 |

默认配置：首页 `/`、资材入库 `/material/inbound`、线束扫描 `/wire/scan_entry`、数据下载 `/wire/data_download`。配置保存在 SharedPreferences（`slot0_name`…`slot3_path`），卸载重装才会重置。

路径支持两种写法：站内相对路径（`/wire/scan_entry`，前缀自动取当前服务器地址）或完整 URL（`http://其它地址/...`）。


## 10. 与网页的接口约定

APK 每加载完一个页面，都会把 `static/js/pda_bridge.js`（构建时同步进 `assets/pda_bridge.js`）注入 WebView，因此**全站页面都支持扫码录入**，不依赖服务端是否已更新。

收到条码后执行：

```javascript
window.__bomPdaScan("条码内容")
```

目标输入框的挑选优先级：

| 优先级 | 规则 | 适用场景 |
|---|---|---|
| ① | `[data-pda-target="1"]` | 页面显式指定唯一的扫码框 |
| ② | 最近聚焦的 `.scan-input` | 线束扫描页（回路号 → 号机 自动切换） |
| ③ | 首个可见的 `.scan-input` | 页面初始未聚焦时 |
| ④ | 最近聚焦的可编辑框（数量类除外） | 普通表单页 |
| ⑤ | 首个可见的可编辑框 | 兜底 |

命中后会写入值并派发 `input` / `change` / `Enter(keydown+keyup)`，直接复用页面已有的查询逻辑。

页面也可以注册自定义处理（优先级最高）：

```javascript
window.bomPdaSetHandler(function (code) {
    // 自定义：填到指定控件、调接口等
    return 'ok';
});
```

`templates/material_inbound.html` 自带更精细的实现（P/N 截取 + 1.5 秒同码去重），桥检测到页面已定义 `window.__bomPdaScan` 时不会覆盖。

补充：页面若想支持"扫描直接填入某个非标准输入框"，给该框加 `data-pda-target="1"`；数量、金额类输入框加 `class="pda-ignore"` 可避免被命中。

### 10.1 导出文件保存桥

`pda_bridge.js` 同时拦截 `blob:` / `data:` 的 `<a download>` 下载，通过 `window.BOM3Native`（原生 `BlobBridge`）分块传入并落盘到「下载/BOM3」。相关原生接口：

| 方法 | 说明 |
|---|---|
| `beginBlob(fileName, mimeType)` | 开始传输，返回 token（失败返回空串） |
| `appendBlobChunk(token, base64Chunk)` | 追加一块 base64 数据 |
| `endBlob(token)` | 结束并保存到下载目录 |
| `abortBlob(token)` | 放弃并清理临时文件 |

页面如自行生成 Blob，可直接调用 `window.bomPdaSaveBlob(blob, '文件名.xlsx')`，不必自己造 `<a>` 标签。

## 11. 常见问题

**扣扫描键完全没反应**

1. 确认扫描器输出方式是 Intent 输出，Action 与键值名和上表一致。
2. 用 adb 模拟一次广播，验证壳与网页链路：

   ```powershell
   adb shell am broadcast -a android.intent.ACTION_DECODE_DATA --es barcode_string "P91175-DE540Q5S26092385"
   ```

   页面能自动查出 `91175-DE540`，说明壳与网页正常，问题在扫描器配置（重点查「应用包名」是否填了 `com.bom3.shell`）。
3. 仍无反应时检查扫描器是否同时开了「键盘模拟」，可能被系统丢键。

**启动页一直转圈然后提示无法连接**

服务器地址或网络不通。确认 PDA 与服务器同一网段、服务已启动（端口 5004）、地址含 `/material/inbound`。

**Excel 下载没有文件**

分两种情况：

1. 页面用 `fetch + Blob + a.download` 导出（子件清单、用量清单、各类换算等）：APK 会拦截并把文件写入 `下载/BOM3/` 目录，保存成功会弹 Toast 提示完整路径。Android 10 以下首次保存会申请「存储」权限，需允许一次。
2. 页面用 `window.location.href` 直接下载（线束数据下载、LOT 登录等）：走系统 DownloadManager，文件在 `Android/data/com.bom3.shell/files/Download/`，可通过通知栏点击打开。

若仍无文件，连接 adb 后执行 `adb logcat -s BOM3`，查看是否有 `beginBlob / saved` 或 `保存失败` 日志。

**App 一直没提示有新版本**

1. 浏览器直接访问 `http://<服务器IP>:<端口>/api/app/version`，确认返回的 `versionCode` 大于 PDA 上装的版本；若返回 `success=false`，说明 `updates/` 目录里没有 APK。
2. 检测周期为 6 小时，且只在页面加载完成/回到前台时判断；想立即验证可杀掉 App 重开，或等页面重新加载。
3. 连接 adb 执行 `adb logcat -s BOM3`，看是否有版本检测相关日志。

**点了「立即更新」装不上 / 提示校验失败**

- Android 8.0+ 需要允许「安装未知应用」：App 会自动跳到该设置页，勾选允许后按返回键，会自动继续安装。
- 提示「安装包校验失败」：说明下载不完整或服务端文件被替换，重新发布一次（`build.ps1` 会重算 md5）。
- 提示签名冲突：新包必须用同一个 `bom3.keystore` 签名，否则只能卸载重装。

**拍照识别只能选图，不能实时取景**

http 内网不属于浏览器安全上下文，WebView 不给摄像头权限，页面自动退化为「选图识别」。需要实时取景时给服务配 https。

**切后台再回来要重新登录**

确认为同一服务器地址；Cookie 在 `onPause` 时落盘，若仍失效可检查服务器会话过期时间。

## 12. 签名与升级

- 签名文件：`bom3.keystore`，别名 `bom3`，口令 `bom3shell`。
- **该文件必须长期保留**：丢失后新包签名不同，无法覆盖安装，只能卸载重装（本地数据会清空）。
- 升级必须保证 `versionCode` 递增，且包名、签名与旧版一致。

## 13. 在线更新

### 13.1 服务端：更新包目录与接口

服务端接口（`routes_app_update.py`，已注册到 `app_factory.py`）。版本与下载接口不需要登录，管理接口仅管理员或拥有 `can_system_management` 权限的用户可用：

| 接口 | 说明 |
|---|---|
| `GET /api/app/version` | 返回 `updates/` 中 versionCode 最大的 APK 的版本信息；目录为空时返回 200 + `success=false` |
| `GET /api/app/download/<文件名>` | 下载 APK，支持 Range 断点续传，仅允许下载 `.apk` 且做了路径穿越校验 |
| `POST /api/app/upload` | 上传编译好的 APK（表单字段 `file`、`notes`、`force`、`minVersionCode`），自动解析版本号并按 `BOM3-PDA-<版本>.apk` 落盘 |
| `GET /api/app/packages` | 返回当前发布版本与目录内全部 APK，供管理页刷新列表 |
| `GET /app/update_manage` | App 更新管理页（上传入口，仅管理员可见） |

更新包目录默认是项目根 `updates/`，可用环境变量 `APP_UPDATE_DIR` 或 `Config.APP_UPDATE_DIR` 改路径。把 APK 丢进该目录即可被识别，**版本号直接读 APK 二进制清单**，无需手工登记。

`version.json`（可选，构建脚本会自动生成）字段：

| 字段 | 说明 |
|---|---|
| `file` | 指定发布的 APK 文件名；留空则取目录内 versionCode 最大的包 |
| `notes` | 更新说明，客户端弹窗展示 |
| `force` | `true` 时强制更新（弹窗不可取消、无「稍后」） |
| `minVersionCode` | 低于该 versionCode 的客户端一律强制更新（用于封禁过旧版本） |
| `publishedAt` | 发布时间，仅展示用 |

> 注意：`version.json` 必须存为 **UTF-8 无 BOM**，否则服务端 `json.load` 会失败（构建脚本已处理）。

### 13.2 客户端：检测与安装

- 触发时机：页面加载完成（`onPageFinished`）与回到前台（`onResume`）时判断，距上次检测不足 **6 小时**则跳过，避免频繁请求。
- 检测到 `versionCode` 大于当前版本才提示；`force=true` 或当前版本低于 `minVersionCode` 时强制更新。
- 用户确认后下载到应用私有目录，边下边算 MD5 与服务端比对，失败自动删除残包并提示重试。
- 下载完成通过内置 `ApkProvider`（`content://com.bom3.shell.apk/BOM3-update.apk`）拉起系统安装器。Android 8.0+ 首次需在系统设置里允许「安装未知应用」，App 会自动跳转授权页，授权返回后自动继续安装。
- 调整检测周期：`MainActivity.java` 的 `UPDATE_CHECK_INTERVAL_MS`。

### 13.3 发布新版本的完整流程

方式 A：开发机直接发布（构建脚本）

1. 改 `AndroidManifest.xml` 与 `build.ps1` 顶部的 `versionCode` / `versionName`（两处必须一致，versionCode 递增）。
2. 按需修改 `build.ps1` 的 `$updateNotes`（更新说明）。
3. 执行 `build.ps1`，APK 与 `version.json` 自动写入 `updates/`。
4. 客户端在下次检测周期内收到提示，用户点「立即更新」即可覆盖安装。

方式 B：Web 管理页上传（App 无法在线编译，适合把开发机产物传到服务器）

1. 在开发机执行 `build.ps1 -NoPublish`，只出包不发布，产物在 `android_shell/dist/`。
2. 管理员登录系统，进入「系统管理 → App更新管理」（`/app/update_manage`）。
3. 选择 APK、填写更新说明，按需勾选强制更新与最低版本号，点上传。
4. 服务端自动解析 APK 内的版本号，规范命名为 `BOM3-PDA-<版本>.apk` 落盘；版本号不低于当前最新包时自动写入 `version.json`，旧版本包只归档不顶替发布版本。
5. 客户端在下次检测周期内收到提示，用户点「立即更新」即可覆盖安装。

## 14. 安全说明

- 应用仅申请 `INTERNET`、`ACCESS_NETWORK_STATE`、`VIBRATE`、`REQUEST_INSTALL_PACKAGES` 四个普通权限；Android 10 以下额外声明 `WRITE_EXTERNAL_STORAGE`（`maxSdkVersion=28`），仅在保存导出文件时按需申请。`REQUEST_INSTALL_PACKAGES` 仅用于拉起系统安装器安装更新包，实际安装仍需用户在系统弹窗中确认。
- 因内网为 http，已开启 `usesCleartextTraffic`；若后续上 https 可关闭。
- 签名口令为构建期固定值，仅用于内部分发，请勿对外公开 keystore。
