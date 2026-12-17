# 新豆瓣 · 电影评分与社区互动

项目用 PostgreSQL 存储电影和用户记录，Flask 提供接口，浏览器页面使用原生 JavaScript。下文以 Windows PowerShell 为例，起始目录为 `NewDouban_Project`。

[数据库设计](docs/数据库设计文档.md) · [测试结果](docs/测试文档.md) · [测试复现](docs/测试复现.md) · [AI 使用日志](docs/AI日志.md) · [项目完成报告](docs/项目完成报告.md)

随附 50 部真实电影。使用这批数据执行的 64 次 HTTP 请求全部通过，测试记录按课程要求整理为 46 个检查点。另有 12 条 psql 非法写入均被目标约束拒绝。

**首次运行顺序**　`database/schema.sql` → `database/triggers.sql` → `python spider/import_to_db.py` → `python app.py` → `python test_api.py` → `frontend/index.html`。

> **已完成初始化和导入的数据库请直接从第 4 步开始。** 当前 schema.sql 开头使用 DROP TABLE … CASCADE，会删除 11 张旧表及其中数据。只在新建空库或已备份且明确要重置的演示库执行。

## 准备环境

准备 Python 3.10 或更高版本、已启动的 PostgreSQL 和命令行工具 psql、createdb。若找不到命令，先将本机 PostgreSQL 的 bin 目录加入 PATH。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
$env:PGCLIENTENCODING = "UTF8"
$env:PYTHONUTF8 = "1"
```

[导入脚本](spider/import_to_db.py)和[后端](backend/app.py)默认连接 `localhost:5432` 的 `new_douban` 库，用户名为 `postgres`。运行两个脚本时按提示输入本机 PostgreSQL 密码，输入内容不会显示。已有本机认证配置可直接回车。也可通过 `PGHOST`、`PGPORT`、`PGDATABASE`、`PGUSER` 和 `PGPASSWORD` 设置连接参数。自定义连接时，请同步调整下面的命令，并让两个终端使用相同配置。

## 1. 建库与执行 schema.sql

在项目根目录执行。已有空库可跳过 createdb。逐条确认成功后再继续。

```powershell
createdb -h localhost -p 5432 -U postgres -E UTF8 new_douban
psql -h localhost -p 5432 -U postgres -d new_douban -v ON_ERROR_STOP=1 -f database/schema.sql
```

## 2. 安装评分触发器

```powershell
psql -h localhost -p 5432 -U postgres -d new_douban -v ON_ERROR_STOP=1 -f database/triggers.sql
```

也可在 pgAdmin 的 new_douban 库中依次运行上述两个 SQL 文件。

## 3. 导入示例数据

```powershell
python spider/import_to_db.py
```

导入器在一个事务内写入电影、标签、关联、示例用户和短评。重复运行时按片名和年份匹配电影，同名同年时只更新最小 ID 的记录。若需清理的旧测试电影仍有关联的短评、片单条目、观看状态或动态，脚本会回滚并提示电影 ID。

在空库导入后应有 **50 部电影、20 个标签、131 条关联、3 个演示账号、8 条原创示例短评**。重复导入不重复评分。示例账号使用随机口令，演示请另行注册。十分制来源评分 source_score 与站内五星 avg_rating 分开统计。

```sql
SELECT (SELECT count(*) FROM movies) AS movies,
       (SELECT count(*) FROM tags) AS tags,
       (SELECT count(*) FROM movie_tags) AS links,
       (SELECT count(*) FROM reviews) AS reviews;
SELECT title, source_score, avg_rating, rating_count
FROM movies WHERE title = '肖申克的救赎';
```

## 4. 启动 Flask

在终端一从项目根目录进入 backend，保持服务运行。

```powershell
Set-Location backend
python app.py
```

访问 [电影列表](http://127.0.0.1:5000/api/movies) 可检查服务。

## 5. 运行自动化测试

另开终端二，从项目根目录执行。不要使用 Python 的 -O 选项，避免跳过断言和其中的请求。

```powershell
.\.venv\Scripts\Activate.ps1
Set-Location backend
python test_api.py
```

默认地址为 `http://127.0.0.1:5000/api`，可用 API_BASE 覆盖。脚本打印状态码及隐藏令牌后的响应。每次运行会新增两个随机账号，并保留观看状态及相关动态。测试生成的短评、点赞、关注和片单会在流程中清理。使用随附样本时，最后一行显示

