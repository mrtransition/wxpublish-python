# 个人公众号发布工具（Python 版）

> 本目录为独立项目，与 `../wxpublish_node/`（Node.js 版）各自独立运行，两者 SQLite 表结构和 `/api/*` 接口契约兼容，但 AppSecret 加密格式不同（Python 版为 Fernet，Node.js 版为 AES-256-GCM），切换版本时需在页面重新填写一次 AppSecret。

## 一、重要前提说明

微信公众平台对不同主体的账号接口权限差异很大，个人开发前需明确：

- **认证服务号/认证订阅号**：可调用永久素材、群发、数据统计等完整高级接口，适合本程序完整功能
- **未认证个人订阅号**：仅支持基础消息接口，无法调用群发、永久素材接口，建议使用**微信公众平台测试号**开发调试（个人可免费申请，拥有几乎全部接口权限）

## 二、技术选型

全部选用零额外服务、单文件即可运行的组件，无需安装 MySQL、Redis、Docker 等中间件。

| 层级 | 技术选型 | 选型理由 |
| --- | --- | --- |
| 后端 | Python + FastAPI | 轻量高效，自带接口文档 `/docs` |
| 数据库 | SQLite + SQLAlchemy | 单文件数据库，无需安装服务 |
| 定时任务 | APScheduler | 轻量定时框架，集成在主进程中 |
| 微信对接 | wechatpy | 国内成熟的微信 Python SDK |
| 前端 | 单 HTML 文件 + wangEditor 5 | 富文本编辑器 CDN 引入，无需构建 |

## 三、核心功能（v2 个人精品版 + `docs/改进计划.md` 三个优先级全部落地）

1. **专业级排版引擎**：内置 20 套主题（简约/科技/文艺/财经/商务/极简黑/清新/暖阳/国风/学术/极客/资讯/杂志/卡片/便签/产品/健康/播客/法务/亲子）+ **自定义排版模板**（44 项样式参数覆盖 H1–H6、加粗/斜体/删除线/高亮/上下标/下划线/小字/键盘键、链接、嵌套列表、引用与图注、figure/caption/tr、定义列表、内层 section 卡片、video、代码与表格，支持页面配置、AI 生成 JSON 批量导入，规范见 `docs/模板配置规范.md` 与 `docs/模板配置规范.json`，手动指南见 `docs/模板配置指南.md`），支持 Markdown 原生输入（含表格、删除线、高亮 `==文字==`、上标 `x^2^` 与下标 `H~2~O`）、一键排版优化（清除冗余格式、段落间距、图片居中、两端对齐、统一字号色值），一键复制带内联样式排版到公众号后台（无 API 权限也可用），支持导出带样式 HTML 文件
2. **沉浸式编辑**：Vue 3 + Element Plus 左右分栏，左侧富文本 / Markdown 编辑、右侧实时手机预览，30 秒自动保存草稿，封面上传+裁剪预览
3. **稳定定时发布**：APScheduler + SQLAlchemyJobStore 持久化调度，服务重启/宕机恢复后任务保留并自动补跑（1 小时宽限），失败自动重试 2 次并记录原因
4. **草稿版本历史**：自动保存最近 10 个版本，支持版本与当前草稿段落级对比、一键回退（回退前自动备份当前内容）
5. **多图文可视化编排**：支持最多 8 条图文组合，拖拽/上下移调整顺序、整体手机预览，一键同步为单条微信多图文素材并发布
6. **数据复盘**：一键同步单篇群发图文的阅读/在看/分享/收藏数据到发布记录，提供按阅读量/分享率排序的内容效果榜单与最佳发布时间推荐
7. **双模式兼容（默认手动模式）**：未认证公众号/无 API 权限也可完整使用本地工作台——本地素材库、发布前检查、一键复制排版、发布提醒与 `.ics` 日历导出；认证公众号可切换 API 模式直接同步素材与群发
8. **单账号配置**：填写一次 AppID/AppSecret 永久生效，Fernet 加密存储，也支持 `.env` 的 `WX_APP_ID`/`WX_APP_SECRET`（兼容 `WECHAT_` 前缀）；采用微信**稳定版 access_token** 接口 + 内存/SQLite 双层缓存，40001 自动强制刷新并重试，常见微信错误码自动翻译为大白话提示与解决建议
9. **本地素材库**：手动模式下图片保存到本机并按内容去重，支持复制图片后到公众号后台粘贴上传；API 模式可一键上传微信永久素材库并同步素材列表
10. **发布记录**：历史发布列表、执行状态、重试次数、失败原因、阅读/在看/分享数据追溯
11. **基础数据**：自动拉取图文阅读、点赞、分享等核心数据
12. **AI 助手**：标题优化、内容润色（支持保留段落/标题/图片结构应用回正文）、智能摘要、错别字校对；可在「AI 助手」页配置或使用环境变量 `AI_BASE_URL`/`AI_API_KEY`/`AI_MODEL`（任意 OpenAI 兼容接口），未配置时摘要/校对/标题自动走本地规则降级
13. **跨平台同步**：知乎 / 小红书 / 微博格式适配与发布状态记录，可选 Webhook 推送（对接 RPA 或第三方同步工具，默认拦截本机/内网地址防 SSRF）
14. **插件化架构**：`plugins/` 目录加载插件，支持自定义排版主题与发布前后钩子（详见 `docs/插件开发指南.md`）
15. **发布前检查**：公众号兼容性（外链图片、脚本、不支持标签等）、标题/摘要长度、本地错别字、敏感词、正文图片清单与复制图片
16. **标签与检索**：图文支持标签，列表页可按标题/正文/标签搜索
17. **手动发布计划**：创建发布提醒、浏览器通知（每 30 秒轮询）、标记已发布并记录链接，支持导出 `.ics` 日历（含 VALARM 提前提醒）

