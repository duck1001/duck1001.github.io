# GitHub Pages 上的 Sileo 越狱源模板

一个零依赖、推上去就能用的 APT/Sileo 扁平源模板：把 `.deb` 丢进 `debs/`，推送后 GitHub Actions 自动生成 `Packages` / `Release` 索引并部署到 GitHub Pages。

## 目录结构

```
.
├── .github/workflows/pages.yml   # 推送后自动构建索引 + 部署 Pages
├── repo.config.json              # 源名称 / 描述 / 维护者 / base_url 等配置
├── debs/                         # 放 .deb（当前 11 个 RootHide iphoneos-arm64e 包）
├── depictions/                   # Sileo 原生描述的 JSON（示例：com.example.hellotweak.json）
├── scripts/
│   ├── build_repo.py             # 核心：扫描 debs/，生成 _site/（Packages*、Release、index.html）
│   └── make_demo_debs.py         # 生成占位测试包（纯 Python 拼 .deb，可当最小 deb 模板）
├── web/index.html                # 落地页模板（“添加到 Sileo”按钮、包列表）
├── tweak/HelloTweak/             # Theos rootless tweak 模板（Makefile / Tweak.x / control / plist）
└── repo.config.json
```

`build_repo.py` 输出的 `_site/` 就是站点根目录：

```
_site/
├── Packages / Packages.gz / Packages.bz2 / Packages.xz
├── Release                       # 带 MD5Sum / SHA256 / SHA512 校验块
├── debs/*.deb
├── depictions/…
├── index.html                    # 落地页
├── CNAME                         # 可选（根目录放了才会复制）
└── .nojekyll
```

## 一、部署到 GitHub Pages

1. 在 GitHub 新建一个 **public** 仓库（免费账号的 Pages 要求公开仓库），`duck1001.github.io`（用户主页仓库，Pages 直接挂在域名根）。
2. 本地已初始化好 git 仓库并完成首次提交，只需绑定远程并推送：

   ```sh
   cd sileo-repo
   git remote add origin https://github.com/duck1001/duck1001.github.io.git
   git push -u origin main
   ```

   如果是拿到的模板目录副本、没有 `.git`：

   ```sh
   git init -b main
   git add .
   git commit -m "init sileo repo"
   git remote add origin https://github.com/duck1001/duck1001.github.io.git
   git push -u origin main
   ```

3. 打开仓库 **Settings → Pages → Build and deployment → Source**，选 **GitHub Actions**。
4. 到 **Actions** 页确认 `Build Sileo Repo` 工作流成功（push 会自动触发；改完 Pages 设置后也可以手动 Run workflow）。
5. 站点地址：`https://duck1001.github.io/`。

首次推送时 Pages 还没开，`configure-pages` 那步可能失败；按第 3 步打开 Pages 后重跑一次工作流即可。

## 二、改成你自己的源

编辑 `repo.config.json` 后推送：

| 字段 | 说明 |
| --- | --- |
| `name` | Sileo 源列表里显示的源名称 |
| `label` / `origin` | `Release` 里的 `Label` / `Origin` |
| `description` | `Release` 的 `Description` 和落地页副标题 |
| `maintainer` | 默认作者/维护者（control 里没写 Author 时用它补） |
| `homepage` | 落地页底部的主页链接 |
| `base_url` | 站点根 URL，如 `https://duck1001.github.io`（不带末尾 `/`）。在 GitHub Actions 里留空也会自动按 `GITHUB_REPOSITORY` 推导；本地构建时建议填上，用于把 `SileoDepiction: depictions/xxx.json` 这类相对路径补成绝对 URL |
| `tint` | 落地页主题色 |
| `architectures` | `Release` 的 `Architectures`，现为 `iphoneos-arm64e`（RootHide） |
| `filter_architectures` | 只收这些架构的 deb，其它架构会被跳过；现为 `["iphoneos-arm64e"]` |
| `force_section` | 把所有包的 Section 统一写成该分类，现为 `RootHide` |

> 每次发版后 `Packages` 里的 `Filename` / `Size` / `SHA256` / `SHA512` / `MD5sum` 都由脚本自动重算，deb 的 control 里不用自己写这些字段。

## 三、在 Sileo 里添加

- 浏览器打开 `https://duck1001.github.io/`，点 **添加到 Sileo**（按钮指向 `sileo://source/https://duck1001.github.io/`）。
- 或者打开 `sileo://source/https://duck1001.github.io/` 这个链接，Sileo 会弹出“添加源”并预填地址，点添加即可。
- 手动添加：Sileo → 源 → 左上角 `+` → 输入 `https://duck1001.github.io/`（HTTPS，末尾带 `/`）。

单包跳转链接：`sileo://package/<package id>`（落地页每个包的“在 Sileo 打开”按钮就是这个）。

## 四、发布一个 deb

