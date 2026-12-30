#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日国语推荐 30 首生成器（网易云华语精选 -> 直写 Apple Music 资料库歌单）
- 仅使用 Python 标准库（兼容 Python 3.7+），零第三方依赖，Windows / Linux / GitHub Actions 通用。
- 参考 xtnntn/netease-apple-daily 的 Apple Music Web API 直写机制：
  自动抓取 music.apple.com 的公共 AMPWebPlay JWT，配合本机私有 media-user-token
  直接搜索 Apple Music 官方曲库并创建当日歌单，无需苹果开发者账号、无需 iPhone 快捷指令。
"""

import argparse
import base64
import datetime
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
SECRETS_TOKEN_PATH = BASE_DIR / "secrets" / "apple_token.txt"
OUTPUT_DIR = BASE_DIR / "output"
HISTORY_PATH = OUTPUT_DIR / "history.json"
TXT_PATH = OUTPUT_DIR / "daily_30.txt"
JSON_PATH = OUTPUT_DIR / "daily_30.json"
MD_PATH = OUTPUT_DIR / "daily_30.md"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

HEADERS_NETEASE = {
    "User-Agent": UA,
    "Referer": "https://music.163.com/",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

RE_CJK = re.compile(r"[\u4e00-\u9fff]")
RE_JP_KR = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
RE_BRACKETS = re.compile(r"[\(\[（【《].*?[\)\]）】》]")
RE_NON_ALNUM = re.compile(r"[^\w\u4e00-\u9fff]+")


def beijing_today():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_get_text(url, headers=None, timeout=15, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers or {"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        except Exception as e:
            last_err = e
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError("HTTP GET failed for {}: {}".format(url, last_err))


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_history(history_days):
    if not HISTORY_PATH.exists():
        return {}
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}

    cutoff = (beijing_today() - datetime.timedelta(days=history_days)).strftime("%Y-%m-%d")
    return {k: v for k, v in data.items() if isinstance(v, str) and v >= cutoff}


def save_history(history):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def clean_song_title(title):
    t = html.unescape(title or "").strip()
    t_no_brackets = RE_BRACKETS.sub("", t).strip()
    return t_no_brackets if t_no_brackets else t


def normalize_key(text):
    return RE_NON_ALNUM.sub("", (text or "").lower())


def is_valid_mandarin_song(title, artist, config):
    if not title or not artist:
        return False
    combined = "{} {}".format(title, artist)
    for kw in config.get("exclude_keywords", []):
        if kw and kw.lower() in combined.lower():
            return False
    if RE_JP_KR.search(title):
        return False
    if config.get("prefer_mandarin_only", True):
        if not RE_CJK.search(clean_song_title(title)):
            return False
    return True


# ---------------------------------------------------------------------------
# 1. 网易云华语精选歌单采集（免登录）
# ---------------------------------------------------------------------------

def discover_netease_mandarin_playlists(max_count=8):
    """抓取网易云音乐「华语」热门歌单列表（公开页面，无需登录）。"""
    discovered = []
    offsets = [0, 35, 70]
    random.shuffle(offsets)
    for offset in offsets[:2]:
        url = (
            "https://music.163.com/discover/playlist/"
            "?order=hot&cat=%E5%8D%8E%E8%AF%AD&limit=35&offset={}"
        ).format(offset)
        try:
            page = http_get_text(url, headers=HEADERS_NETEASE, timeout=15)
        except Exception as e:
            print("[warn] 发现华语歌单页失败 (offset={}): {}".format(offset, e))
            continue

        full_tags = re.findall(r'<a\b[^>]*href="/playlist\?id=\d+"[^>]*>', page)
        seen = {p["id"] for p in discovered}
        for tag in full_tags:
            m_id = re.search(r'href="/playlist\?id=(\d+)"', tag)
            m_title = re.search(r'title="([^"]+)"', tag)
            if not m_id:
                continue
            pid = m_id.group(1)
            pname = html.unescape(m_title.group(1)).strip() if m_title else "华语精选歌单 {}".format(pid)
            if pid not in seen:
                seen.add(pid)
                discovered.append({"id": pid, "name": pname})

    random.shuffle(discovered)
    return discovered[:max_count]


def fetch_netease_playlist_tracks(playlist_id, playlist_name=""):
    """读取单个网易云公开歌单的曲目列表。"""
    tracks = []
    url_v6 = "https://music.163.com/api/v6/playlist/detail?id={}".format(playlist_id)
    try:
        raw = http_get_text(url_v6, headers=HEADERS_NETEASE, timeout=15)
        data = json.loads(raw)
        pl = data.get("playlist") or {}
        raw_tracks = pl.get("tracks") or []
        track_ids = [t.get("id") for t in (pl.get("trackIds") or []) if t.get("id")]

        for t in raw_tracks:
            name = (t.get("name") or "").strip()
            artists = [a.get("name", "").strip() for a in (t.get("ar") or []) if a.get("name")]
            if name and artists:
                tracks.append({
                    "title": name,
                    "artist": " / ".join(artists[:2]),
                    "main_artist": artists[0],
                    "netease_id": t.get("id"),
                    "source_playlist": playlist_name or pl.get("name") or str(playlist_id),
                })

        existing_ids = {t["netease_id"] for t in tracks}
        extra_ids = [tid for tid in track_ids if tid not in existing_ids]
        if extra_ids:
            random.shuffle(extra_ids)
            sample_ids = extra_ids[:40]
            c_param = urllib.parse.quote(
                json.dumps([{"id": tid} for tid in sample_ids], separators=(",", ":"))
            )
            detail_url = "https://music.163.com/api/v3/song/detail?c={}".format(c_param)
            try:
                d_raw = http_get_text(detail_url, headers=HEADERS_NETEASE, timeout=15)
                d_data = json.loads(d_raw)
                for s in d_data.get("songs") or []:
                    name = (s.get("name") or "").strip()
                    artists = [a.get("name", "").strip() for a in (s.get("ar") or []) if a.get("name")]
                    if name and artists:
                        tracks.append({
                            "title": name,
                            "artist": " / ".join(artists[:2]),
                            "main_artist": artists[0],
                            "netease_id": s.get("id"),
                            "source_playlist": playlist_name or pl.get("name") or str(playlist_id),
                        })
            except Exception as e:
                print("[warn] 补充歌曲详情失败 (playlist={}): {}".format(playlist_id, e))

        if tracks:
            return tracks
    except Exception as e:
        print("[warn] v6 歌单接口失败 (id={}): {}".format(playlist_id, e))

    return tracks


# ---------------------------------------------------------------------------
# 2. Apple Music 官方 Web API 客户端（自动抓公共 JWT + media-user-token 直写）
# ---------------------------------------------------------------------------

def get_apple_user_token():
    env_tok = os.environ.get("APPLE_MUSIC_USER_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if SECRETS_TOKEN_PATH.is_file():
        tok = SECRETS_TOKEN_PATH.read_text(encoding="utf-8").strip()
        if tok and not tok.startswith("#") and not tok.startswith("请把"):
            return tok
    return ""


def _decode_jwt_payload(token):
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return {}
        p = parts[1] + "=" * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(p).decode("utf-8"))
    except Exception:
        return {}


def fetch_apple_web_developer_token(storefront="cn"):
    """从 music.apple.com 公开前端 JS 中提取有效的 AMPWebPlay JWT（无需苹果开发者账号）。"""
    page_url = "https://music.apple.com/{}".format(storefront)
    page_html = http_get_text(page_url, headers={"User-Agent": UA}, timeout=20)
    resources = re.findall(r"""(?:src|href)\s*=\s*["']([^"']+\.js(?:\?[^"']*)?)["']""", page_html, re.I)
    resources += re.findall(r"""["'](/assets/[^"']+\.js(?:\?[^"']*)?)["']""", page_html)

    urls = []
    for res in resources:
        full_url = urllib.parse.urljoin(page_url, res.replace("&amp;", "&"))
        if full_url.startswith("https://music.apple.com/") and full_url not in urls:
            urls.append(full_url)

    now = time.time()
    for js_url in urls[:12]:
        try:
            js_text = http_get_text(js_url, headers={"User-Agent": UA}, timeout=20, retries=1)
        except Exception:
            continue
        for tok in re.findall(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", js_text):
            payload = _decode_jwt_payload(tok)
            if payload.get("iss") == "AMPWebPlay" and payload.get("exp", 0) > now + 300:
                return tok

    raise RuntimeError("未能从 Apple Music 网页提取到有效的 AMPWebPlay 公共令牌。")


class AppleMusicClient:
    def __init__(self, developer_token, user_token, storefront="cn", min_interval=0.65):
        self.dev = developer_token
        self.user = user_token
        self.storefront = storefront
        self.base = "https://api.music.apple.com"
        self.min_interval = max(0.3, float(min_interval))
        self._last_req = 0.0
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _headers(self):
        return {
            "Authorization": "Bearer " + self.dev,
            "Music-User-Token": self.user,
            "Origin": "https://music.apple.com",
            "Referer": "https://music.apple.com/",
            "User-Agent": UA,
            "Accept": "application/json",
        }

    def request(self, path, method="GET", body=None, timeout=30, retries=3):
        if not path.startswith("/v1/"):
            raise ValueError("Invalid Apple Music API path: " + path)
        url = self.base + path
        data = None if body is None else json.dumps(body).encode("utf-8")

        for attempt in range(retries + 1):
            elapsed = time.time() - self._last_req
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)

            headers = self._headers()
            if data is not None:
                headers["Content-Type"] = "application/json"

            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self._opener.open(req, timeout=timeout) as resp:
                    self._last_req = time.time()
                    raw = resp.read().decode("utf-8", errors="replace").strip()
                    if not raw:
                        return resp.status, {}
                    try:
                        return resp.status, json.loads(raw)
                    except ValueError:
                        return resp.status, {}
            except urllib.error.HTTPError as e:
                self._last_req = time.time()
                code = e.code
                if code in (401, 403):
                    raise RuntimeError(
                        "Apple Music 认证失败 (HTTP {})：请检查 media-user-token 是否过期或复制不完整。".format(code)
                    )
                if code == 429 and attempt < retries:
                    wait = min(30.0, 2.5 * (2 ** attempt))
                    print("  [rate-limit] Apple API 429，等待 {:.1f}s 后重试...".format(wait))
                    time.sleep(wait)
                    self.min_interval = min(2.5, self.min_interval * 1.25)
                    continue
                if code in (500, 502, 503, 504) and method == "GET" and attempt < retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                try:
                    err_raw = e.read().decode("utf-8", errors="replace")
                    err_json = json.loads(err_raw) if err_raw else {}
                except Exception:
                    err_json = {}
                return code, err_json
            except Exception as e:
                self._last_req = time.time()
                if method == "GET" and attempt < retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise RuntimeError("Apple Music 网络请求失败: {}".format(e))

        return 429, {}

    def verify_account(self):
        code, data = self.request("/v1/me/storefront")
        if code != 200:
            raise RuntimeError("读取 Apple Music 账号区域失败 (HTTP {})".format(code))
        items = data.get("data") or []
        if items:
            sf_id = items[0].get("id")
            if sf_id:
                self.storefront = sf_id
        return self.storefront

    def search_song(self, title, main_artist):
        cleaned = clean_song_title(title)
        term = "{} {}".format(cleaned, main_artist)
        qs = urllib.parse.urlencode({"term": term, "types": "songs", "limit": "5"})
        code, data = self.request("/v1/catalog/{}/search?{}".format(self.storefront, qs))
        if code != 200:
            return None
        songs = (data.get("results") or {}).get("songs", {}).get("data") or []
        if not songs:
            return None

        norm_t = normalize_key(cleaned)
        norm_a = normalize_key(main_artist)
        best = None
        best_score = -1

        for item in songs:
            attrs = item.get("attributes") or {}
            t_name = attrs.get("name") or ""
            a_name = attrs.get("artistName") or ""
            if not t_name or not item.get("id"):
                continue
            lower_t = t_name.lower()
            if any(bad in lower_t for bad in ("伴奏", "instrumental", "karaoke", "卡拉ok")):
                continue

            nt = normalize_key(clean_song_title(t_name))
            na = normalize_key(a_name)
            score = 0
            if nt == norm_t:
                score += 60
            elif norm_t and (norm_t in nt or nt in norm_t):
                score += 35
            if norm_a and (norm_a in na or na in norm_a):
                score += 40

            if score >= 35 and score > best_score:
                best_score = score
                best = item

        if best is None:
            top = songs[0]
            attrs = top.get("attributes") or {}
            top_t = (attrs.get("name") or "").lower()
            if top.get("id") and not any(bad in top_t for bad in ("伴奏", "instrumental", "karaoke")):
                na = normalize_key(attrs.get("artistName") or "")
                if norm_a and (norm_a in na or na in norm_a):
                    best = top

        if not best:
            return None

        attrs = best.get("attributes") or {}
        return {
            "track_id": str(best["id"]),
            "track_name": attrs.get("name") or cleaned,
            "artist_name": attrs.get("artistName") or main_artist,
            "album_name": attrs.get("albumName") or "",
            "apple_music_url": attrs.get("url") or "",
        }

    def resolve_folder(self, folder_name):
        if not folder_name:
            return None
        code, data = self.request("/v1/me/library/playlist-folders?limit=100")
        if code == 200:
            for folder in data.get("data") or []:
                if (folder.get("attributes") or {}).get("name") == folder_name:
                    return str(folder["id"])
        print("正在 Apple Music 资料库创建文件夹「{}」...".format(folder_name))
        code, data = self.request(
            "/v1/me/library/playlist-folders",
            method="POST",
            body={"attributes": {"name": folder_name}},
        )
        if code in (200, 201) and (data.get("data") or []):
            return str(data["data"][0]["id"])
        print("[warn] 创建文件夹失败 (HTTP {})，将直接建在资料库根目录。".format(code))
        return None

    def find_existing_playlist(self, name, folder_id=None):
        if folder_id:
            code, data = self.request("/v1/me/library/playlist-folders/{}/children?limit=100".format(folder_id))
            if code == 200:
                for item in data.get("data") or []:
                    if item.get("type") == "library-playlists" and (item.get("attributes") or {}).get("name") == name:
                        return item
        code, data = self.request("/v1/me/library/playlists?limit=100")
        if code == 200:
            for item in data.get("data") or []:
                if (item.get("attributes") or {}).get("name") == name:
                    return item
        return None

    def add_tracks(self, playlist_id, track_ids):
        for i in range(0, len(track_ids), 25):
            batch = track_ids[i : i + 25]
            code, _ = self.request(
                "/v1/me/library/playlists/{}/tracks".format(playlist_id),
                method="POST",
                body={"data": [{"id": tid, "type": "songs"} for tid in batch]},
            )
            if code not in (200, 201, 204):
                raise RuntimeError("往歌单添加曲目失败 (HTTP {})".format(code))
            time.sleep(0.35)

    def create_playlist(self, name, description, track_ids, folder_id=None):
        body = {"attributes": {"name": name, "description": description}}
        rel = {}
        if folder_id:
            rel["parent"] = {"data": [{"id": folder_id, "type": "library-playlist-folders"}]}
        if track_ids:
            rel["tracks"] = {"data": [{"id": tid, "type": "songs"} for tid in track_ids]}
        if rel:
            body["relationships"] = rel

        code, data = self.request("/v1/me/library/playlists", method="POST", body=body)
        if code not in (200, 201):
            if code in (400, 422) and folder_id and track_ids:
                body2 = {
                    "attributes": {"name": name, "description": description},
                    "relationships": {"parent": {"data": [{"id": folder_id, "type": "library-playlist-folders"}]}},
                }
                code, data = self.request("/v1/me/library/playlists", method="POST", body=body2)
                if code not in (200, 201) or not (data.get("data") or []):
                    raise RuntimeError("创建 Apple Music 歌单失败 (HTTP {})".format(code))
                pl = data["data"][0]
                self.add_tracks(str(pl["id"]), track_ids)
                return pl
            raise RuntimeError("创建 Apple Music 歌单失败 (HTTP {})".format(code))

        items = data.get("data") or []
        if not items:
            time.sleep(1.0)
            existing = self.find_existing_playlist(name, folder_id=folder_id)
            if existing:
                return existing
            raise RuntimeError("创建歌单未返回 ID（HTTP {}）".format(code))
        pl = items[0]
        if track_ids and folder_id:
            time.sleep(0.6)
            pid = str(pl["id"])
            c2, d2 = self.request("/v1/me/library/playlists/{}/tracks?limit=5".format(pid))
            if c2 == 200 and len(d2.get("data") or []) == 0:
                self.add_tracks(pid, track_ids)
        return pl


