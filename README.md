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
* `app/ui/config` 中添加 fileTypes 可右键打开方式并计算文件哈希值，例如：`"fileTypes": ["mp4", "mkv", "avi", "zip", "rar", "7z"]`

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
