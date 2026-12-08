"""Find freely reusable, playable music from the Internet Archive.

Only Public Domain/CC0 and Creative Commons Attribution / Attribution-ShareAlike
tracks are returned. Files with unclear or restrictive reuse terms are excluded.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests
from django.core.cache import cache

SEARCH_URL = "https://archive.org/advancedsearch.php"
METADATA_URL = "https://archive.org/metadata/{identifier}"
USER_AGENT = "InstagramReachAnalysis/1.0 (audio discovery; contact site administrator)"
ALLOWED_LICENSES = (
    "creativecommons.org/publicdomain/zero/1.0",
    "creativecommons.org/publicdomain/mark/1.0",
    "creativecommons.org/licenses/by/",
    "creativecommons.org/licenses/by-sa/",
)
MOOD_TERMS = {
    "motivational": ["uplifting", "inspiring", "energetic", "cinematic"],
    "cinematic": ["cinematic", "orchestral", "ambient", "dramatic"],
    "funny and playful": ["comedy", "quirky", "playful", "upbeat"],
    "emotional": ["emotional", "piano", "sentimental", "ambient"],
    "calm and aesthetic": ["ambient", "acoustic", "piano", "relaxing"],
    "educational and energetic": ["upbeat", "electronic", "corporate", "inspiring"],
}


def detect_mood(topic):
    text = str(topic or "").lower()
    rules = [
        ("funny and playful", ("funny", "comedy", "meme", "prank", "funny", "joke", "pet")),
        ("motivational", ("gym", "fitness", "workout", "success", "discipline", "transformation", "motivation")),
        ("cinematic", ("cinematic", "travel", "mountain", "drone", "adventure", "landscape", "movie")),
        ("emotional", ("emotional", "memory", "story", "tribute", "love", "family", "sad")),
        ("educational and energetic", ("tutorial", "tips", "education", "facts", "learn", "how to", "explainer")),
        ("calm and aesthetic", ("beach", "sunset", "aesthetic", "cafe", "morning", "nature", "calm", "skincare")),
    ]
    for mood, words in rules:
        if any(word in text for word in words):
            return mood
    return "cinematic"


def _license_details(metadata, search_doc):
    license_url = str(metadata.get("licenseurl") or search_doc.get("licenseurl") or "").strip()
    rights = str(metadata.get("rights") or "").strip()
    normalized = license_url.lower()
    if not any(token in normalized for token in ALLOWED_LICENSES):
        if "public domain" not in rights.lower() and "cc0" not in rights.lower():
            return None
        license_url = "https://creativecommons.org/publicdomain/mark/1.0/"
        normalized = license_url
    if "publicdomain/zero" in normalized:
        label = "CC0 1.0 — public domain dedication"
        attribution_required = False
    elif "publicdomain/mark" in normalized or "public domain" in rights.lower():
        label = "Public Domain Mark"
        attribution_required = False
    elif "licenses/by-sa/" in normalized:
        label = "Creative Commons Attribution-ShareAlike"
        attribution_required = True
    else:
        label = "Creative Commons Attribution"
        attribution_required = True
    return {"license": label, "license_url": license_url, "attribution_required": attribution_required}


def _duration_seconds(file_info):
    raw = file_info.get("length")
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        text = str(raw or "").strip()
        if ":" in text:
            try:
                parts = [float(part) for part in text.split(":")]
                seconds = 0.0
                for part in parts:
                    seconds = seconds * 60 + part
                return int(seconds)
            except (TypeError, ValueError):
                return None
        return None


def _find_audio_file(files):
    candidates = []
    for item in files or []:
        name = str(item.get("name") or "")
        lower = name.lower()
        if not lower.endswith((".mp3", ".ogg", ".oga", ".wav")):
            continue
        if item.get("source") == "derivative" and lower.endswith("_spectrogram.png"):
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size and size > 35 * 1024 * 1024:
            continue
        duration = _duration_seconds(item)
        if duration is not None and (duration < 8 or duration > 900):
            continue
        # Prefer MP3 and the original upload, but allow OGG/WAV when that is all there is.
        score = (3 if lower.endswith(".mp3") else 2 if lower.endswith((".ogg", ".oga")) else 1)
        if item.get("source") == "original":
            score += 2
        candidates.append((score, item, duration))
    if not candidates:
        return None
    candidates.sort(key=lambda row: row[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def _track_from_archive_doc(doc):
    identifier = str(doc.get("identifier") or "").strip()
    if not identifier:
        return None
    try:
        meta_response = requests.get(
            METADATA_URL.format(identifier=quote(identifier, safe="")),
            headers={"User-Agent": USER_AGENT},
            timeout=(4, 8),
        )
        meta_response.raise_for_status()
        item = meta_response.json()
    except (requests.RequestException, ValueError, TypeError):
        return None
    metadata = item.get("metadata") or {}
    license_info = _license_details(metadata, doc)
    if not license_info:
        return None
    selected = _find_audio_file(item.get("files"))
    if not selected:
        return None
    file_info, duration = selected
    filename = str(file_info.get("name") or "")
    if not filename:
        return None
    creator = metadata.get("creator") or doc.get("creator") or "Unknown creator"
    if isinstance(creator, list):
        creator = ", ".join(str(x) for x in creator[:3])
    title = metadata.get("title") or doc.get("title") or identifier
    if isinstance(title, list):
        title = title[0] if title else identifier
    creator_text = str(creator).strip()
    return {
        "id": identifier,
        "title": str(title).strip()[:180],
        "creator": creator_text[:120],
        "audio_url": f"https://archive.org/download/{quote(identifier, safe='')}/{quote(filename, safe='/')}",
        "source_url": f"https://archive.org/details/{quote(identifier, safe='')}",
        "duration_seconds": duration,
        "license": license_info["license"],
        "license_url": license_info["license_url"],
        "attribution_required": license_info["attribution_required"],
        "attribution": f'{str(title).strip()} — {creator_text}'[:260],
    }


def search_playable_tracks(topic, mood="auto", limit=6):
    topic = re.sub(r"[^\w\s-]", " ", str(topic or ""), flags=re.UNICODE).strip()[:120]
    if not topic:
        return {"mood": "", "tracks": [], "message": "Enter a Reel topic first."}
    mood = str(mood or "auto").strip().lower()
    if mood in ("", "auto", "choose the mood automatically"):
        mood = detect_mood(topic)
    if mood not in MOOD_TERMS:
        mood = detect_mood(topic)

    topic_terms = [word.lower() for word in re.findall(r"[a-zA-Z0-9]{3,}", topic)[:2]]
    terms = list(dict.fromkeys(topic_terms + MOOD_TERMS[mood]))[:5]
    query_terms = " OR ".join(f'title:"{term}" OR subject:"{term}"' for term in terms)
    cache_key = "free_audio_tracks_v1_" + re.sub(r"[^a-z0-9]+", "_", mood + "_" + "_".join(terms).lower())
    cached = cache.get(cache_key)
    if cached:
        return cached

    try:
        response = requests.get(
            SEARCH_URL,
            params={
                "q": f"mediatype:audio AND ({query_terms})",
                "fl[]": ["identifier", "title", "creator", "licenseurl"],
                "rows": 30,
                "page": 1,
                "output": "json",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(5, 12),
        )
        response.raise_for_status()
        docs = response.json().get("response", {}).get("docs", [])
    except (requests.RequestException, ValueError, TypeError):
        return {"mood": mood, "tracks": [], "message": "The free audio catalogue is temporarily unavailable. Please try again shortly."}

    unique_docs = []
    seen = set()
    for doc in docs[:18]:
        identifier = str(doc.get("identifier") or "").strip()
        if identifier and identifier not in seen:
            seen.add(identifier)
            unique_docs.append(doc)

    tracks = []
    # Metadata lookups are parallelized so a slow archive item does not hold up
    # every other candidate in the result list. Results retain search order.
    with ThreadPoolExecutor(max_workers=5) as executor:
        for track in executor.map(_track_from_archive_doc, unique_docs):
            if track:
                tracks.append(track)
                if len(tracks) >= limit:
                    break

    result = {
        "mood": mood,
        "tracks": tracks,
        "message": "" if tracks else "No suitable track with a clear reuse licence was found for this search. Try a broader topic or another mood.",
    }
    cache.set(cache_key, result, 60 * 60 * 4)
    return result
