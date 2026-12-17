import os
import secrets
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
import psycopg2
from flask import Flask, jsonify, request
from flask_cors import CORS
from psycopg2.extras import RealDictCursor
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)
app.json.ensure_ascii = False  # 让 Flask 直接返回中文，不转义成 Unicode
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
CORS(app, resources={r"/api/.*": {"origins": os.getenv("CORS_ORIGIN", "*")}})

DB_CONFIG = {
    "host": os.getenv("PGHOST", "localhost"),
    "port": os.getenv("PGPORT", "5432"),
    "dbname": os.getenv("PGDATABASE", "new_douban"),
    "user": os.getenv("PGUSER", "postgres"),
    "password": os.getenv("PGPASSWORD"),
    "connect_timeout": 5,
}

# 本地开发可使用临时密钥。部署时为所有进程设置相同的 JWT_SECRET_KEY。
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY") or secrets.token_hex(32)


def read_fields(*names):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    fields = {}
    for name in names:
        value = data.get(name)
        if not isinstance(value, str) or not value.strip():
            return None
        # 密码保留原始空格。
        fields[name] = value if name == "password" else value.strip()
    return fields


@app.errorhandler(psycopg2.Error)
def database_error(error):
    if isinstance(error, psycopg2.errors.UniqueViolation):
        return jsonify(error="记录已存在，请勿重复提交"), 409
    if isinstance(error, psycopg2.errors.ForeignKeyViolation):
        return jsonify(error="关联记录不存在"), 404
    if isinstance(error, (psycopg2.errors.CheckViolation, psycopg2.DataError,
                          psycopg2.errors.NotNullViolation)):
        return jsonify(error="输入不符合字段约束"), 400
    app.logger.error("数据库操作失败：%s", type(error).__name__)
    return jsonify(error="数据库操作失败"), 500