## 四、文件结构

```
main.py              FastAPI 接口、统一发布流程、APScheduler 持久化调度与恢复
db.py                SQLite 模型：article / article_version / news_bundle / platform_sync / publish_task / template / wx_config / material / local_image / manual_publish_task / app_setting / apscheduler_jobs
wx_client.py         AppSecret 加密存储、稳定版 access_token 双层缓存与微信客户端
formatter.py         排版主题库、Markdown→公众号 HTML、一键排版优化与公众号兼容性检查
checks.py            发布前内容检查（标题/摘要/错别字/敏感词/图片清单）
ai.py                AI 助手（OpenAI 兼容调用、配置读写、结构化润色 + 本地降级）
cross_platform.py    跨平台格式适配（知乎/小红书/微博）与 Webhook 推送
plugin.py            插件加载器（发布钩子 + 自定义主题）
plugins/             插件目录（含示例 example_theme.py）
static/index.html    单文件前端（Vue 3 + Element Plus + wangEditor 5，CDN 引入）
.env                 公众号凭据配置（WECHAT_APP_ID / WECHAT_APP_SECRET）
build.spec           PyInstaller 单文件打包配置；build.bat 为 Windows 一键打包脚本
Dockerfile / docker-compose.yml  服务器一键部署
test_app.py          基于 mock 微信客户端的集成测试
requirements.txt     依赖清单
wx_publish.db        运行时自动生成的 SQLite 数据库
.wx_secret_key       自动生成的本地密钥文件（用于加密 AppSecret，勿提交）
```

## 五、本地运行

1. 安装依赖：`pip install -r requirements.txt`
2. 启动服务：`python main.py`（默认监听 `127.0.0.1:8000`；可用 `WX_HOST`、`WX_PORT` 覆盖。公网/局域网部署请改为 `WX_HOST=0.0.0.0` 并设置访问密码 `WX_ACCESS_PASSWORD`）
3. 浏览器打开 `http://localhost:8000`。默认是**手动模式**，无需填写 AppID；如需 API 模式，在「账号配置」页切换并填写 AppID / AppSecret，或使用 `.env` 的 `WX_APP_ID` / `WX_APP_SECRET`（兼容 `WECHAT_` 前缀）。其他可选环境变量：`WX_SECRET_KEY`（加密密钥）、`WX_SECRET_KEY_FILE`（密钥文件路径）、`WX_DB_PATH`（数据库路径）、`WX_UPLOAD_DIR`（本地上传目录，默认 `uploads`）
4. 使用流程（手动模式）：新建图文 → 上传封面/正文图片到本地素材库 → 编辑正文 → 发布检查 → 一键复制排版 → 到公众号后台粘贴并上传图片 → 手动发布；可在「发布记录」页创建发布提醒、标记已发布、导出 `.ics` 日历
5. 接口文档：`http://localhost:8000/docs`
6. 运行测试：`pytest -q`
7. 访问密码：设置 `WX_ACCESS_PASSWORD` 后，除 `/api/health` 外的所有 API 都需要在请求头 `X-Access-Password`（或查询参数 `access_password`）中提供密码；前端首次遇到 401 会弹窗要求输入。健康检查地址：`GET /api/health`

## 六、打包与部署（可选，用于定时任务常驻）

- **Windows 单文件打包**：`pip install pyinstaller` 后双击 `build.bat`（或执行 `python -m PyInstaller --clean --noconfirm build.spec`），生成 `dist/wxpublish.exe`；将其放在任意目录双击运行，数据库与密钥文件自动生成在 exe 同目录，访问 `http://localhost:8000`
- **Docker 一键部署**：`docker compose up -d --build`，数据、SQLite 数据库与本地素材在 `./data` 目录持久化；凭据与访问密码通过 `.env` 传入（`WX_APP_ID`、`WX_APP_SECRET`、`WX_ACCESS_PASSWORD`）；容器内默认 `WX_HOST=0.0.0.0`、`WX_UPLOAD_DIR=/app/data/uploads`
- 购买最低配置云服务器（1 核 2G 即可），将代码上传运行
- 如需微信回调验证，需配置备案域名和 HTTPS 证书
- 可使用 `nohup` 或 `systemd` 让程序后台常驻运行；定时发布任务在服务重启后会自动从数据库恢复

## 七、无 API 权限的手动模式（默认）

个人订阅号未认证或无法调用群发/素材接口时，无需依赖第三方在线工具，程序内置的手动模式即可完成全流程：

1. **本地素材库**：封面与正文图片保存在本地 `uploads/` 并按内容去重；在素材库点「复制图片」即可到公众号后台编辑器粘贴上传，复制排版后按发布检查里的图片清单逐张替换
2. **发布前检查**：检查标题/摘要长度、错别字、敏感词、公众号不兼容 HTML，以及本地/外链图片清单；本地图片会作为阻塞提醒，但不阻止查看与复制
3. **发布提醒**：在「发布记录」页创建计划，到点弹出页面/浏览器通知；可导出 `.ics` 导入系统日历，发布后回来「标记已发布」并记录文章链接
4. **AI 润色**：支持保留段落/标题/图片结构的润色结果一键应用回正文

手动模式完全不受微信接口权限限制；认证公众号仍可随时在「账号配置」切换为 API 模式使用自动同步与群发。
