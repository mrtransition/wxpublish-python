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

## 三、核心功能（v2 个人精品版，按 `docs/v2.md` 升级）

1. **专业级排版引擎**：正文 15px / 1.75 倍行高 / #3f3f3f / 两端对齐、段落 1.5em、图片居中，一键复制排版到公众号后台（无 API 权限也可用）
2. **沉浸式编辑**：Vue 3 + Element Plus 左右分栏，左侧编辑、右侧实时手机预览，30 秒自动保存草稿，封面上传+裁剪预览
3. **稳定定时发布**：APScheduler + SQLAlchemyJobStore 持久化调度，服务重启/宕机恢复后任务保留并自动补跑（1 小时宽限），失败自动重试 2 次并记录原因
4. **双模式兼容**：API 模式认证公众号直接群发；排版模式一键复制格式粘贴到公众号后台
5. **单账号配置**：填写一次 AppID/AppSecret 永久生效，Fernet 加密存储，也支持 `.env` 的 `WECHAT_APP_ID`/`WECHAT_APP_SECRET`，access_token 自动刷新
6. **素材管理**：图片一键上传到微信永久素材库，本地同步素材列表
7. **发布记录**：历史发布列表、执行状态、重试次数、失败原因追溯
8. **基础数据**：自动拉取图文阅读、点赞、分享等核心数据

## 四、文件结构

```
main.py              FastAPI 接口、统一发布流程、APScheduler 持久化调度与恢复
db.py                SQLite 模型：article / publish_task / wx_config / material / apscheduler_jobs
wx_client.py         AppSecret 加密存储、access_token 自动刷新与微信客户端
static/index.html    单文件前端（Vue 3 + Element Plus + wangEditor 5，CDN 引入）
.env                 公众号凭据配置（WECHAT_APP_ID / WECHAT_APP_SECRET）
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

## 六、公网部署（可选，用于定时任务常驻）

- 购买最低配置云服务器（1 核 2G 即可），将代码上传运行
- 如需微信回调验证，需配置备案域名和 HTTPS 证书
- 可使用 `nohup` 或 `systemd` 让程序后台常驻运行；定时发布任务在服务重启后会自动从数据库恢复

## 七、无 API 权限的轻量替代方案

如果你的个人订阅号未认证、无法调用群发接口，推荐更实用的个人方案：

1. **本地排版工具**：使用 `md2all`、`WeChat Format` 等在线 Markdown 转公众号排版工具，写完直接复制到后台
2. **定时提醒发布**：配合系统日历/待办软件设置发布提醒，手动到公众号后台发送
3. **素材本地管理**：用 Notion/语雀管理图文草稿，需要时复制粘贴

这种方式完全不受微信接口权限限制，是个人未认证订阅号最高效的解决方案。
