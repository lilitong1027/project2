"""兼容旧入口。离线校验随附 CSV，不再生成或覆盖占位电影。"""
import csv
from pathlib import Path


def main():
    with Path(__file__).with_name("movies.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 50 or len({r["title"] for r in rows}) != 50:
        raise ValueError("样本应包含 50 个不同片名")
    tags = set()
    for r in rows:
        if (r["title"].startswith("豆瓣高分电影_") or not r["release_year"].isdigit()
                or not r["director"].strip() or not r["summary"].strip()
                or not 0 < float(r["source_score"]) < 10):
            raise ValueError(r["title"])
        for name in r["tags"].split("|"):
            if not name.strip():
                raise ValueError("空标签")
            tags.add(name.strip())
    print(f"已核对 {len(rows)} 部电影，{len(tags)} 个不同标签。请运行 import_to_db.py 导入。")


if __name__ == "__main__":
    main()
