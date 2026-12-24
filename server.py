import json
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import instaloader
import requests

WIB = timezone(timedelta(hours=7))
CACHE = Path("daily.json")


def now():
    return datetime.now(WIB)


def midnight_after(moment):
    tomorrow = moment.date() + timedelta(days=1)
    return datetime.combine(tomorrow, datetime.min.time(), WIB)


def caption(value):
    text = unicodedata.normalize("NFKD", value or "")
    ascii_text = text.encode("ascii", "ignore").decode()
    return " ".join(ascii_text.split())[:220] or "Lihat media di Instagram."


def collect(posts, day):
    today = {}
    for index, post in enumerate(posts):
        published = post.date_utc.replace(tzinfo=timezone.utc).astimezone(WIB)
        if published.date() < day:
            # Lewati postingan lama yang di-pin di bagian atas profil.
            if index < 3:
                continue
            break
        if published.date() != day:
            continue

        likes = post.likes
        comments = post.comments
        if likes is None or comments is None or min(likes, comments) < 0:
            raise ValueError("Metrik tidak lengkap")

        today[post.shortcode] = {
            "code": post.shortcode,
            "published": published.isoformat(),
            "text": caption(post.caption),
            "likes": likes,
            "comments": comments,
        }
    return sorted(today.values(), key=lambda p: p["published"], reverse=True)


def read_embed(html, day):
    raw = html.split('"contextJSON":', 1)[1]
    payload, _ = json.JSONDecoder().raw_decode(raw.lstrip())
    profile = json.loads(payload)["context"]
    if profile["username"] != "undipmfs" or not profile["graphql_media"]:
        raise ValueError("Profil tidak tersedia")

    posts = []
    for item in profile["graphql_media"]:
        media = item["shortcode_media"]
        published = datetime.fromtimestamp(media["taken_at_timestamp"], WIB)
        if published.date() != day:
            continue
        edges = media["edge_media_to_caption"]["edges"]
        text = edges[0]["node"]["text"] if edges else ""
        likes = media["edge_liked_by"]["count"]
        comments = media["edge_media_to_comment"]["count"]
        if min(likes, comments) < 0:
            raise ValueError("Metrik tidak tersedia")
        posts.append({
            "code": media["shortcode"],
            "published": published.isoformat(),
            "text": caption(text),
            "likes": likes,
            "comments": comments,
        })
    return posts


def merge(previous, recent, moment):
    today = {}
    for post in previous:
        if post["published"].startswith(moment.date().isoformat()):
            today[post["code"]] = post
    for post in recent:
        today[post["code"]] = dict(post, checked=int(moment.timestamp()))
    return sorted(today.values(), key=lambda p: p["published"], reverse=True)


def totals(posts):
    return {
        "likes": sum(post["likes"] for post in posts),
        "comments": sum(post["comments"] for post in posts),
        "count": len(posts),
    }


def save(moment, posts):
    data = {
        "date": moment.date().isoformat(),
        "at": int(moment.timestamp()),
        "posts": posts,
    }
    temp = CACHE.with_suffix(".tmp")
    temp.write_text(json.dumps(data))
    temp.replace(CACHE)


def refresh():
    loader = instaloader.Instaloader(max_connection_attempts=1, request_timeout=20)
    full_check = time.monotonic() + 300
    while True:
        start = now()
        previous = snapshot(start)["posts"]
        recent = None
        # Periksa semua postingan sesekali karena embed hanya berisi enam postingan.
        if time.monotonic() >= full_check:
            full_check = time.monotonic() + 3600
            try:
                profile = instaloader.Profile.from_username(loader.context, "undipmfs")
                recent = collect(profile.get_posts(), start.date())
            except Exception as error:
                print("Full check failed", type(error).__name__)

        try:
            if recent is None:
                response = requests.get("https://www.instagram.com/undipmfs/embed/", timeout=15)
                response.raise_for_status()
                recent = read_embed(response.text, start.date())
            else:
                previous = []
            finish = now()
            if finish.date() == start.date():
                posts = merge(previous, recent, finish)
                save(finish, posts)
        except Exception as error:
            print("Refresh failed", type(error).__name__)

        # Mulai siklus berikutnya setelah lima menit, atau saat hari berganti.
        target = min(start + timedelta(minutes=5), midnight_after(start))
        time.sleep(max(20, (target - now()).total_seconds()))


def snapshot(moment):
    day = moment.date().isoformat()
    if CACHE.exists():
        data = json.loads(CACHE.read_text())
        if data["date"] == day:
            return data
    return {"date": day, "at": 0, "posts": []}


class API(BaseHTTPRequestHandler):
    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        moment = now()
        data = snapshot(moment)
        posts = data["posts"]
        result = totals(posts)
        result["date"] = data["date"]
        result["at"] = data["at"]
        result["now"] = int(moment.timestamp())
        result["age"] = int(moment.timestamp()) - data["at"]
        result["secondsLeft"] = int((midnight_after(moment) - moment).total_seconds())

        if url.path in ("/", "/daily"):
            self.reply(200, {"date": data["date"], "likes": result["likes"], "comments": result["comments"]})
        elif url.path == "/feed":
            try:
                index = int(parse_qs(url.query).get("i", ["0"])[0])
            except ValueError:
                self.reply(400, {})
                return
            if posts:
                index %= len(posts)
                result["index"] = index
                post = posts[index]
                published = datetime.fromisoformat(post["published"])
                minutes = max(0, int((moment - published).total_seconds() // 60))
                age = f"{minutes}m" if minutes < 60 else f"{minutes // 60}h"
                result["post"] = dict(post, age=age)
            self.reply(200, result)
        else:
            self.reply(404, {})


if __name__ == "__main__":
    Thread(target=refresh, daemon=True).start()
    HTTPServer(("", 8796), API).serve_forever()
