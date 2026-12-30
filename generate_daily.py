#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日国语推荐 30 首生成器（网易云国语精选 -> Apple Music 国区校验）
仅使用 Python 标准库（兼容 Python 3.7+），零第三方依赖。
"""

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
OUTPUT_DIR = BASE_DIR / "output"
HISTORY_PATH = OUTPUT_DIR / "history.json"
TXT_PATH = OUTPUT_DIR / "daily_30.txt"
JSON_PATH = OUTPUT_DIR / "daily_30.json"
MD_PATH = OUTPUT_DIR / "daily_30.md"

HEADERS_NETEASE = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

HEADERS_ITUNES = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
    ),
    "Accept": "application/json",
}

RE_CJK = re.compile(r"[\u4e00-\u9fff]")
RE_JP_KR = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
RE_BRACKETS = re.compile(r"[\(\[（【《].*?[\)\]）】》]")
RE_NON_ALNUM = re.compile(r"[^\w\u4e00-\u9fff]+")


def beijing_today():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz)


def http_get(url, headers=None, timeout=15, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers or {})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (403, 429, 500, 502, 503):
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
    pruned = {k: v for k, v in data.items() if isinstance(v, str) and v >= cutoff}
    return pruned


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
        cleaned = clean_song_title(title)
        if not RE_CJK.search(cleaned):
            return False
    return True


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
            page = http_get(url, headers=HEADERS_NETEASE, timeout=15)
        except Exception as e:
            print("[warn] 发现华语歌单页失败 (offset={}): {}".format(offset, e))
            continue

        tags = re.findall(r'<a\b[^>]*href="/playlist\?id=(\d+)"[^>]*>', page)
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
        raw = http_get(url_v6, headers=HEADERS_NETEASE, timeout=15)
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

        # 如果公开接口只返回了部分 tracks，补充随机抽查 trackIds 里的歌曲详情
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
                d_raw = http_get(detail_url, headers=HEADERS_NETEASE, timeout=15)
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

    # Fallback: legacy endpoint
    url_legacy = "https://music.163.com/api/playlist/detail?id={}".format(playlist_id)
    try:
        raw = http_get(url_legacy, headers=HEADERS_NETEASE, timeout=15)
        data = json.loads(raw)
        res = data.get("result") or {}
        for t in res.get("tracks") or []:
            name = (t.get("name") or "").strip()
            artists = [a.get("name", "").strip() for a in (t.get("artists") or []) if a.get("name")]
            if name and artists:
                tracks.append({
                    "title": name,
                    "artist": " / ".join(artists[:2]),
                    "main_artist": artists[0],
                    "netease_id": t.get("id"),
                    "source_playlist": playlist_name or res.get("name") or str(playlist_id),
                })
    except Exception as e:
        print("[warn] legacy 歌单接口失败 (id={}): {}".format(playlist_id, e))

    return tracks


def search_apple_music(title, main_artist, country="cn"):
    """通过官方免费 iTunes Search API 校验曲目在 Apple Music 指定区域是否可播。"""
    cleaned_title = clean_song_title(title)
    query = "{} {}".format(cleaned_title, main_artist)
    params = urllib.parse.urlencode({
        "term": query,
        "country": country,
        "media": "music",
        "entity": "song",
        "limit": 5,
    })
    url = "https://itunes.apple.com/search?{}".format(params)
    try:
        raw = http_get(url, headers=HEADERS_ITUNES, timeout=8, retries=0)
        data = json.loads(raw)
    except Exception as e:
        err_msg = str(e)
        if "403" in err_msg or "429" in err_msg:
            return "RATE_LIMITED"
        print("[warn] iTunes 搜索失败 ({}): {}".format(query, e))
        return None

    results = data.get("results") or []
    if not results:
        return None

    norm_title = normalize_key(cleaned_title)
    norm_artist = normalize_key(main_artist)

    best = None
    best_score = -1

    for item in results:
        t_name = item.get("trackName") or ""
        a_name = item.get("artistName") or ""
        if not t_name or not item.get("trackId"):
            continue
        # 过滤掉伴奏/卡拉OK版本
        lower_t = t_name.lower()
        if any(bad in lower_t for bad in ("伴奏", "instrumental", "karaoke", "卡拉ok")):
            continue

        nt = normalize_key(clean_song_title(t_name))
        na = normalize_key(a_name)

        score = 0
        if nt == norm_title:
            score += 60
        elif norm_title and (norm_title in nt or nt in norm_title):
            score += 35

        if norm_artist and (norm_artist in na or na in norm_artist):
            score += 40

        # 避免匹配到完全无关的歌
        if score >= 35 and score > best_score:
            best_score = score
            best = item

    # 如果简繁体差异导致标题未直接相等，允许信任排名第一且歌手匹配的结果
    if best is None and results:
        top = results[0]
        top_t = (top.get("trackName") or "").lower()
        if top.get("trackId") and not any(bad in top_t for bad in ("伴奏", "instrumental", "karaoke")):
            na = normalize_key(top.get("artistName") or "")
            if norm_artist and (norm_artist in na or na in norm_artist):
                best = top

    if not best:
        return None

    return {
        "track_id": best.get("trackId"),
        "track_name": best.get("trackName"),
        "artist_name": best.get("artistName"),
        "album_name": best.get("collectionName") or "",
        "apple_music_url": best.get("trackViewUrl") or "",
        "search_query": "{} {}".format(best.get("trackName"), best.get("artistName")),
    }


def main():
    config = load_config()
    target_count = int(config.get("target_count", 30))
    country = config.get("apple_music_country", "cn")
    history_days = int(config.get("history_days", 14))
    max_per_artist = int(config.get("max_per_artist", 2))
    max_playlists = int(config.get("max_playlists_to_fetch", 8))

    today_dt = beijing_today()
    today_str = today_dt.strftime("%Y-%m-%d")
    print("=== 开始生成 {} 每日国语推荐 {} 首 (Apple Music {}) ===".format(
        today_str, target_count, country.upper()
    ))

    history = load_history(history_days)
    print("已加载近 {} 天历史记录: {} 首".format(history_days, len(history)))

    # 1. 收集网易云歌单列表（自定义优先 + 自动发现华语热门歌单 + 保底官方榜）
    playlists = []
    for p in config.get("custom_netease_playlists", []):
        if isinstance(p, dict) and p.get("id"):
            playlists.append({"id": str(p["id"]), "name": p.get("name", "自定义歌单")})
        elif isinstance(p, (str, int)):
            playlists.append({"id": str(p), "name": "自定义歌单"})

    discovered = discover_netease_mandarin_playlists(max_count=max_playlists)
    playlists.extend(discovered)
    playlists.extend(config.get("fallback_netease_playlists", []))

    # 去重歌单 ID
    unique_playlists = []
    seen_pids = set()
    for p in playlists:
        pid = str(p["id"])
        if pid not in seen_pids:
            seen_pids.add(pid)
            unique_playlists.append({"id": pid, "name": p.get("name", pid)})

    print("准备从 {} 个网易云歌单采集候选曲目...".format(len(unique_playlists)))

    # 2. 拉取候选歌曲并初步过滤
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
        time.sleep(0.25)
        if len(candidates) >= target_count * 5:
            break

    print("初步筛选出 {} 首未重复的国语候选曲目，开始校验 Apple Music {} 曲库...".format(
        len(candidates), country.upper()
    ))

    random.shuffle(candidates)

    # 3. 逐首校验 Apple Music 可播性并限制单一歌手数量
    # 如果当前网络出口被 iTunes Search API 限流 (403/429)，自动平滑降级为直出清洗后的「歌名 歌手」，
    # 由 iPhone 快捷指令内置的「搜索 iTunes Store」在手机端原生精准匹配。
    selected = []
    artist_counts = {}
    seen_apple_ids = set()
    itunes_available = True
    consecutive_403 = 0

    for cand in candidates:
        if len(selected) >= target_count:
            break
        artist_key = normalize_key(cand["main_artist"])
        if artist_counts.get(artist_key, 0) >= max_per_artist:
            continue

        am = None
        if itunes_available:
            am = search_apple_music(cand["title"], cand["main_artist"], country=country)
            if am == "RATE_LIMITED":
                consecutive_403 += 1
                am = None
                if consecutive_403 >= 2:
                    print("[info] iTunes Search API 当前出口受限(403/429)，自动切换为直出模式（iPhone 快捷指令端将原生匹配 Apple Music 曲库）")
                    itunes_available = False
            else:
                consecutive_403 = 0
                time.sleep(0.35)

        if itunes_available:
            if not am or am["track_id"] in seen_apple_ids:
                continue
            seen_apple_ids.add(am["track_id"])
            track_name = am["track_name"]
            artist_name = am["artist_name"]
            album_name = am["album_name"]
            apple_url = am["apple_music_url"]
            apple_id = am["track_id"]
            search_query = am["search_query"]
        else:
            track_name = clean_song_title(cand["title"])
            artist_name = cand["main_artist"]
            album_name = ""
            apple_url = "https://music.apple.com/{}/search?term={}".format(
                country, urllib.parse.quote("{} {}".format(track_name, artist_name))
            )
            apple_id = None
            search_query = "{} {}".format(track_name, artist_name)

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
            "search_query": search_query,
            "dedup_key": cand["dedup_key"],
        })
        print("  [{:02d}/{}] {} - {}  (来自: {})".format(
            len(selected), target_count, track_name, artist_name, cand["source_playlist"]
        ))

    if not selected:
        print("[error] 未能生成任何有效曲目，请检查网络连接或歌单配置。")
        sys.exit(1)

    # 4. 写入输出文件
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # (a) 纯文本文件：每行一首「歌名 歌手」，直接供 iPhone 快捷指令读取
    with open(TXT_PATH, "w", encoding="utf-8", newline="\n") as f:
        for item in selected:
            f.write(item["search_query"] + "\n")

    # (b) 结构化 JSON
    payload = {
        "date": today_str,
        "generated_at": today_dt.isoformat(),
        "country": country,
        "count": len(selected),
        "tracks": selected,
    }
    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    # (c) 可读 Markdown 清单（带 Apple Music 直达链接）
    md_lines = [
        "# 每日国语推荐 {} 首 ({})".format(len(selected), today_str),
        "",
        "来源：网易云音乐华语精选歌单（已校验 Apple Music {} 区曲库）".format(country.upper()),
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

    # (d) 更新历史记录（防 14 天内重复推荐）
    for item in selected:
        history[item["dedup_key"]] = today_str
    save_history(history)

    print("=== 生成完成！共 {} 首，已写入 {} ===".format(len(selected), OUTPUT_DIR))


if __name__ == "__main__":
    main()
