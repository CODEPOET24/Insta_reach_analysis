"""Free, no-auth playable audio & trending chart providers.

Aggregates live chart tracks and searchable playable audio previews from:
- Deezer Public API (chart + search + BPM lookup, 30s MP3 previews)
- Apple Marketing Tools RSS + iTunes Search/Lookup API (regional charts + search, 30s M4A previews)
- Audius Public API (trending + search, full streamable creator tracks with mood/genre tags)
- Internet Archive open-licensed audio (via audio_library.py)

None of these providers require Facebook Login or paid API keys.
"""
from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import quote

import requests
from django.core.cache import cache

from .audio_library import search_playable_tracks as search_archive_tracks

USER_AGENT = "InstagramReachAnalysis/1.0 (audio discovery; free public endpoints)"

SUPPORTED_REGIONS = {
    "in": "India",
    "us": "United States",
    "gb": "United Kingdom",
    "ca": "Canada",
    "au": "Australia",
    "global": "Global Blend",
}

TRENDING_CATEGORIES = {
    "all": "All Trending",
    "pop": "Pop & Viral",
    "hiphop": "Hip-Hop & Rap",
    "electronic": "Electronic & Dance",
    "chill": "Chill & Aesthetic",
    "workout": "Workout & Hype",
    "royalty_free": "Royalty-Free / Creator Safe",
}

# Deezer genre IDs: 0=All, 132=Pop, 116=Rap/Hip Hop, 106=Electro/Dance, 152=Rock, 85=Alternative
DEEZER_GENRE_IDS = {
    "all": 0,
    "pop": 132,
    "hiphop": 116,
    "electronic": 106,
    "chill": 85,
    "workout": 106,
}


def _clean_text(value, limit=180):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


NOISE_TITLE_PATTERNS = (
    "karaoke",
    "originally performed by",
    "tribute to",
    "ringtone",
    "8-bit",
    "white noise",
    "brown noise",
    "pink noise",
    "sleep sounds",
    "rain sound",
    "asmr",
    "432hz",
    "528hz",
    "audiobook",
    "podcast",
    "backing track",
    "sound effects",
    "sfx",
)


def _is_clean_music_track(title, artist="", genre="", duration_sec=None):
    text = f"{title} {artist}".lower()
    if any(pat in text for pat in NOISE_TITLE_PATTERNS):
        return False
    if "spoken word" in str(genre or "").lower() or "podcast" in str(genre or "").lower():
        return False
    if duration_sec is not None and (duration_sec < 12 or duration_sec > 600):
        return False
    return True


def _normalize_key(title, artist):
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", str(title or "").lower())
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    a = re.sub(r"[^a-z0-9]+", " ", str(artist or "").lower()).strip()
    return f"{t}::{a.split()[0] if a else ''}"


def _fetch_deezer_bpm(track_id):
    if not track_id:
        return None
    cache_key = f"dz_track_bpm_v1_{track_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None
    try:
        resp = requests.get(
            f"https://api.deezer.com/track/{quote(str(track_id), safe='')}",
            headers={"User-Agent": USER_AGENT},
            timeout=(3, 5),
        )
        resp.raise_for_status()
        bpm_val = resp.json().get("bpm")
        bpm = float(bpm_val) if bpm_val else None
        if bpm is not None and (bpm <= 0 or bpm > 250):
            bpm = None
    except (requests.RequestException, ValueError, TypeError):
        bpm = None
    cache.set(cache_key, bpm or 0, 60 * 60 * 6)
    return bpm


