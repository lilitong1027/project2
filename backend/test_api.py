"""在独立演示库运行。使用注册返回的 ID，保留测试账号供后续查看。"""
import os
from uuid import uuid4

import requests


BASE = os.getenv("API_BASE", "http://127.0.0.1:5000/api").rstrip("/")


def main():
    step = 0

    def call(method, path, expected=200, body=None, token=None):
        nonlocal step
        step += 1
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        r = requests.request(method, BASE + path, json=body, headers=headers, timeout=15)
        print(f"\n{step:02d} {method} {path} -> {r.status_code}")
        if not r.headers.get("Content-Type", "").startswith("application/json"):
            raise RuntimeError(r.text[:300])
        data = r.json()
        print({**data, "token": "<已隐藏>"} if "token" in data else data)
        if r.status_code != expected:
            raise AssertionError(f"期望 HTTP {expected}，实际 {r.status_code}")
        return data

    def get(path, token=None):
        return call("GET", path, token=token)

    def account(label):
        identity = {"username": f"check_{label}_{uuid4().hex[:10]}", "password": uuid4().hex}
        profile = dict(identity, nickname="测试用户" + label)
        uid = call("POST", "/register", 201, profile)["user_id"]
        call("POST", "/register", 409, profile)
        call("POST", "/login", 401, dict(identity, password="wrong"))
        return uid, call("POST", "/login", 200, identity)["token"]

    movies = []
    page = 1
    while True:
        data = get(f"/movies?page={page}&limit=20")
        movies.extend(data["movies"])
        if not data["has_more"]:
            break
        page += 1
    assert len({m["id"] for m in movies}) >= 50
    assert not any(m["title"].startswith("豆瓣高分电影_") for m in movies)
    mid = next(m["id"] for m in movies if m["title"] == "肖申克的救赎")
    second = next(m["id"] for m in movies if m["title"] == "霸王别姬")
    path = f"/movies/{mid}"
    assert mid in [m["id"] for m in get("/movies?keyword=肖申克")["movies"]]
    assert get("/movies?tag=犯罪")["movies"]
    assert mid in [m["id"] for m in get("/movies?tag=犯罪&keyword=肖申克")["movies"]]
    detail = get(path)
    assert "犯罪" in detail["tags"] and detail["source_score"] and detail["reviews"]
    a, ta = account("A")
    b, tb = account("B")
    call("GET", "/me/records", 401)
    call("POST", "/follows", 201, {"followee_id": a}, tb)
    call("POST", "/follows", 409, {"followee_id": a}, tb)
    call("POST", "/follows", 400, {"followee_id": b}, tb)
    assert get(f"/users/{b}/following")["following"][0]["id"] == a
    assert get(f"/users/{a}/followers")["followers"][0]["id"] == b

    dist = path + "/rating_distribution"
    before = get(dist)

    def stats(added):
        from decimal import Decimal, ROUND_HALF_UP
        current = get(dist)
        counts = before["distribution"].copy()
        if added:
            counts[str(added)] += 1
        assert current["distribution"] == counts
        count = sum(counts.values())
        total = sum(int(star) * value for star, value in counts.items())
        avg = (Decimal(total) / max(count, 1)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        assert current["rating_count"] == count and current["avg_rating"] == float(avg)

    body = dict(movie_id=mid, rating=5, content="多看一次又有新的感受")
    call("POST", "/reviews", 401, body)
    call("POST", "/reviews", 400, dict(body, rating=6), ta)
    rid = call("POST", "/reviews", 201, body, ta)["review_id"]
    review = f"/reviews/{rid}"
    call("POST", "/reviews", 409, body, ta)
    stats(5)
    edit = dict(rating=2, content="修改后的短评")
    call("PUT", review, 403, edit, tb)
    call("DELETE", review, 403, token=tb)
    call("PUT", review, 400, dict(edit, rating=6), ta)
    call("PUT", review, 200, edit, ta)
    stats(2)
    like = {"review_id": rid}
    call("POST", "/likes", 201, like, tb)
    call("POST", "/likes", 409, like, tb)

    def own_review():
        return next(r for r in get(path)["reviews"] if r["id"] == rid)

    assert own_review()["like_count"] == 1
    call("DELETE", f"/likes/{rid}", token=tb)
    assert own_review()["like_count"] == 0

    call("PUT", path + "/status", 400, {"status": "不合法"}, ta)
    for status in ("想看", "在看", "看过"):
        call("PUT", path + "/status", 200, {"status": status}, ta)
    lid = call("POST", "/lists", 201, {"name": "周末重看", "description": "经典电影"}, ta)["list_id"]
    listing = f"/lists/{lid}"
    items = listing + "/items"
    item = dict(movie_id=mid, note="推荐给朋友")
    call("POST", items, 403, item, tb)
    call("POST", items, 201, item, ta)
    call("POST", items, 409, item, ta)
    call("POST", items, 201, dict(item, movie_id=second), ta)
    assert get(f"/lists?user_id={a}")["lists"][0]["id"] == lid
    assert len(get(listing)["items"]) == 2
    call("DELETE", listing, 403, token=tb)
    call("DELETE", f"{items}/{mid}", 403, token=tb)
    mine = get("/me/records", ta)
    assert mine["statuses"][0]["status"] == "看过" and mine["lists"][0]["id"] == lid
    assert mine["reviews"][0]["content"] == edit["content"]
    ranking = get("/movies?sort=rating")["movies"]
    assert ranking and all(m["rating_count"] > 0 for m in ranking)
    assert ranking == sorted(ranking, key=lambda m: (-m["avg_rating"], -m["rating_count"], m["id"]))
    events = get("/feed/activities", tb)["activities"]
    assert {"发表了短评", "修改了短评", "标记为看过", "创建了片单"} <= {e["action_type"] for e in events}
    assert any(e["user_id"] == a and e["rating"] == 2 and e["title"] == detail["title"] for e in events)
    call("DELETE", f"{items}/{mid}", token=ta)
    assert len(get(listing)["items"]) == 1
    call("DELETE", listing, token=ta)
    call("GET", listing, 404)
    call("DELETE", review, token=ta)
    stats(None)
    assert get("/feed/activities", tb)["activities"][0]["action_type"] == "删除了短评"
    call("DELETE", f"/follows/{a}", token=tb)
    assert not get("/feed/activities", tb)["activities"]
    call("POST", "/logout", token=ta)
    call("POST", "/logout", token=tb)
    print(f"\n全部通过，共 {step} 次 HTTP 请求，电影 {len(movies)} 部。")


if __name__ == "__main__":
    main()
