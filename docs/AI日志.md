# AI 使用日志

按开发顺序记录。第 5、6 条缺少原始对话，提示词根据已有问题记录补述。第 11 条记录本轮 Codex 实际完成的工作。各条的修改说明区分开发时的做法与最终提交版本。

## 01　基础表与业务约束

**工具**　Codex

**Prompt**　请为 PostgreSQL 生成豆瓣系统的 users、movies、tags、movie_tags、reviews、lists、list_items、likes、follows 九张表，只写基础主键和外键，保存到 NewDouban_Project/database/schema.sql。

**AI 结果**　生成九张表的基础 DDL。

**是否修改**　是

**修改了什么**　我给 reviews 增加了用户与电影联合唯一、1～5 星检查，给 follows 增加了禁止自关注的检查，确定用 title 和 followee_id 命名，并为查询列建索引。当时我还给 likes、follows 的复合主键列重复加了 UNIQUE，后来在第 11 条整理时移除。

## 02　评分触发器

**工具**　Codex

**Prompt**　请在 PostgreSQL 中为 reviews 的 INSERT、UPDATE、DELETE 编写触发器，重算对应 movie_id 的平均分并更新 movies.avg_rating，保存到 database/triggers.sql。

**AI 结果**　通过旧、新电影编号确定重算范围，同时更新 avg_rating 和 rating_count。删除时从 OLD 取值，改换电影时两部电影都重算。最后一条评分删除后 AVG 为 NULL，用 COALESCE 将均分恢复为 0。

**是否修改**　是

**修改了什么**　初稿在重算前用 PERFORM、ORDER BY 和 FOR NO KEY UPDATE 显式锁定电影行。我考虑到课程演示以顺序操作为主，去掉了这段预加锁逻辑。最终变量为 target_movie_id_old 和 target_movie_id_new，显式写出 := NULL，便于理解各操作的取值分支。保留按明细重算的方式，避免手动维护累计分值。简化锁逻辑后，顺序操作的测试结果不能直接推及高并发写入。

## 03　观看状态与社区动态

**工具**　DeepSeek

**Prompt**　请再根据课件需求查看我这个最终版的 schema.sql 是否满足要求。

**AI 结果**　对照课件指出九张表还没有单独记录观看状态和社区动态。

**是否修改**　是

**修改了什么**　在原九张表基础上增加 user_movie_status 和 activities。前者按用户与电影保存当前状态，后者逐条保留事件，表数增至 11 张。

## 04　电影采集脚本

**工具**　Codex

**Prompt**　请用 Python、requests 和 BeautifulSoup 爬取豆瓣 Top250 前两页，目标 50 部。提取片名、年份、导演、简介和前三个标签，设置 User-Agent 和 time.sleep()，清理空白后写入 movies.csv。表头为 title、release_year、director、summary、tags，脚本保存为 spider/spider.py。

**AI 结果**　得到从榜单提取电影链接、访问详情、清洗文本和写入 CSV 的 Python 脚本。

**是否修改**　是

**修改了什么**　后续给年份、导演和简介增加缺失值处理，采集文件改为 movies_crawled.csv，避免覆盖补有来源分的正式 movies.csv。请求头和访问限制的排查见第 5、6 条。

## 05　排查详情页字段缺失

**工具**　DeepSeek

**Prompt**　（据原日志补述，非逐字原文）Top250 列表能读到，但第一部电影就报 ValueError“详情不完整，请检查页面结构或访问限制”，找不到年份和导演。怎么检查返回的页面和 Session 请求头？

**AI 结果**　原日志记录的排查方向是分别检查列表页与详情页的响应、浏览器请求头和 Cookie。未保留 DeepSeek 的逐字回复。

**是否修改**　是

**修改了什么**　我在浏览器开发者工具中核对请求头，调整 Session 的 Cookie 设置，去掉复制时带入的换行。提交版从环境变量读取可选 Cookie，日志不保存凭据。

## 06　HTTP 429 与离线导入

**工具**　DeepSeek

**Prompt**　（据原日志补述，非逐字原文）采集完前 8 部电影后出现 HTTP 429 Too Many Requests。这是什么原因？继续重试会有什么影响，怎样在暂停采集后先验证导入流程？

**AI 结果**　解释了 HTTP 429 表示请求受到频率限制，持续高频重试可能加重限制。

**是否修改**　是

**修改了什么**　我暂停采集，先用 20 条电影资料和 30 条临时记录测试。pgAdmin 导入失败后改用 Python，初版漏写标签关系。后来请 Codex 协助整理 50 部真实电影、来源分、标签关联和示例短评。最终 mock_data.py 仅校验 CSV，import_to_db.py 负责事务导入。