def _deezer_track_dict(item, *, source_name="Deezer", chart_rank=None, is_trending=False, bpm=None):
    preview = str(item.get("preview") or "").strip()
    if not preview:
        return None
    title = _clean_text(item.get("title") or item.get("title_short") or "Untitled", 160)
    artist_obj = item.get("artist") or {}
    artist = _clean_text(artist_obj.get("name") or "Unknown artist", 100)
    album_obj = item.get("album") or {}
    artwork = str(album_obj.get("cover_medium") or album_obj.get("cover") or "").strip()
    rank_val = float(item.get("rank") or 0)
    popularity = min(1.0, max(0.15, rank_val / 950000.0)) if rank_val > 0 else (0.85 if is_trending else 0.5)
    if chart_rank:
        popularity = max(popularity, max(0.35, 1.0 - (chart_rank - 1) * 0.025))
    raw_bpm = bpm if bpm is not None else item.get("bpm")
    try:
        bpm_num = float(raw_bpm) if raw_bpm and float(raw_bpm) > 0 else None
    except (TypeError, ValueError):
        bpm_num = None
    duration = item.get("duration")
    try:
        duration_sec = int(duration) if duration else None
    except (TypeError, ValueError):
        duration_sec = None
    if not _is_clean_music_track(title, artist, item.get("genre") or "", duration_sec):
        return None

    return {
        "id": f"dz_{item.get('id')}",
        "title": title,
        "artist": artist,
        "creator": artist,
        "audio_url": preview,
        "source_url": str(item.get("link") or f"https://www.deezer.com/track/{item.get('id')}").strip(),
        "artwork_url": artwork,
        "duration_seconds": duration_sec or 30,
        "bpm": round(bpm_num, 1) if bpm_num else None,
        "genre": _clean_text(item.get("genre") or "", 60),
        "mood_tags": [],
        "popularity_score": round(popularity, 3),
        "chart_rank": chart_rank,
        "is_trending": is_trending,
        "source_name": source_name,
        "preview_label": "30s MP3 preview",
        "license": "30s promotional preview (search title in Instagram Reels audio picker to publish)",
        "license_url": str(item.get("link") or "https://www.deezer.com").strip(),
        "attribution_required": False,
        "attribution": f"{title} — {artist}",
    }


def fetch_deezer_chart(category="all", limit=18, enrich_bpm=True):
    genre_id = DEEZER_GENRE_IDS.get(category, 0)
    cache_key = f"dz_chart_v1_{genre_id}_{limit}_{int(enrich_bpm)}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    url = f"https://api.deezer.com/chart/{genre_id}/tracks"
    try:
        resp = requests.get(
            url,
            params={"limit": min(limit, 40)},
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 8),
        )
        resp.raise_for_status()
        raw_items = resp.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    raw_items = [item for item in raw_items if item.get("preview")][:limit]
    bpm_map = {}
    if enrich_bpm and raw_items:
        ids = [item.get("id") for item in raw_items[:12] if item.get("id")]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for tid, bpm in zip(ids, pool.map(_fetch_deezer_bpm, ids)):
                bpm_map[tid] = bpm

    tracks = []
    for idx, item in enumerate(raw_items, start=1):
        track = _deezer_track_dict(
            item,
            source_name="Deezer Top Chart",
            chart_rank=idx,
            is_trending=True,
            bpm=bpm_map.get(item.get("id")),
        )
        if track:
            tracks.append(track)

    if tracks:
        cache.set(cache_key, tracks, 60 * 10)
    return tracks


def search_deezer_tracks(query, limit=10, enrich_bpm=True):
    q = _clean_text(query, 100)
    if not q:
        return []
    cache_key = "dz_search_v1_" + re.sub(r"[^a-z0-9]+", "_", q.lower())[:60] + f"_{limit}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        resp = requests.get(
            "https://api.deezer.com/search",
            params={"q": q, "order": "RANKING", "limit": min(limit * 2, 25)},
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 8),
        )
        resp.raise_for_status()
        raw_items = resp.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    raw_items = [item for item in raw_items if item.get("preview")][:limit]
    bpm_map = {}
    if enrich_bpm and raw_items:
        ids = [item.get("id") for item in raw_items[:8] if item.get("id")]
        with ThreadPoolExecutor(max_workers=5) as pool:
            for tid, bpm in zip(ids, pool.map(_fetch_deezer_bpm, ids)):
                bpm_map[tid] = bpm

    tracks = []
    for item in raw_items:
        track = _deezer_track_dict(
            item,
            source_name="Deezer",
            is_trending=False,
            bpm=bpm_map.get(item.get("id")),
        )
        if track:
            tracks.append(track)

    if tracks:
        cache.set(cache_key, tracks, 60 * 10)
    return tracks


