# HashFile 文件哈希计算

在 fnOS 中计算文件或目录内的 SHA-256/SHA-512/SHA-1/MD5/BLAKE3 哈希值，支持批量处理与校验比对

## 预览
<img width="825" height="512" alt="PixPin_2026-08-15_14-54-32" src="https://github.com/user-attachments/assets/fdb8d237-1871-441a-af92-4e7f2ef5ff8e" />

## 说明

* 点击路径输入框左侧的**选择**按钮即可挑选文件或目录，系统会自动把它授权给本应用
  （需系统 ≥ 1.2.0401、App ≥ 1.34.0；手机 App 内调用原生选择器，独立浏览器窗口会打开 fnOS 授权弹窗，请允许浏览器弹出窗口）
* 也可以用`文件右键-详细信息-复制原始路径`，粘贴到路径输入框内计算
* 已授权的目录可在界面右上角的**已授权目录**里查看和删除
* 如提示无权限，请先在应用设置内添加文件夹**只读**权限
* 「计算超时」是单个文件的哈希超时，可选 30 秒、1 分钟、5 分钟、10 分钟或无限制，默认 10 分钟
* 点击「当前任务」可查看当前账号的任务池，并在列表内逐项中止进行中的任务；已结束的任务保留 1 小时
* `app/ui/config` 中添加 fileTypes 可右键打开方式并计算文件哈希值，例如：`"fileTypes": ["mp4", "mkv", "avi", "zip", "rar", "7z"]`

## 扫描与查重

* 路径首尾的空格会原样保留。扫描目录时仅计算普通文件，跳过目录中的软链接、命名管道和设备文件。直接选择指向普通文件或目录的软链接时会跟随目标。
* Web 端遇到非 UTF-8 文件名时会显示转义后的路径并记录错误，继续处理其他文件。
* 「相同文件」仅比较当前用户历史中每个路径、每种算法的最新记录。最新一次计算失败的文件不参与该算法的查重。结果按算法和哈希值分组，每页 20 组，搜索命中任一路径会显示整组。历史记录无法反映上次计算后发生的文件修改或删除。

## 服务端资源与测试

所有用户共享哈希线程池。默认并发数为 CPU 核数减一，最低 1、最高 4。启动服务前可设置环境变量 `HASHFILE_MAX_WORKERS`（1–64，越界或格式错误时使用默认值）。每个用户最多同时提交 3 个运行中任务，每个任务最多保留并发数两倍的未完成计算项。文件列表和已完成结果仍随目录规模增长。

服务每分钟检查过期任务。已结束任务保留 1 小时，运行超过 24 小时的任务会被中止。回收任务不删除 SQLite 历史记录。

在项目根目录运行回归测试，无需 fnOS 网关。

```sh
python3 -m unittest discover -s tests -v
node tests/test_cancel.js
```

## 架构与打包

同一个安装包支持 x86_64 和 ARM64。服务端和 CLI 按架构选择 `app/server/bin/b3sum`（x86_64）或 `app/server/bin/b3sum-aarch64`（ARM64）。两者均通过 Git LFS 管理。32 位 ARM 不在支持范围内。

在项目根目录打包前，确认两个文件均为对应架构的可执行 ELF，避免将 LFS 指针打入安装包。

```sh
git lfs pull
file app/server/bin/b3sum*
fnpack build
```

升级 BLAKE3 时，从 [官方发布页](https://github.com/BLAKE3-team/BLAKE3/releases) 更新 Linux x64 版本并保留执行权限。将 `scripts/build-b3sum-arm64.sh` 中的 `version` 同步到相同版本，在装有 Docker 的 x86_64 Linux 主机运行以下命令。

```sh
bash scripts/build-b3sum-arm64.sh
```

默认镜像为 `rust:1.93.1-slim-bookworm`。若拉取缓慢，可使用 `BUILD_IMAGE=eclipse-temurin:17-jre-noble bash scripts/build-b3sum-arm64.sh`，脚本会在容器内安装 Rust 1.93.1。

脚本从 crates.io 获取锁定版本的 b3sum，交叉编译为 ARM64 musl 静态程序。通过 QEMU 校验版本及 `abc` 的 BLAKE3 摘要后才更新 ARM64 文件。日常打包和 NAS 运行无需 Docker。

## 维护飞牛前端 SDK

`@trimjs/web-app` 的版本固定在 `package.json` 中。仓库和安装包都包含生成的 `app/www/vendor/trim-web-app.js`，日常打包和 NAS 运行无需 Node.js 或 npm。

在项目根目录按锁文件安装依赖并校验前端文件。

```sh
npm ci --ignore-scripts
npm run check-sdk
```

运行 `npm run upgrade-sdk` 可升级到 npm 的 latest 版本并自动同步。若要指定版本，可按下面的示例安装并同步。

```sh
npm install --ignore-scripts --save-dev --save-exact @trimjs/web-app@0.7.0
npm run sync-sdk
```

升级后运行 `npm run check-sdk` 和 `fnpack build`，在 fnOS 验证文件和目录选择、独立浏览器授权回调及打开目录功能。将 `package.json`、`package-lock.json` 和生成的 SDK 文件一起提交。