@app.post("/api/register")
def register():
    data = read_fields("username", "nickname", "password")
    if not data:
        return jsonify(error="用户名、昵称和密码必须为非空字符串"), 400
    if len(data["username"]) > 50 or len(data["nickname"]) > 50:
        return jsonify(error="用户名和昵称均不能超过 50 个字符"), 400

    password_hash = generate_password_hash(data["password"])
    try:
        with closing(psycopg2.connect(**DB_CONFIG)) as conn:
            with conn, conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO users (username, nickname, password_hash)
                       VALUES (%s, %s, %s) RETURNING id""",
                    (data["username"], data["nickname"], password_hash),
                )
                user_id = cur.fetchone()[0]
    except psycopg2.errors.UniqueViolation:
        return jsonify(error="用户名已存在"), 409

    return jsonify(message="注册成功", user_id=user_id), 201


@app.post("/api/login")
def login():
    data = read_fields("username", "password")
    if not data:
        return jsonify(error="用户名和密码必须为非空字符串"), 400

    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, password_hash FROM users WHERE username = %s",
                (data["username"],),
            )
            user = cur.fetchone()

    if not user or not check_password_hash(user[1], data["password"]):
        return jsonify(error="用户名或密码错误"), 401

    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": str(user[0]), "iat": now, "exp": now + timedelta(hours=2)},
        JWT_SECRET_KEY,
        algorithm="HS256",
    )
    return jsonify(message="登录成功", token=token), 200


@app.get("/api/movies")
def list_movies():
    ranked = request.args.get("sort") == "rating"
    keyword = request.args.get("keyword", "").strip()
    tag = request.args.get("tag", "").strip()
    try:
        page = int(request.args.get("page", "1"))
        limit = int(request.args.get("limit", "20"))
    except ValueError:
        return jsonify(error="page 和 limit 必须是整数"), 400
    if not 1 <= page <= 2147483647 or not 1 <= limit <= 100:
        return jsonify(error="page 必须为正整数，limit 必须在 1 到 100 之间"), 400

    # 将用户输入的 % 和 _ 作为普通字符匹配。
    keyword = keyword.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    sql = """
        SELECT m.id, m.title, m.release_year, m.director,
               m.avg_rating::float8 AS avg_rating, m.rating_count
        FROM movies AS m
        WHERE m.title ILIKE %s ESCAPE '!'
          AND (%s = '' OR EXISTS (
              SELECT 1
              FROM movie_tags AS mt
              JOIN tags AS t ON t.id = mt.tag_id
              WHERE mt.movie_id = m.id AND t.name = %s
          ))
          AND (NOT %s OR m.rating_count > 0)
        ORDER BY CASE WHEN %s THEN m.avg_rating END DESC NULLS LAST,
                 CASE WHEN %s THEN m.rating_count END DESC, m.id
        LIMIT %s OFFSET %s
    """
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # 多读一条，判断是否还有下一页。
            cur.execute(sql, (f"%{keyword}%", tag, tag, ranked, ranked, ranked,
                              limit + 1, (page - 1) * limit))
            rows = cur.fetchall()

    return jsonify(movies=rows[:limit], page=page, limit=limit, has_more=len(rows) > limit)


@app.get("/api/movies/<int:movie_id>")
def movie_detail(movie_id):
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """SELECT id, title, release_year, director, summary,
                          source_score::float8 AS source_score,
                          avg_rating::float8 AS avg_rating, rating_count
                   FROM movies WHERE id = %s""",
                (movie_id,),
            )
            movie = cur.fetchone()
            if movie is None:
                return jsonify(error="电影不存在"), 404

            # 分别查询标签和短评，避免多标签导致短评重复。
            cur.execute(
                """SELECT t.name FROM movie_tags AS mt
                   JOIN tags AS t ON t.id = mt.tag_id
                   WHERE mt.movie_id = %s ORDER BY t.name""",
                (movie_id,),
            )
            movie["tags"] = [row["name"] for row in cur.fetchall()]

            cur.execute(
                """SELECT r.id, r.user_id, u.nickname, r.rating, r.content, r.created_at,
                          (SELECT count(*) FROM likes l WHERE l.review_id=r.id) AS like_count
                   FROM reviews AS r
                   LEFT JOIN users AS u ON u.id = r.user_id
                   WHERE r.movie_id = %s
                   ORDER BY r.created_at DESC, r.id DESC""",
                (movie_id,),
            )
            movie["reviews"] = cur.fetchall()
            for review in movie["reviews"]:
                review["created_at"] = review["created_at"].isoformat()

    return jsonify(movie)


def valid_id(value):
    return type(value) is int and 1 <= value <= 2147483647


def token_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        parts = request.headers.get("Authorization", "").split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return jsonify(error="请提供 Bearer 登录令牌"), 401
        try:
            payload = jwt.decode(
                parts[1], JWT_SECRET_KEY, algorithms=["HS256"],
                options={"require": ["exp", "sub"]},
            )
            user_id = int(payload["sub"])
            if not valid_id(user_id):
                raise ValueError
        except jwt.ExpiredSignatureError:
            return jsonify(error="登录已过期，请重新登录"), 401
        except (jwt.InvalidTokenError, ValueError, TypeError):
            return jsonify(error="登录令牌无效，请重新登录"), 401
        return view(user_id, *args, **kwargs)

    return wrapped


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.post("/api/reviews")
@token_required
def create_review(user_id):
    data = json_body()
    movie_id = data.get("movie_id")
    rating = data.get("rating")
    content = data.get("content")
    if not valid_id(movie_id):
        return jsonify(error="请提供有效的电影 ID"), 400
    if type(rating) is not int or not 1 <= rating <= 5:
        return jsonify(error="评分必须是 1 到 5 的整数"), 400
    if not isinstance(content, str) or not content.strip() or "\x00" in content:
        return jsonify(error="请填写有效的短评内容"), 400

    try:
        with closing(psycopg2.connect(**DB_CONFIG)) as conn:
            # 同一事务中保存短评和动态，任一写入失败都会回滚。
            with conn, conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO reviews (user_id, movie_id, rating, content)
                       VALUES (%s, %s, %s, %s) RETURNING id""",
                    (user_id, movie_id, rating, content.strip()),
                )
                review_id = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO activities (user_id, action_type, target_movie_id)
                       VALUES (%s, %s, %s)""",
                    (user_id, "发表了短评", movie_id),
                )
    except psycopg2.errors.UniqueViolation as exc:
        if exc.diag.table_name != "reviews":
            raise
        return jsonify(error="你已经给这部电影打过分了，请勿重复评分"), 409
    except psycopg2.errors.ForeignKeyViolation:
        return jsonify(error="电影或用户不存在"), 404
    return jsonify(message="短评发表成功", review_id=review_id), 201


@app.post("/api/likes")
@token_required
def like_review(user_id):
    review_id = json_body().get("review_id")
    if not valid_id(review_id):
        return jsonify(error="请提供有效的短评 ID"), 400
    try:
        with closing(psycopg2.connect(**DB_CONFIG)) as conn:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO likes (user_id, review_id) VALUES (%s, %s)",
                    (user_id, review_id),
                )
    except psycopg2.errors.UniqueViolation:
        return jsonify(error="你已经点赞过这条短评了"), 409
    except psycopg2.errors.ForeignKeyViolation:
        return jsonify(error="短评或用户不存在"), 404
    return jsonify(message="点赞成功"), 201


@app.post("/api/follows")
@token_required
def follow_user(user_id):
    followee_id = json_body().get("followee_id")
    if not valid_id(followee_id):
        return jsonify(error="请提供有效的用户 ID"), 400
    try:
        with closing(psycopg2.connect(**DB_CONFIG)) as conn:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO follows (follower_id, followee_id) VALUES (%s, %s)",
                    (user_id, followee_id),
                )
    except psycopg2.errors.CheckViolation:
        return jsonify(error="不能关注自己"), 400
    except psycopg2.errors.UniqueViolation:
        return jsonify(error="你已经关注过该用户了"), 409
    except psycopg2.errors.ForeignKeyViolation:
        return jsonify(error="用户不存在"), 404
    return jsonify(message="关注成功"), 201


@contextmanager
def transaction():
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur


def log_activity(cur, user_id, action, movie_id=None):
    cur.execute("""INSERT INTO activities(user_id,action_type,target_movie_id)
                   VALUES(%s,%s,%s)""", (user_id, action, movie_id))


@app.route("/api/reviews/<int:review_id>", methods=["PUT", "DELETE"])
@token_required
def change_review(user_id, review_id):
    editing = request.method == "PUT"
    if editing:
        body = json_body()
        rating, content = body.get("rating"), body.get("content")
        if type(rating) is not int or not 1 <= rating <= 5:
            return jsonify(error="评分必须是 1 到 5 的整数"), 400
        if not isinstance(content, str) or not content.strip() or "\x00" in content:
            return jsonify(error="请填写有效的短评内容"), 400
    with transaction() as cur:
        cur.execute("SELECT user_id,movie_id FROM reviews WHERE id=%s FOR UPDATE", (review_id,))
        row = cur.fetchone()
        if not row:
            return jsonify(error="短评不存在"), 404
        if row["user_id"] != user_id:
            return jsonify(error="只能操作自己的短评"), 403
        if editing:
            cur.execute("UPDATE reviews SET rating=%s,content=%s WHERE id=%s",
                        (rating, content.strip(), review_id))
        else:
            cur.execute("DELETE FROM reviews WHERE id=%s", (review_id,))
        action = "修改了短评" if editing else "删除了短评"
        log_activity(cur, user_id, action, row["movie_id"])
    return jsonify(message=action, review_id=review_id)


@app.delete("/api/likes/<int:review_id>")
@token_required
def unlike(user_id, review_id):
    with transaction() as cur:
        cur.execute("DELETE FROM likes WHERE user_id=%s AND review_id=%s", (user_id, review_id))
        if not cur.rowcount:
            return jsonify(error="未点赞该短评"), 404
    return jsonify(message="已取消点赞")


@app.delete("/api/follows/<int:followee_id>")
@token_required
def unfollow(user_id, followee_id):
    with transaction() as cur:
        cur.execute("DELETE FROM follows WHERE follower_id=%s AND followee_id=%s",
                    (user_id, followee_id))
        if not cur.rowcount:
            return jsonify(error="未关注该用户"), 404
    return jsonify(message="已取消关注")


@app.get("/api/users/<int:user_id>/following", defaults={"kind": "following"})
@app.get("/api/users/<int:user_id>/followers", defaults={"kind": "followers"})
def connections(user_id, kind):
    with transaction() as cur:
        cur.execute("SELECT 1 FROM users WHERE id=%s", (user_id,))
        if not cur.fetchone():
            return jsonify(error="用户不存在"), 404
        # 两个固定路由决定关注方向，查询只返回公开资料。
        if kind == "following":
            query = """SELECT u.id,u.nickname FROM follows f JOIN users u ON u.id=f.followee_id
                       WHERE f.follower_id=%s ORDER BY f.created_at DESC,u.id"""
        else:
            query = """SELECT u.id,u.nickname FROM follows f JOIN users u ON u.id=f.follower_id
                       WHERE f.followee_id=%s ORDER BY f.created_at DESC,u.id"""
        cur.execute(query, (user_id,))
        return jsonify({kind: cur.fetchall()})


@app.get("/api/feed/activities")
@token_required
def feed(user_id):
    with transaction() as cur:
        # activities 没有 review_id，仅在评价仍存在时附上当前版本。
        cur.execute("""SELECT a.id,a.user_id,u.nickname,a.action_type,a.created_at,
                              a.target_movie_id AS movie_id,m.title,r.rating,r.content
                       FROM follows f JOIN activities a ON a.user_id=f.followee_id
                       JOIN users u ON u.id=a.user_id
                       LEFT JOIN movies m ON m.id=a.target_movie_id
                       LEFT JOIN reviews r ON r.user_id=a.user_id AND r.movie_id=m.id
                         AND a.action_type IN ('发表了短评','修改了短评')
                         AND r.created_at<=a.created_at
                       WHERE f.follower_id=%s
                       ORDER BY a.created_at DESC,a.id DESC LIMIT 50""", (user_id,))
        return jsonify(activities=cur.fetchall())


@app.put("/api/movies/<int:movie_id>/status")
@token_required
def mark_status(user_id, movie_id):
    status = json_body().get("status")
    if status not in ("想看", "在看", "看过"):
        return jsonify(error="状态必须为想看、在看或看过"), 400
    with transaction() as cur:
        cur.execute("""INSERT INTO user_movie_status(user_id,movie_id,status)
                       VALUES(%s,%s,%s) ON CONFLICT(user_id,movie_id)
                       DO UPDATE SET status=excluded.status,updated_at=CURRENT_TIMESTAMP
                       WHERE user_movie_status.status IS DISTINCT FROM excluded.status""",
                    (user_id, movie_id, status))
        if cur.rowcount:
            log_activity(cur, user_id, "标记为" + status, movie_id)
    return jsonify(movie_id=movie_id, status=status)


@app.get("/api/me/records")
@token_required
def my_records(user_id):
    with transaction() as cur:
        cur.execute("""SELECT s.movie_id,m.title,s.status,s.updated_at FROM user_movie_status s
                       JOIN movies m ON m.id=s.movie_id WHERE s.user_id=%s
                       ORDER BY s.updated_at DESC""", (user_id,))
        statuses = cur.fetchall()
        cur.execute("""SELECT r.id,r.movie_id,m.title,r.rating,r.content,r.created_at
                       FROM reviews r LEFT JOIN movies m ON m.id=r.movie_id
                       WHERE r.user_id=%s ORDER BY r.created_at DESC""", (user_id,))
        reviews = cur.fetchall()
        cur.execute("SELECT id,name,description,created_at FROM lists WHERE user_id=%s ORDER BY id DESC",
                    (user_id,))
        return jsonify(user_id=user_id, statuses=statuses, reviews=reviews, lists=cur.fetchall())


@app.post("/api/logout")
@token_required
def logout(user_id):
    return jsonify(message="登出成功")


@app.post("/api/lists")
@token_required
def create_list(user_id):
    body = json_body()
    name, desc = body.get("name"), body.get("description", "")
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
            or not isinstance(desc, str) or "\x00" in name + desc):
        return jsonify(error="片单名称须为 1 至 100 个字符，简介须为文本"), 400
    with transaction() as cur:
        cur.execute("INSERT INTO lists(user_id,name,description) VALUES(%s,%s,%s) RETURNING id",
                    (user_id, name.strip(), desc.strip()))
        lid = cur.fetchone()["id"]
        log_activity(cur, user_id, "创建了片单")
    return jsonify(list_id=lid, message="片单创建成功"), 201


@app.get("/api/lists")
def all_lists():
    owner = request.args.get("user_id")
    if owner is not None:
        try:
            owner = int(owner)
        except ValueError:
            return jsonify(error="无效的用户 ID"), 400
        if not valid_id(owner):
            return jsonify(error="无效的用户 ID"), 400
    with transaction() as cur:
        cur.execute("""SELECT l.*,u.nickname FROM lists l LEFT JOIN users u ON u.id=l.user_id
                       WHERE %s IS NULL OR l.user_id=%s ORDER BY l.id DESC""", (owner, owner))
        return jsonify(lists=cur.fetchall())


@app.get("/api/lists/<int:list_id>")
def list_detail(list_id):
    with transaction() as cur:
        cur.execute("""SELECT l.*,u.nickname FROM lists l LEFT JOIN users u ON u.id=l.user_id
                       WHERE l.id=%s""", (list_id,))
        result = cur.fetchone()
        if not result:
            return jsonify(error="片单不存在"), 404
        cur.execute("""SELECT i.movie_id,m.title,m.release_year,i.note
                       FROM list_items i JOIN movies m ON m.id=i.movie_id
                       WHERE i.list_id=%s ORDER BY i.movie_id""", (list_id,))
        result["items"] = cur.fetchall()
        return jsonify(result)


@app.delete("/api/lists/<int:list_id>")
@app.post("/api/lists/<int:list_id>/items")
@app.delete("/api/lists/<int:list_id>/items/<int:movie_id>")
@token_required
def manage_list(user_id, list_id, movie_id=None):
    with transaction() as cur:
        cur.execute("SELECT user_id FROM lists WHERE id=%s FOR UPDATE", (list_id,))
        owner = cur.fetchone()
        if not owner:
            return jsonify(error="片单不存在"), 404
        if owner["user_id"] != user_id:
            return jsonify(error="只能操作自己的片单"), 403
        if request.method == "POST":
            body = json_body()
            mid, note = body.get("movie_id"), body.get("note", "")
            if not valid_id(mid) or not isinstance(note, str) or "\x00" in note:
                return jsonify(error="电影 ID 或推荐语无效"), 400
            cur.execute("INSERT INTO list_items(list_id,movie_id,note) VALUES(%s,%s,%s)",
                        (list_id, mid, note.strip()))
            return jsonify(message="已加入片单"), 201
        if movie_id is None:
            cur.execute("DELETE FROM lists WHERE id=%s", (list_id,))
            return jsonify(message="片单已删除")
        cur.execute("DELETE FROM list_items WHERE list_id=%s AND movie_id=%s", (list_id, movie_id))
        if not cur.rowcount:
            return jsonify(error="片单中没有该电影"), 404
        return jsonify(message="已移除电影")


@app.get("/api/movies/<int:movie_id>/rating_distribution")
def distribution(movie_id):
    with transaction() as cur:
        cur.execute("""SELECT id AS movie_id,avg_rating::float8 AS avg_rating,rating_count
                       FROM movies WHERE id=%s""", (movie_id,))
        movie = cur.fetchone()
        if not movie:
            return jsonify(error="电影不存在"), 404
        cur.execute("""SELECT s.star,count(r.id) AS total FROM generate_series(1,5) s(star)
                       LEFT JOIN reviews r ON r.rating=s.star AND r.movie_id=%s
                       GROUP BY s.star ORDER BY s.star""", (movie_id,))
        movie["distribution"] = {str(row["star"]): row["total"] for row in cur}
        return jsonify(movie)


if __name__ == "__main__":
    if not DB_CONFIG["password"] and os.isatty(0):
        from getpass import getpass
        DB_CONFIG["password"] = getpass("PostgreSQL 密码（使用本机认证时直接回车）：") or None
    app.run(host="127.0.0.1", port=5000)