def _itunes_track_dict(item, *, source_name="Apple Music", chart_rank=None, is_trending=False):
    preview = str(item.get("previewUrl") or "").strip()
    if not preview:
        return None
    title = _clean_text(item.get("trackName") or item.get("collectionName") or "Untitled", 160)
    artist = _clean_text(item.get("artistName") or "Unknown artist", 100)
    genre = _clean_text(item.get("primaryGenreName") or "", 60)
    artwork = str(item.get("artworkUrl100") or item.get("artworkUrl60") or "").strip()
    millis = item.get("trackTimeMillis")
    try:
        duration_sec = int(round(float(millis) / 1000.0)) if millis else 30
    except (TypeError, ValueError):
        duration_sec = 30
    if not _is_clean_music_track(title, artist, genre, duration_sec):
        return None
    popularity = max(0.35, 1.0 - (chart_rank - 1) * 0.025) if chart_rank else 0.6
    view_url = str(item.get("trackViewUrl") or item.get("collectionViewUrl") or "https://music.apple.com").strip()

    return {
        "id": f"it_{item.get('trackId') or abs(hash(preview))}",
        "title": title,
        "artist": artist,
        "creator": artist,
        "audio_url": preview,
        "source_url": view_url,
        "artwork_url": artwork,
        "duration_seconds": duration_sec,
        "bpm": None,
        "genre": genre,
        "mood_tags": [genre.lower()] if genre else [],
        "popularity_score": round(popularity, 3),
        "chart_rank": chart_rank,
        "is_trending": is_trending,
        "source_name": source_name,
        "preview_label": "30s AAC preview",
        "license": "30s promotional preview (search title in Instagram Reels audio picker to publish)",
        "license_url": view_url,
        "attribution_required": False,
        "attribution": f"{title} — {artist}",
    }


def _fetch_apple_chart_ids(country, limit):
    # Primary: Apple Marketing Tools v2 JSON feed
    v2_url = f"https://rss.applemarketingtools.com/api/v2/{country}/music/most-played/{limit}/songs.json"
    try:
        resp = requests.get(v2_url, headers={"User-Agent": USER_AGENT}, timeout=(4, 8))
        resp.raise_for_status()
        results = resp.json().get("feed", {}).get("results") or []
        ids = [str(row.get("id")) for row in results if row.get("id")]
        if ids:
            return ids
    except (requests.RequestException, ValueError, TypeError):
        pass

    # Fallback: classic iTunes RSS JSON feed
    rss_url = f"https://itunes.apple.com/{country}/rss/topsongs/limit={limit}/json"
    try:
        resp = requests.get(rss_url, headers={"User-Agent": USER_AGENT}, timeout=(4, 8))
        resp.raise_for_status()
        entries = resp.json().get("feed", {}).get("entry") or []
        ids = []
        for entry in entries:
            id_obj = (entry.get("id") or {}).get("attributes") or {}
            if id_obj.get("im:id"):
                ids.append(str(id_obj["im:id"]))
        return ids
    except (requests.RequestException, ValueError, TypeError):
        return []


