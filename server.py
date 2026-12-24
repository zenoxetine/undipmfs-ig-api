import json
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import requests

WIB = timezone(timedelta(hours=7))
saved = {}


def clean(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(text.split())[:220] or "Lihat media di Instagram."


def fetch(username):
    """Ambil 6 postingan terbaru dari Instagram."""
    page = requests.get(f"https://www.instagram.com/{username}/embed/", timeout=15)
    page.raise_for_status()
    raw = page.text.split('"contextJSON":', 1)[1].lstrip()
    profile = json.loads(json.JSONDecoder().raw_decode(raw)[0])["context"]
    posts = {}
    for item in profile["graphql_media"]:
        media = item["shortcode_media"]
        caption = media["edge_media_to_caption"]["edges"]
        posts[media["shortcode"]] = {
            "time": media["taken_at_timestamp"],
            "text": clean(caption[0]["node"]["text"] if caption else ""),
            "likes": media["edge_liked_by"]["count"],
            "comments": media["edge_media_to_comment"]["count"],
        }
    return posts


def get_today(username):
    now = datetime.now(WIB)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    last, posts = saved.get(username, (0, {}))
    # Request yang berdekatan memakai hasil yang sama selama satu menit.
    if time.time() - last >= 60:
        posts = {**posts, **fetch(username)}
        last = time.time()
    posts = {code: p for code, p in posts.items() if p["time"] >= midnight}
    saved[username] = (last, posts)
    return {
        "username": username,
        "date": now.date().isoformat(),
        "likes": sum(p["likes"] for p in posts.values()),
        "comments": sum(p["comments"] for p in posts.values()),
        "posts": sorted(posts.values(), key=lambda p: -p["time"]),
    }


class API(BaseHTTPRequestHandler):
    def do_GET(self):
        query = parse_qs(urlsplit(self.path).query)
        username = query.get("username", [""])[0]
        timeframe = query.get("timeframe", ["today"])[0]
        if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", username) or timeframe != "today":
            return self.reply(400, {"error": "Contoh: /?username=undipmfs&timeframe=today"})
        try:
            self.reply(200, get_today(username.lower()))
        except Exception as error:
            print("Gagal", username, type(error).__name__)
            self.reply(502, {"error": "Gagal mengambil data Instagram"})

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("", 8796), API).serve_forever()
