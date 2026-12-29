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

1. **专业级排版引擎**：内置简约/科技/文艺/财经 4 套主题 + **自定义排版模板**（页面配置、AI 生成 JSON 批量导入，规范见 `docs/模板配置规范.md` 与 `docs/模板配置规范.json`，手动指南见 `docs/模板配置指南.md`），支持 Markdown 原生输入、一键排版优化（清除冗余格式、段落间距、图片居中、两端对齐、统一字号色值），一键复制带内联样式排版到公众号后台（无 API 权限也可用），支持导出带样式 HTML 文件
2. **沉浸式编辑**：Vue 3 + Element Plus 左右分栏，左侧富文本 / Markdown 编辑、右侧实时手机预览，30 秒自动保存草稿，封面上传+裁剪预览
3. **稳定定时发布**：APScheduler + SQLAlchemyJobStore 持久化调度，服务重启/宕机恢复后任务保留并自动补跑（1 小时宽限），失败自动重试 2 次并记录原因
4. **草稿版本历史**：自动保存最近 10 个版本，支持版本与当前草稿段落级对比、一键回退（回退前自动备份当前内容）
5. **多图文可视化编排**：支持最多 8 条图文组合，拖拽/上下移调整顺序、整体手机预览，一键同步为单条微信多图文素材并发布
6. **数据复盘**：一键同步单篇群发图文的阅读/在看/分享/收藏数据到发布记录，提供按阅读量/分享率排序的内容效果榜单与最佳发布时间推荐
7. **双模式兼容**：API 模式认证公众号直接群发；排版模式一键复制格式粘贴到公众号后台
8. **单账号配置**：填写一次 AppID/AppSecret 永久生效，Fernet 加密存储，也支持 `.env` 的 `WECHAT_APP_ID`/`WECHAT_APP_SECRET`；采用微信**稳定版 access_token** 接口 + 内存/SQLite 双层缓存，40001 自动强制刷新并重试，常见微信错误码自动翻译为大白话提示与解决建议
9. **素材管理**：图片一键上传到微信永久素材库，本地同步素材列表
10. **发布记录**：历史发布列表、执行状态、重试次数、失败原因、阅读/在看/分享数据追溯
11. **基础数据**：自动拉取图文阅读、点赞、分享等核心数据
12. **AI 助手**：标题优化、内容润色、智能摘要、错别字校对；支持任意 OpenAI 兼容接口（`AI_BASE_URL`/`AI_API_KEY`/`AI_MODEL`），未配置时摘要/校对/标题自动走本地规则降级
13. **跨平台同步**：知乎 / 小红书 / 微博格式适配与发布状态记录，可选 Webhook 推送（对接 RPA 或第三方同步工具）
14. **插件化架构**：`plugins/` 目录加载插件，支持自定义排版主题与发布前后钩子（详见 `docs/插件开发指南.md`）

## 四、文件结构

```
main.py              FastAPI 接口、统一发布流程、APScheduler 持久化调度与恢复
db.py                SQLite 模型：article / article_version / news_bundle / platform_sync / publish_task / template / wx_config / material / apscheduler_jobs
wx_client.py         AppSecret 加密存储、稳定版 access_token 双层缓存与微信客户端
formatter.py         排版主题库、Markdown→公众号 HTML 与一键排版优化
ai.py                AI 助手（OpenAI 兼容调用 + 本地降级）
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
2. 启动服务：`python main.py`（默认监听 `0.0.0.0:8000`，局域网/公网可访问；如仅本机使用可运行 `uvicorn main:app --host 127.0.0.1 --port 8000`）
3. 浏览器打开 `http://localhost:8000`，在 `.env` 中填写 `WECHAT_APP_ID` / `WECHAT_APP_SECRET`，或在「账号配置」页填写 AppID / AppSecret（也可用环境变量 `WX_APP_ID`、`WX_APP_SECRET` 提供；`WX_SECRET_KEY` 可指定加密密钥，`WX_SECRET_KEY_FILE` 可指定密钥文件路径，`WX_DB_PATH` 可指定数据库路径）
4. 使用流程：新建图文 → 上传封面图 → 编辑正文（插入图片自动上传微信永久素材）→ 保存草稿 → 同步到微信素材 → 立即发布或定时发布；无 API 权限可直接点「一键复制排版」粘贴到公众号后台；发布记录、素材列表、基础数据可在对应标签页查看
5. 接口文档：`http://localhost:8000/docs`
6. 运行测试：`pytest -q`

## 六、打包与部署（可选，用于定时任务常驻）

- **Windows 单文件打包**：`pip install pyinstaller` 后双击 `build.bat`（或执行 `python -m PyInstaller --clean --noconfirm build.spec`），生成 `dist/wxpublish.exe`；将其放在任意目录双击运行，数据库与密钥文件自动生成在 exe 同目录，访问 `http://localhost:8000`
- **Docker 一键部署**：`docker compose up -d --build`，数据在 `./data` 目录持久化，凭据通过 `.env` 传入
- 购买最低配置云服务器（1 核 2G 即可），将代码上传运行
- 如需微信回调验证，需配置备案域名和 HTTPS 证书
- 可使用 `nohup` 或 `systemd` 让程序后台常驻运行；定时发布任务在服务重启后会自动从数据库恢复

## 七、无 API 权限的轻量替代方案

如果你的个人订阅号未认证、无法调用群发接口，推荐更实用的个人方案：

1. **本地排版工具**：使用 `md2all`、`WeChat Format` 等在线 Markdown 转公众号排版工具，写完直接复制到后台
2. **定时提醒发布**：配合系统日历/待办软件设置发布提醒，手动到公众号后台发送
3. **素材本地管理**：用 Notion/语雀管理图文草稿，需要时复制粘贴

这种方式完全不受微信接口权限限制，是个人未认证订阅号最高效的解决方案。