def fetch_apple_chart(country="in", limit=20):
    country = country.lower() if country in SUPPORTED_REGIONS and country != "global" else "us"
    cache_key = f"apple_chart_v1_{country}_{limit}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    track_ids = _fetch_apple_chart_ids(country, min(limit, 30))
    if not track_ids:
        return []

    try:
        lookup_resp = requests.get(
            "https://itunes.apple.com/lookup",
            params={"id": ",".join(track_ids), "country": country},
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 9),
        )
        lookup_resp.raise_for_status()
        lookup_items = lookup_resp.json().get("results") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    by_id = {str(row.get("trackId")): row for row in lookup_items if row.get("trackId")}
    tracks = []
    region_label = SUPPORTED_REGIONS.get(country, country.upper())
    for rank_idx, tid in enumerate(track_ids, start=1):
        row = by_id.get(tid)
        if not row:
            continue
        track = _itunes_track_dict(
            row,
            source_name=f"Apple Top ({region_label})",
            chart_rank=rank_idx,
            is_trending=True,
        )
        if track:
            tracks.append(track)

    if tracks:
        cache.set(cache_key, tracks, 60 * 45)
    return tracks


def search_itunes_tracks(query, country="in", limit=10):
    q = _clean_text(query, 100)
    if not q:
        return []
    cc = country.lower() if country in SUPPORTED_REGIONS and country != "global" else "us"
    cache_key = "it_search_v1_" + cc + "_" + re.sub(r"[^a-z0-9]+", "_", q.lower())[:60] + f"_{limit}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        resp = requests.get(
            "https://itunes.apple.com/search",
            params={
                "term": q,
                "media": "music",
                "entity": "song",
                "limit": min(limit * 2, 25),
                "country": cc,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 8),
        )
        resp.raise_for_status()
        raw_items = resp.json().get("results") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    tracks = []
    for item in raw_items:
        track = _itunes_track_dict(item, source_name="Apple Music Search", is_trending=False)
        if track:
            tracks.append(track)
            if len(tracks) >= limit:
                break

    if tracks:
        cache.set(cache_key, tracks, 60 * 60)
    return tracks


def _audius_track_dict(item, *, source_name="Audius", chart_rank=None, is_trending=False):
    tid = str(item.get("id") or "").strip()
    if not tid or item.get("is_streamable") is False:
        return None
    title = _clean_text(item.get("title") or "Untitled", 160)
    user_obj = item.get("user") or {}
    artist = _clean_text(user_obj.get("name") or user_obj.get("handle") or "Audius Creator", 100)
    genre = _clean_text(item.get("genre") or "", 60)
    mood = _clean_text(item.get("mood") or "", 40)
    tags_raw = str(item.get("tags") or "")
    tags = [t.strip().lower() for t in tags_raw.split(",") if t.strip()][:6]
    if mood:
        tags.insert(0, mood.lower())
    if genre:
        tags.append(genre.lower())

    artwork_obj = item.get("artwork") or {}
    artwork = str(artwork_obj.get("150x150") or artwork_obj.get("480x480") or "").strip()
    play_count = float(item.get("play_count") or 0)
    popularity = min(1.0, max(0.2, play_count / 250000.0)) if play_count > 0 else 0.45
    if chart_rank:
        popularity = max(popularity, max(0.35, 1.0 - (chart_rank - 1) * 0.025))
    permalink = str(item.get("permalink") or "").strip()
    source_url = f"https://audius.co{permalink}" if permalink.startswith("/") else (permalink or "https://audius.co")

    try:
        duration_sec = int(item.get("duration")) if item.get("duration") else None
    except (TypeError, ValueError):
        duration_sec = None
    if not _is_clean_music_track(title, artist, genre, duration_sec):
        return None

    return {
        "id": f"au_{tid}",
        "title": title,
        "artist": artist,
        "creator": artist,
        "audio_url": f"https://api.audius.co/v1/tracks/{quote(tid, safe='')}/stream",
        "source_url": source_url,
        "artwork_url": artwork,
        "duration_seconds": duration_sec,
        "bpm": None,
        "genre": genre,
        "mood_tags": list(dict.fromkeys(tags)),
        "popularity_score": round(popularity, 3),
        "chart_rank": chart_rank,
        "is_trending": is_trending,
        "source_name": source_name,
        "preview_label": "Full track stream",
        "license": "Audius free creator stream (check track page / attribution before commercial reposting)",
        "license_url": source_url,
        "attribution_required": True,
        "attribution": f"{title} — {artist} (via Audius)",
    }


