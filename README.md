# 百合会漫画阅读器（YamiboReader）

Windows 桌面漫画阅读器：把百合会论坛、MangaDex、Komiic、漫画柜、拷贝漫画放在同一个软件里，
支持搜索、板块浏览、在线观看、下载、书架、小说阅读和论坛板块浏览。

> 当前版本：v1.2.30（默认 GitHub API 更新）

## 功能

### 多源
- **百合会**（bbs.yamibo.com）：登录、搜索、论坛收藏、在线观看、下载、CBZ、小说、论坛板块。
- **MangaDex**：公开 API，热门 / 最近更新 / 高分。
- **Komiic**：热门 / 最近更新。
- **漫画柜**（manhuagui.com）：免登录；更新 / 排行 / 约 120 个漫画索引；
  类型 + 地区 + 年份组合筛选。
- **拷贝漫画**：搜索；章节可能被站方 `code 210` 风控，可重置设备指纹。

### 百合会
- 账号密码登录，或从本机 Edge 读取 Cookie；
- 关键词搜索（漫画区 + 轻小说区）；
- 论坛板块 + 子版块（原创图作区、中文百合漫画区、百合漫画图源区等）；
- 帖子识别：自动 / 漫画 / 小说 / 普通帖子，阅读窗口内可随时切换；
- 普通帖子：第一楼图文 + 其他人的回复；
- 漫画章节目录：第一楼章节帖链接、`本作目录` tag 聚合页、
  同系列（汉化组 + 基础标题）搜索、同帖楼主回复；
  章节标签统一为章节号，按数字排序、去重，图片按需加载。

### 阅读与书架
- 漫画阅读器：适应宽度/高度/原始、缩放、跳页、目录、上一章/下一章快捷键；
- 小说阅读器：目录拖动/隐藏、上一章/下一章、方向键滚动、字号缩放；
- 书架（非百合会源）：封面网格、上次阅读位置续读、检查更新；
- 阅读历史、本地书库（文件夹 / CBZ）。

### 软件内更新（测试线）
设置页填写 `version.json` 地址后，可检查、下载更新包，退出后自动替换并重启。
`version.json` 示例见 [`version.json.example`](version.json.example)。

## 下载 / 安装

从 [Releases](https://github.com/xuegaogao0217/YamiboReader/releases) 下载
`YamiboReader-vX.Y.Z-win64-local.zip` 或 `-share.zip`。

- 发布包**没有二级文件夹**，解压到旧版 `YamiboReader.exe` 所在目录，
  提示时选“全部替换”即可覆盖升级；
- 配置、历史、书架保存在 `%APPDATA%\YamiboReader`，覆盖不会丢失；
- 运行 `YamiboReader.exe`，`_internal` 必须与 exe 同目录。

## 从源码运行

需要 Windows 10/11 64 位、Python 3.12。

```powershell
pip install pillow
python main.py
```

## 构建 exe

```powershell
pip install pillow pyinstaller
pyinstaller --clean --noconfirm --onedir --windowed --name YamiboReader `
  --icon assets/app.ico `
  --add-data "assets/app.ico;assets" `
  --add-data "assets/icon.png;assets" `
  --add-data "get-cookie.ps1;." main.py
```

产物在 `dist/YamiboReader/`；把 `get-cookie.bat`、`get-cookie.ps1` 放到 exe 同目录。

## 数据目录

`%APPDATA%\YamiboReader\`

- `config.json`：Cookie、账号、代理、快捷键、更新地址；
- `history.json`：阅读历史；
- `bookshelf.json`：书架。

分享包不包含这些文件。

## 已知限制

- 百合会偶发 `BAIDU_WAF` / 405，需浏览器过验证或换网络/代理；
- 漫画柜、Komiic 偶发超时，可重试或设置代理；
- 拷贝漫画章节可能被 `code 210` 拦截，可点设置里的“重置拷贝漫画指纹”；
- 目录依赖帖子标题/标签格式，标题不规范的系列可能缺章。

## 参考项目 / 致谢

- [misaka10843/yamibo-downloader](https://github.com/misaka10843/yamibo-downloader)
  —— 百合会论坛下载逻辑参考（GPL-3.0）
- [venera-app/venera-configs](https://github.com/venera-app/venera-configs)
  —— Komiic、漫画柜、拷贝漫画源的 JS 适配参考
- [venera-app/venera](https://github.com/venera-app/venera)
  —— 多源漫画阅读器架构参考
- [MangaDex API](https://api.mangadex.org/docs/)
  —— MangaDex 搜索/章节/图片接口

感谢百合会论坛、各汉化组与所有原作者。

## 许可

本项目按 **GPL-3.0** 发布。

## 免责声明

仅供个人学习、备份与阅读使用；请支持原作者、汉化组与论坛。