```sh
# 1. 把编好的 deb 放进 debs/
cp /path/to/com.example.mytweak_1.0.0_iphoneos-arm64.deb debs/

# 2. 本地构建并在浏览器里看效果
python3 scripts/build_repo.py
python3 -m http.server 8000 -d _site

# 3. 推送，Actions 自动重建并部署
git add debs/
git commit -m "add com.example.mytweak 1.0.0"
git push
```

`build_repo.py` 的 deb 解析逻辑：优先调用 `dpkg-deb -f` 读 control；没有 `dpkg-deb` 时用内置 `ar` + `tar` 解析器。遇到 zstd 压缩的 `control.tar.zst` 时用 `zstandard` 模块或系统 `zstd` 命令解压（工作流里已 `pip install zstandard`）。control 缺 `Package` / `Version` / `Architecture` 的 deb 会被跳过并在日志里打印 WARN。

### control 常用字段

```
Package: com.example.hellotweak        # 必需，唯一 ID
Name: HelloTweak                       # 显示名（缺省用 Package）
Version: 1.0.0                         # 必需
Architecture: iphoneos-arm64           # 必需；rootless 用 iphoneos-arm64，rootful 用 iphoneos-arm
Description: 第一行是简介，续行以空格开头
Author: Your Name <you@example.com>
Maintainer: Your Name <you@example.com>
Section: Tweaks
Depends: mobilesubstrate, firmware (>= 15.0)
Icon: https://…/icon.png               # 列表图标
Depiction: depictions/com.example.hellotweak.json   # 支持相对路径（需配置 base_url）
SileoDepiction: depictions/com.example.hellotweak.json
Header: https://…/banner.png           # 包详情顶部横幅
Tag: compatible_min::ios15.0
```

详情页可以用 Sileo 原生描述 JSON（见 `depictions/com.example.hellotweak.json`，`DepictionTabView` → `DepictionStackView` → 各种 `Depiction*View`），也可以直接给一个网页 URL。

### 架构说明

- **RootHide（无根越狱）**：`iphoneos-arm64e`，文件装到 `/var/jb/...`。仓库的 `filter_architectures` 和 `Release` 都只认 `iphoneos-arm64e`，`Section` 统一为 `RootHide`。
- **rootful（有根越狱）**：`iphoneos-arm`，文件装到 `/` 下。checkra1n / palera1n rootful / unc0ver 等。
- 其它架构（`iphoneos-arm64` / `iphoneos-arm`）的 deb 会被 `build_repo.py` 跳过并打印 WARN。

## 五、用 Theos 编示例 tweak

```sh
export THEOS=~/theos              # 按你的 Theos 路径
cd tweak/HelloTweak
make package                      # 产物在 packages/com.example.hellotweak_1.0.0_iphoneos-arm64.deb
cp packages/*.deb ../../debs/
cd ../..
python3 scripts/build_repo.py
```

模板文件：

- `tweak/HelloTweak/Makefile`：rootless、arm64 + arm64e、`TARGET = iphone:clang:latest:15.0`；rootful 就把 `THEOS_PACKAGE_SCHEME` 那行删掉并把 `control` 的 `Architecture` 改成 `iphoneos-arm`。
- `tweak/HelloTweak/Tweak.x`：hook `SpringBoard -applicationDidFinishLaunching:`，弹一个 `UIAlertController`。
- `tweak/HelloTweak/HelloTweak.plist`：注入 `com.apple.springboard`。
- `tweak/HelloTweak/control`：包信息，`SileoDepiction` 指向 `depictions/com.example.hellotweak.json`。
- 改 `control` 里的 `Package` 后记得同步改 Makefile 的 `TWEAK_NAME` / 文件名，以及 `depictions/` 下的 JSON 名字。

## 六、自定义域名

1. 在 DNS 把 `repo.example.com` CNAME 到 `<USER>.github.io`。
2. 在仓库根目录放 `CNAME` 文件（内容一行：`repo.example.com`），并配置 `repo.config.json` 的 `base_url` 为 `https://repo.example.com`。
3. Settings → Pages → Custom domain 填同样域名并启用 HTTPS。

`build_repo.py` 会把根目录的 `CNAME`、`icon.png`、`banner.png`、`depictions/`、`assets/` 一并复制进 `_site/`。

## 七、排错

| 现象 | 处理 |
| --- | --- |
| Pages 404 | 确认 Settings → Pages → Source 是 GitHub Actions，且 `Build Sileo Repo` 工作流成功 |
| Sileo 加源报错 | URL 必须是 `https://` 且末尾带 `/`；GitHub Pages 证书生效后再试 |
| 新 deb 没出现在 Sileo | Actions 是否失败；Sileo 源页面下拉刷新；`Packages` 里的包名是否和旧版本重复且版本没变 |
| 某个 deb 没进索引 | 看 Actions 日志里的 `WARN: 处理 xxx.deb 失败`；多半是 control 缺必需字段或缺 `zstandard` |
| SileoDepiction 打开 404 | 在 `repo.config.json` 填好 `base_url`（或依赖 Actions 自动推导）后重新构建 |