def fetch_audius_trending(category="all", limit=15):
    genre_map = {
        "electronic": "Electronic",
        "hiphop": "Hip-Hop/Rap",
        "pop": "Pop",
        "chill": "Ambient",
    }
    genre = genre_map.get(category, "")
    cache_key = f"audius_trending_v1_{genre or 'all'}_{limit}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    params = {"time": "week", "limit": min(limit, 30)}
    if genre:
        params["genre"] = genre
    try:
        resp = requests.get(
            "https://api.audius.co/v1/tracks/trending",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 9),
        )
        resp.raise_for_status()
        raw_items = resp.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    tracks = []
    for idx, item in enumerate(raw_items, start=1):
        track = _audius_track_dict(
            item,
            source_name="Audius Trending",
            chart_rank=idx,
            is_trending=True,
        )
        if track:
            tracks.append(track)
            if len(tracks) >= limit:
                break

    if tracks:
        cache.set(cache_key, tracks, 60 * 25)
    return tracks


def search_audius_tracks(query, limit=10):
    q = _clean_text(query, 100)
    if not q:
        return []
    cache_key = "au_search_v1_" + re.sub(r"[^a-z0-9]+", "_", q.lower())[:60] + f"_{limit}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        resp = requests.get(
            "https://api.audius.co/v1/tracks/search",
            params={"query": q, "limit": min(limit * 2, 20)},
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 8),
        )
        resp.raise_for_status()
        raw_items = resp.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return []

    tracks = []
    for item in raw_items:
        track = _audius_track_dict(item, source_name="Audius", is_trending=False)
        if track:
            tracks.append(track)
            if len(tracks) >= limit:
                break

    if tracks:
        cache.set(cache_key, tracks, 60 * 30)
    return tracks


def _category_filter_matches(track, category):
    if category in ("all", "royalty_free", ""):
        return True
    haystack = " ".join([
        str(track.get("genre") or ""),
        " ".join(track.get("mood_tags") or []),
        str(track.get("title") or ""),
    ]).lower()
    bpm = track.get("bpm") or 0
    if category == "pop":
        return any(k in haystack for k in ("pop", "dance", "indie", "bollywood", "desi", "singer")) or not track.get("genre")
    if category == "hiphop":
        return any(k in haystack for k in ("hip", "rap", "trap", "r&b", "drill", "urban"))
    if category == "electronic":
        return any(k in haystack for k in ("electro", "house", "techno", "edm", "phonk", "dance", "bass")) or bpm >= 122
    if category == "chill":
        return any(k in haystack for k in ("chill", "ambient", "lo-fi", "lofi", "acoustic", "indie", "folk", "r&b", "soul", "piano")) or (0 < bpm <= 105)
    if category == "workout":
        return any(k in haystack for k in ("hip", "rap", "electro", "dance", "rock", "fitness", "house", "phonk", "pop")) or bpm >= 118
    return True