# ---------------------------------------------------------------------------
# 3. 主流程
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="每日国语推荐30首（网易云 -> Apple Music 直写）")
    parser.add_argument("--force", action="store_true", help="即使今天已创建同名歌单也强制新建")
    parser.add_argument("--dry-run", action="store_true", help="仅生成本地清单，不写入 Apple Music 资料库")
    args = parser.parse_args()

    config = load_config()
    target_count = int(config.get("target_count", 30))
    country = config.get("apple_music_country", "cn")
    history_days = int(config.get("history_days", 14))
    max_per_artist = int(config.get("max_per_artist", 2))
    max_playlists = int(config.get("max_playlists_to_fetch", 8))
    am_cfg = config.get("apple_music_sync") or {}

    today_dt = beijing_today()
    today_str = today_dt.strftime("%Y-%m-%d")
    playlist_name = "{}-{}".format(am_cfg.get("playlist_prefix", "每日国语推荐"), today_str)

    print("=== 开始生成 {} 每日国语推荐 {} 首 ===".format(today_str, target_count))

    # 初始化 Apple Music 客户端（若配置了 media-user-token）
    am_client = None
    folder_id = None
    user_token = get_apple_user_token()
    if am_cfg.get("enabled", True) and not args.dry_run:
        if user_token:
            print("检测到 Apple Music 用户令牌，正在连接 Apple Music 官方 API...")
            dev_token = fetch_apple_web_developer_token(storefront=country)
            am_client = AppleMusicClient(
                dev_token,
                user_token,
                storefront=country,
                min_interval=am_cfg.get("min_interval_sec", 0.65),
            )
            country = am_client.verify_account()
            print("已连接 Apple Music 账号（区域: {}）".format(country.upper()))

            folder_name = (am_cfg.get("playlist_folder_name") or "").strip()
            if folder_name:
                folder_id = am_client.resolve_folder(folder_name)

            if am_cfg.get("skip_if_exists", True) and not args.force:
                existing = am_client.find_existing_playlist(playlist_name, folder_id=folder_id)
                if existing:
                    print("今日歌单「{}」已存在于你的 Apple Music 资料库，跳过重复创建（加 --force 可强制重建）。".format(playlist_name))
                    return
        else:
            print("[info] 未检测到 media-user-token（{} 或环境变量 APPLE_MUSIC_USER_TOKEN），仅生成本地清单文件。".format(SECRETS_TOKEN_PATH))

    history = load_history(history_days)
    print("已加载近 {} 天历史记录: {} 首".format(history_days, len(history)))

    # 1. 采集网易云华语歌单
    playlists = []
    for p in config.get("custom_netease_playlists", []):
        if isinstance(p, dict) and p.get("id"):
            playlists.append({"id": str(p["id"]), "name": p.get("name", "自定义歌单")})
        elif isinstance(p, (str, int)):
            playlists.append({"id": str(p), "name": "自定义歌单"})

    playlists.extend(discover_netease_mandarin_playlists(max_count=max_playlists))
    playlists.extend(config.get("fallback_netease_playlists", []))

    unique_playlists = []
    seen_pids = set()
    for p in playlists:
        pid = str(p["id"])
        if pid not in seen_pids:
            seen_pids.add(pid)
            unique_playlists.append({"id": pid, "name": p.get("name", pid)})

    print("准备从 {} 个网易云歌单采集候选曲目...".format(len(unique_playlists)))
    candidates = []
    seen_song_keys = set()
    for p in unique_playlists:
        tracks = fetch_netease_playlist_tracks(p["id"], p["name"])
        print("  - [{}] 获取 {} 首".format(p["name"], len(tracks)))
        for t in tracks:
            if not is_valid_mandarin_song(t["title"], t["main_artist"], config):
                continue
            key = "{}__{}".format(
                normalize_key(clean_song_title(t["title"])),
                normalize_key(t["main_artist"]),
            )
            if not key or key in seen_song_keys or key in history:
                continue
            seen_song_keys.add(key)
            t["dedup_key"] = key
            candidates.append(t)
        time.sleep(0.2)
        if len(candidates) >= target_count * 5:
            break

    print("筛选出 {} 首未重复的国语候选曲目，开始匹配 Apple Music 曲库...".format(len(candidates)))
    random.shuffle(candidates)

    selected = []
    artist_counts = {}
    seen_apple_ids = set()

    for cand in candidates:
        if len(selected) >= target_count:
            break
        artist_key = normalize_key(cand["main_artist"])
        if artist_counts.get(artist_key, 0) >= max_per_artist:
            continue

        if am_client is not None:
            match = am_client.search_song(cand["title"], cand["main_artist"])
            if not match or match["track_id"] in seen_apple_ids:
                continue
            seen_apple_ids.add(match["track_id"])
            track_name = match["track_name"]
            artist_name = match["artist_name"]
            album_name = match["album_name"]
            apple_url = match["apple_music_url"]
            apple_id = match["track_id"]
        else:
            track_name = clean_song_title(cand["title"])
            artist_name = cand["main_artist"]
            album_name = ""
            apple_url = "https://music.apple.com/{}/search?term={}".format(
                country, urllib.parse.quote("{} {}".format(track_name, artist_name))
            )
            apple_id = None

        artist_counts[artist_key] = artist_counts.get(artist_key, 0) + 1
        selected.append({
            "index": len(selected) + 1,
            "netease_title": cand["title"],
            "netease_artist": cand["artist"],
            "source_playlist": cand["source_playlist"],
            "apple_track_id": apple_id,
            "apple_track_name": track_name,
            "apple_artist_name": artist_name,
            "apple_album_name": album_name,
            "apple_music_url": apple_url,
            "search_query": "{} {}".format(track_name, artist_name),
            "dedup_key": cand["dedup_key"],
        })
        print("  [{:02d}/{}] {} - {}  (来自: {})".format(
            len(selected), target_count, track_name, artist_name, cand["source_playlist"]
        ))

    if not selected:
        print("[error] 未能匹配到任何有效曲目。")
        sys.exit(1)

    # 2. 直写 Apple Music 资料库歌单
    if am_client is not None:
        track_ids = [item["apple_track_id"] for item in selected if item.get("apple_track_id")]
        desc = am_cfg.get("playlist_description", "网易云华语精选自动同步（每日30首）")
        print("正在写入 Apple Music 资料库歌单「{}」（共 {} 首）...".format(playlist_name, len(track_ids)))
        pl = am_client.create_playlist(playlist_name, desc, track_ids, folder_id=folder_id)
        print("写入成功！Apple Music 歌单 ID: {}，打开手机 Apple Music 即可播放！".format(pl.get("id")))

    # 3. 写入本地输出与历史记录
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(TXT_PATH, "w", encoding="utf-8", newline="\n") as f:
        for item in selected:
            f.write(item["search_query"] + "\n")

    payload = {
        "date": today_str,
        "generated_at": today_dt.isoformat(),
        "country": country,
        "playlist_name": playlist_name,
        "count": len(selected),
        "tracks": selected,
    }
    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    md_lines = [
        "# {} ({} 首)".format(playlist_name, len(selected)),
        "",
        "来源：网易云音乐华语精选歌单（Apple Music {} 区）".format(country.upper()),
        "",
        "| # | 歌曲 | 歌手 | 专辑 | 来源歌单 | Apple Music |",
        "|---|------|------|------|----------|-------------|",
    ]
    for item in selected:
        link = "[打开]({})".format(item["apple_music_url"]) if item["apple_music_url"] else "-"
        md_lines.append("| {} | {} | {} | {} | {} | {} |".format(
            item["index"],
            item["apple_track_name"].replace("|", "/"),
            item["apple_artist_name"].replace("|", "/"),
            item["apple_album_name"].replace("|", "/"),
            item["source_playlist"].replace("|", "/"),
            link,
        ))
    with open(MD_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md_lines) + "\n")

    for item in selected:
        history[item["dedup_key"]] = today_str
    save_history(history)

    print("=== 全部完成！共 {} 首 ===".format(len(selected)))


if __name__ == "__main__":
    main()
