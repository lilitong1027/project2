import os
import csv
import psycopg2
from pathlib import Path

# 数据库连接配置
DB_CONFIG = {
    "host": os.getenv("PGHOST", "localhost"),
    "port": os.getenv("PGPORT", "5432"),
    "dbname": os.getenv("PGDATABASE", "new_douban"),
    "user": os.getenv("PGUSER", "postgres"),
    "password": os.getenv("PGPASSWORD"),
    "connect_timeout": 5,
}

CSV_FILE = Path(__file__).with_name("movies.csv")

# 演示短评为原创样例，不代表来源网站用户。
SAMPLES = [
    ("银幕笔记", "肖申克的救赎", 5, "图书馆和屋顶的两场戏最难忘。"),
    ("晚场观众", "肖申克的救赎", 4, "喜欢瑞德的旁白，像听老朋友讲故事。"),
    ("山间小屋", "霸王别姬", 5, "戏台与现实的切换很有力量。"),
    ("银幕笔记", "千与千寻", 4, "海上列车的安静让我印象很深。"),
    ("晚场观众", "龙猫", 5, "雨中等车那一段让人会心一笑。"),
    ("山间小屋", "十二怒汉", 4, "同一个房间也能拍出丰富的层次。"),
    ("晚场观众", "星际穿越", 3, "音乐很动人，部分解释稍显冗长。"),
    ("银幕笔记", "饮食男女", 5, "一桌饭菜串起了整个家庭的变化。"),
]


def import_data():
    from contextlib import closing
    from secrets import token_urlsafe
    from werkzeug.security import generate_password_hash

    with CSV_FILE.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    if len(rows) != 50 or len({r["title"] for r in rows}) != 50:
        raise ValueError("需要 50 部不同片名的完整样本")
    for row in rows:
        if (not all(row.get(k, "").strip() for k in
                    ("title", "director", "summary", "tags", "source_score", "release_year"))
                or row["title"].startswith("豆瓣高分电影_")
                or not 0 < float(row["source_score"]) < 10):
            raise ValueError("请检查电影字段和来源评分")

    with closing(psycopg2.connect(**DB_CONFIG)) as conn, conn, conn.cursor() as cur:
        cur.execute("LOCK TABLE movies IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("""SELECT 1 FROM pg_trigger WHERE tgrelid='reviews'::regclass
                       AND tgname='trg_refresh_movie_rating' AND tgenabled IN ('O','A')""")
        if not cur.fetchone():
            raise RuntimeError("请先执行 database/triggers.sql")
        # 只清理旧生成器的占位行。不得连带删除用户的评分、状态、片单或动态。
        cur.execute("""SELECT id FROM movies WHERE title ~ '^豆瓣高分电影_[0-9]+$'
                       FOR UPDATE""")
        obsolete = [x[0] for x in cur.fetchall()]
        if obsolete:
            cur.execute("""SELECT id FROM movies m WHERE id=ANY(%s) AND (
                EXISTS(SELECT FROM reviews WHERE movie_id=m.id) OR
                EXISTS(SELECT FROM list_items WHERE movie_id=m.id) OR
                EXISTS(SELECT FROM user_movie_status WHERE movie_id=m.id) OR
                EXISTS(SELECT FROM activities WHERE target_movie_id=m.id))""", (obsolete,))
            used = [x[0] for x in cur.fetchall()]
            if used:
                raise RuntimeError(f"占位电影 {used} 有用户记录，请先人工核对。未提交更改。")
            cur.execute("DELETE FROM movies WHERE id=ANY(%s)", (obsolete,))

        movies = {}
        for row in rows:
            title, year = row["title"], int(row["release_year"])
            cur.execute("SELECT id FROM movies WHERE title=%s AND release_year=%s ORDER BY id",
                        (title, year))
            found = cur.fetchall()
            values = (row["director"], row["summary"], row["source_score"])
            if found:
                mid = found[0][0]
                cur.execute("""UPDATE movies SET director=%s,summary=%s,source_score=%s
                               WHERE id=%s""", (*values, mid))
                if len(found) > 1:
                    print(f"{title} 已有同名同年记录，仅更新 ID {mid}，保留其他记录")
            else:
                cur.execute("""INSERT INTO movies(title,release_year,director,summary,source_score)
                               VALUES(%s,%s,%s,%s,%s) RETURNING id""", (title, year, *values))
                mid = cur.fetchone()[0]
            movies[title] = mid
            for tag in {s.strip() for s in row["tags"].split("|") if s.strip()}:
                cur.execute("INSERT INTO tags(name) VALUES(%s) ON CONFLICT DO NOTHING", (tag,))
                cur.execute("""INSERT INTO movie_tags(movie_id,tag_id)
                               SELECT %s,id FROM tags WHERE name=%s ON CONFLICT DO NOTHING""",
                            (mid, tag))

        people = {}
        for i, nick in enumerate(dict.fromkeys(s[0] for s in SAMPLES), 1):
            username = f"demo_cinema_{i}"
            cur.execute("""INSERT INTO users(username,nickname,password_hash) VALUES(%s,%s,%s)
                           ON CONFLICT (username) DO NOTHING""",
                        (username, nick, generate_password_hash(token_urlsafe(32))))
            cur.execute("SELECT id,nickname FROM users WHERE username=%s", (username,))
            uid, existing = cur.fetchone()
            if existing != nick:
                raise RuntimeError(f"示例用户名 {username} 已被其他账号使用，导入已回滚")
            people[nick] = uid

        for nick, title, rating, content in SAMPLES:
            uid, mid = people[nick], movies[title]
            cur.execute("""INSERT INTO reviews(user_id,movie_id,rating,content)
                           VALUES(%s,%s,%s,%s) ON CONFLICT(user_id,movie_id) DO NOTHING""",
                        (uid, mid, rating, content))
            if cur.rowcount:
                cur.execute("""INSERT INTO activities(user_id,action_type,target_movie_id)
                               VALUES(%s,'发表了短评',%s)""", (uid, mid))
        cur.execute("""UPDATE movies m SET (avg_rating,rating_count) =
                       (SELECT COALESCE(ROUND(AVG(rating),2),0),COUNT(rating)
                        FROM reviews WHERE movie_id=m.id)""")
        cur.execute("""SELECT (SELECT count(*) FROM movies),(SELECT count(*) FROM tags),
                       (SELECT count(*) FROM movie_tags),(SELECT count(*) FROM reviews)""")
        counts = cur.fetchone()
    print("导入完成，当前电影 %s，标签 %s，关联 %s，短评 %s" % counts)


if __name__ == "__main__":
    if not DB_CONFIG["password"] and os.isatty(0):
        from getpass import getpass
        DB_CONFIG["password"] = getpass("PostgreSQL 密码（使用本机认证时直接回车）：") or None
    import_data()