> 全部通过，共 64 次 HTTP 请求，电影 50 部。

[查看 46 个检查点、9 张接口测试截图和手工测试记录](docs/测试文档.md)

在同一库中继续执行[原生约束测试](docs/测试文档.md#postgresql-原生约束测试)。先核对示例用户和电影编号，再按文档分别执行每条 SQL。可对照[本轮 HTTP 输出](docs/evidence/http_64.txt)与[psql 报错](docs/evidence/psql_constraints.txt)。

## 6. 打开前端

前端打开 [frontend/index.html](frontend/index.html)，也可在项目根目录执行 `python -m http.server 8000 --bind 127.0.0.1 --directory frontend` 后访问 [本地页面](http://127.0.0.1:8000/)。页面提供登录、退出、首批电影及打分。先在浏览器开发者工具控制台运行一次以下注册示例，再用该账号登录。口令仅作本机演示。

```javascript
fetch("http://127.0.0.1:5000/api/register", {
  method: "POST", headers: {"Content-Type":"application/json"},
  body: JSON.stringify({username:"demo_local",nickname:"影迷",password:"LocalDemo_123!"})
}).then(r => r.json()).then(console.log)
```

JWT 有效期两小时。未固定 JWT_SECRET_KEY 时重启后需重新登录。退出时浏览器删除本地令牌，服务端不维护撤销名单。默认 Flask-CORS 允许跨域，设置 CORS_ORIGIN 时请与页面来源保持一致。

## 7. API 速查

下表路径均以 `/api` 为前缀。带鉴权的请求使用 `Authorization: Bearer <token>`。冒号参数替换为真实数字 ID，不能假设前两个用户编号为 1、2。

| 功能 | 方法与路径 | 输入或返回 | 鉴权 |
|---|---|---|---|
| 注册登录 | POST /register、POST /login | username、password，注册另传 nickname | 否 |
| 电影 | GET /movies、GET /movies/:id | keyword、tag、page、limit，详情含标签、短评及 like_count | 否 |
| 榜单和分布 | GET /movies?sort=rating、GET /movies/:id/rating_distribution | 只排已评分电影，按均分、人数降序和 ID 升序，distribution 含 1 至 5 档 | 否 |
| 短评 | POST /reviews、PUT 或 DELETE /reviews/:id | 新增传 movie_id、rating、content，修改传后两项，修改删除限本人 | 是 |
| 点赞 | POST /likes、DELETE /likes/:review_id | 新增传 review_id | 是 |
| 关注 | POST /follows、DELETE /follows/:followee_id | 新增传 followee_id | 是 |
| 关系查询 | GET /users/:id/following、GET /users/:id/followers | 公开 ID 和昵称 | 否 |
| 关注动态 | GET /feed/activities | 关注对象最近 50 条事件，短评附当前版本，已删除时正文为空 | 是 |
| 观看状态 | PUT /movies/:id/status | status 取想看、在看、看过 | 是 |
| 个人记录与退出 | GET /me/records、POST /logout | statuses、reviews、lists，退出由客户端删除 JWT | 是 |
| 浏览片单 | GET /lists、GET /lists/:id | 可用 user_id 筛选，详情含 items | 否 |
| 创建、删除片单 | POST /lists、DELETE /lists/:id | 新增传 name 和可选 description | 是 |
| 管理条目 | POST /lists/:id/items、DELETE /lists/:id/items/:movie_id | 新增传 movie_id 和可选 note，限片单创建者 | 是 |

## 8. 数据来源与采集

[movies.csv](spider/movies.csv) 保存实际导入的 50 部电影。前 24 部的片名和来源分与本地豆瓣 Top250 榜单快照一致，[快照摘录](spider/source_snapshot.csv) 保留榜单序号、片名、评分和原条目地址，便于追溯。其他来源分参考 [公开历史记录](https://github.com/ConmyCao/Crawler/blob/master/result.txt)。评分为历史值。简介另行整理，8 条站内短评是为演示编写的样例。

`python spider/mock_data.py` 只校验 CSV。`spider/spider.py` 是开发时的采集脚本，使用 requests 和 BeautifulSoup，清理文本空白后写入独立的 `movies_crawled.csv`。该文件有五列，不含来源分，不能直接替换正式数据。可选的 `DOUBAN_COOKIE` 从本机环境读取。运行课程演示无需联网采集。