## 07　注册与登录

**工具**　Codex

**Prompt**　请用 Flask 和 psycopg2 连接 PostgreSQL，以字典配置连接。实现 /api/register，接收 username、nickname、password 并用 Werkzeug 哈希密码。实现 /api/login，验证密码后签发 JWT，使用 flask-cors 配置跨域。

**AI 结果**　生成 app.py，包含数据库连接、注册、登录和跨域配置。

**是否修改**　是

**修改了什么**　为便于本地调试，我将 DB_CONFIG 改成本机的固定连接参数。提交前将口令改为从环境变量或终端读取，采集用的 Cookie 也从源码中移除。

## 08　电影检索与详情

**工具**　Codex

**Prompt**　请在已跑通的 app.py 中新增 GET /api/movies，按 keyword 模糊搜索片名、按 tag 关联筛选，每页默认 20 条，返回 id、title、release_year、director、avg_rating、rating_count。新增 `GET /api/movies/<int:movie_id>`，返回基本信息、标签、短评和作者昵称。

**AI 结果**　列表支持组合查询与分页，详情分别查标签和短评，并关联 users 获取昵称。

**是否修改**　是

**修改了什么**　为了在浏览器直接查看中文，我设置了 `app.json.ensure_ascii = False`。Flask 显示 Debug mode off，修改后需要重启服务再访问 /api/movies，确认中文和分页结果。

## 09　互动接口与双账号测试

**工具**　Codex

**Prompt**　请从 Authorization 的 Bearer 令牌中验证 JWT，用 @token_required 传入用户编号。新增 POST /api/reviews，同时记录“发表了短评”的动态。新增 POST /api/likes 和 POST /api/follows，处理重复打分、重复点赞和关注自己。

**AI 结果**　补充鉴权装饰器和三个写接口，短评与动态共用一个事务。

**是否修改**　是

**修改了什么**　我在发短评后打开 pgAdmin 查询 movies，核对 avg_rating 和 rating_count。重复打分、点赞和关注都返回 409。原测试中第二个账号实际编号为 3，脚本却把 2 当作自己的编号，当时返回的 404 表示目标用户不存在。后来用注册响应中的实际 ID 重测，返回 400“不能关注自己”。同时检查接口响应和数据库记录，确认评分同步由触发器完成。后续我请 Codex 补齐短评修改与删除、片单管理、个人记录、关注动态和统计接口，并用两个账号检查操作权限。我重新初始化数据库、导入电影并运行测试，保存了 64 次请求的输出。

## 10　浏览器页面

**工具**　Codex

**Prompt**　请在 frontend/index.html 中用原生 JavaScript 和 Fetch 实现登录、localStorage 保存 JWT、自动读取电影列表及打分。只显示标题、导演和均分，评分默认 5，提交后弹窗并刷新，注意跨域。

**AI 结果**　生成单文件页面，调用 /api/login、/api/movies 和 /api/reviews。

**是否修改**　是

**修改了什么**　第一次直接打开页面时遇到跨域问题。我核对后端 Flask-CORS 配置，并检查打分请求是否携带 Authorization 请求头。前者处理跨域访问，后者用于登录鉴权。联调后可以看到打分成功提示和刷新后的平均分。后续补上退出登录，由页面清除本地令牌。

## 11　对照评分细则优化与本机复测（2026-12-16）

**工具**　Codex

**Prompt**　（本轮请求摘要）对照《大作业二：豆瓣系统开发.pdf》，补齐非空和范围约束，删除重复声明和索引，增加四个查询索引。同步字段字典和 ER 图，在本机 PostgreSQL 重建后跑完 64 次请求，再用 psql 验证 6 星、重复评分、自关注，整理五项日志和报告第 4 节。

**AI 结果**　按要求更新 schema.sql、数据库设计与测试文档，渲染 ER 图，整理本日志和项目报告。本机 PostgreSQL 17.12 复测通过 64 次 HTTP 请求、3 条指定 SQL 和 9 条新增约束用例。另在数据库副本中验证重复导入和浏览器登录、打分、退出。

**是否修改**　是（Codex 按本轮要求修改原项目，未记录后续人工改动）

**修改了什么**　补齐 6 列 NOT NULL 和 2 个统计 CHECK。移除 likes、follows 的重复 UNIQUE 及两个重叠索引，增加标签反查、点赞计数、粉丝查询、近期动态四个索引，动态复合索引替代原单列索引。首次启动时子进程使用了缺少 psycopg2 的系统 Python，改用虚拟环境解释器后从建表开始重跑。保存[接口输出](evidence/http_64.txt)与[数据库报错](evidence/psql_constraints.txt)，并标明第 5、6 条的补述来源。