def fetch_trending_audios(region="in", category="all", limit=12):
    """Fetch live trending playable audio tracks across free public chart sources."""
    region = str(region or "in").strip().lower()
    if region not in SUPPORTED_REGIONS:
        region = "in"
    category = str(category or "all").strip().lower()
    if category not in TRENDING_CATEGORIES:
        category = "all"

    if category == "royalty_free":
        with ThreadPoolExecutor(max_workers=2) as pool:
            audius_fut = pool.submit(fetch_audius_trending, "all", 10)
            archive_fut = pool.submit(search_archive_tracks, "upbeat aesthetic background music", "cinematic", 6)
            audius_tracks = audius_fut.result()
            archive_res = archive_fut.result()
        archive_tracks = []
        for idx, t in enumerate(archive_res.get("tracks") or [], start=1):
            archive_tracks.append({
                "id": f"ia_{t['id']}",
                "title": t["title"],
                "artist": t["creator"],
                "creator": t["creator"],
                "audio_url": t["audio_url"],
                "source_url": t["source_url"],
                "artwork_url": "",
                "duration_seconds": t.get("duration_seconds"),
                "bpm": None,
                "genre": "Open Licensed",
                "mood_tags": ["royalty-free", "cc"],
                "popularity_score": round(max(0.3, 0.7 - idx * 0.05), 3),
                "chart_rank": None,
                "is_trending": False,
                "source_name": "Internet Archive CC",
                "preview_label": "Full track (CC/PD)",
                "license": t["license"],
                "license_url": t["license_url"],
                "attribution_required": t["attribution_required"],
                "attribution": t["attribution"],
            })
        combined = []
        for a, b in zip(audius_tracks, archive_tracks):
            combined.extend([a, b])
        combined.extend(audius_tracks[len(archive_tracks):])
        combined.extend(archive_tracks[len(audius_tracks):])
        return {
            "region": region,
            "region_label": SUPPORTED_REGIONS[region],
            "category": category,
            "category_label": TRENDING_CATEGORIES[category],
            "tracks": combined[:limit],
            "sources_used": ["Audius Trending", "Internet Archive CC"],
            "message": "" if combined else "Could not reach free creator-safe audio sources right now.",
        }

    with ThreadPoolExecutor(max_workers=4) as pool:
        if region == "global":
            apple_in_fut = pool.submit(fetch_apple_chart, "us", 15)
            apple_extra_fut = pool.submit(fetch_apple_chart, "in", 10)
        else:
            apple_in_fut = pool.submit(fetch_apple_chart, region, 20)
            apple_extra_fut = None
        dz_fut = pool.submit(fetch_deezer_chart, category, 18, True)
        au_fut = pool.submit(fetch_audius_trending, category, 12)

        apple_tracks = apple_in_fut.result()
        if apple_extra_fut is not None:
            apple_tracks = apple_tracks + apple_extra_fut.result()
        dz_tracks = dz_fut.result()
        au_tracks = au_fut.result()

    # Cross-source chart boost: if a song appears in multiple independent charts, boost its score.
    counts = {}
    for t in apple_tracks + dz_tracks + au_tracks:
        key = _normalize_key(t["title"], t["artist"])
        counts[key] = counts.get(key, 0) + 1

    # Interleave sources so users get rich variety (Apple regional hits + Deezer BPM + Audius creator tracks)
    interleaved = []
    buckets = [apple_tracks, dz_tracks, au_tracks]
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for bucket in buckets:
            if i < len(bucket):
                interleaved.append(bucket[i])

    seen = set()
    final_tracks = []
    sources_used = []
    for t in interleaved:
        key = _normalize_key(t["title"], t["artist"])
        if key in seen:
            continue
        if category != "all" and not _category_filter_matches(t, category):
            continue
        seen.add(key)
        if counts.get(key, 1) > 1:
            t = dict(t)
            t["popularity_score"] = round(min(1.0, t["popularity_score"] + 0.12), 3)
            t["mood_tags"] = list(dict.fromkeys(list(t.get("mood_tags") or []) + ["cross-chart hit"]))
        final_tracks.append(t)
        if t["source_name"] not in sources_used:
            sources_used.append(t["source_name"])
        if len(final_tracks) >= limit:
            break

    # If a category filter was too strict on chart items, relax filter so user still gets playable chart tracks
    if not final_tracks and interleaved:
        for t in interleaved:
            key = _normalize_key(t["title"], t["artist"])
            if key in seen:
                continue
            seen.add(key)
            final_tracks.append(t)
            if t["source_name"] not in sources_used:
                sources_used.append(t["source_name"])
            if len(final_tracks) >= limit:
                break

    return {
        "region": region,
        "region_label": SUPPORTED_REGIONS[region],
        "category": category,
        "category_label": TRENDING_CATEGORIES[category],
        "tracks": final_tracks,
        "sources_used": sources_used,
        "message": "" if final_tracks else "Trending music charts are temporarily unreachable. Please try again shortly.",
    }
