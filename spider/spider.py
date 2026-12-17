import os
import csv
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

TOP_URL = "https://movie.douban.com/top250"
OUTPUT = Path(__file__).with_name("movies_crawled.csv")
FIELDS = ["title", "release_year", "director", "summary", "tags"]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


COOKIE = os.getenv("DOUBAN_COOKIE", "").strip()


def clean(text):
    # 去掉排版空白，保留英文单词之间的空格。
    text = " ".join(text.split())
    return re.sub(r"(?<=[一-鿿。，！？]) (?=[一-鿿])", "", text)


def fetch(session, url):
    time.sleep(2)  # 休眠防止被封IP
    response = session.get(url, timeout=20)
    response.raise_for_status()
    return BeautifulSoup(response.content, "html.parser", from_encoding="utf-8")


def parse_movie(page, title):
    year = page.select_one("#content .year")
    match = re.search(r"\d{4}", year.get_text()) if year else None
    
    directors = page.select('#info a[rel="v:directedBy"]')
    summary = page.select_one(".all.hidden") or page.select_one('[property="v:summary"]')
    
    # 容错处理：如果抓不到，不直接报错退出，而是给默认值
    release_year = match.group() if match else "未知"
    director_name = "/".join(clean(a.get_text()) for a in directors) if directors else "未知"
    summary_text = clean(summary.get_text(" ", strip=True)) if summary else "暂无简介"

    # 优先使用豆瓣标签，页面没有标签区时取前 3 个电影类型。
    tags = page.select(".tags-body a") or page.select('#info [property="v:genre"]')
    tags_text = "|".join(clean(a.get_text()) for a in tags[:3]) if tags else "电影"

    return {
        "title": title,
        "release_year": release_year,
        "director": director_name,
        "summary": summary_text,
        "tags": tags_text,
    }


def main():
    movies = {}
    with requests.Session() as session:
        session.headers["User-Agent"] = USER_AGENT
        if COOKIE:
            session.headers["Cookie"] = COOKIE

        # 获取前两页的链接
        for start in (0, 25):
            print(f"正在获取列表页: {TOP_URL}?start={start}")
            page = fetch(session, f"{TOP_URL}?start={start}")
            for link in page.select("ol.grid_view .hd a[href]"):
                movies[link["href"]] = clean(link.select_one(".title").get_text())

        print(f"共找到 {len(movies)} 部电影链接，开始获取详情...")

        rows = []
        for index, (url, title) in enumerate(movies.items(), 1):
            print(f"[{index}/50] 正在抓取: {title}")
            rows.append(parse_movie(fetch(session, url), title))

    # 全部抓取成功后写入 CSV
    with OUTPUT.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n✅ 成功！已保存 {len(rows)} 部电影到 {OUTPUT}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"抓取停止：{error}")
