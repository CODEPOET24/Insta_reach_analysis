"""ML-based Reel-to-Audio recommendation model.

Combines uploaded Reel visual/temporal signals (duration, motion energy,
scene cut rate, brightness, warmth, saturation) and/or Reel content
description with scikit-learn TF-IDF semantic similarity, multi-dimensional
[energy, valence, tempo] alignment, genre-vibe gating, and chart popularity.

Uses only free, unauthenticated playable audio sources (Apple/iTunes, Deezer,
Audius, and Internet Archive CC). No Facebook Login or paid API keys required.
"""
from concurrent.futures import ThreadPoolExecutor
import math
import re

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .audio_library import search_playable_tracks as search_archive_tracks
from .audio_sources import (
    SUPPORTED_REGIONS,
    _normalize_key,
    fetch_apple_chart,
    fetch_audius_trending,
    fetch_deezer_chart,
    search_audius_tracks,
    search_deezer_tracks,
    search_itunes_tracks,
)

# Mood prototypes in (energy [0..1], valence [0..1], target_bpm) + genre alignment gates
MOOD_PROFILES = {
    "motivational": {
        "energy": 0.86,
        "valence": 0.70,
        "bpm": 128.0,
        "deezer_category": "workout",
        "audius_category": "electronic",
        "preferred": ("hip-hop", "hip hop", "rap", "phonk", "electronic", "workout", "dance", "rock", "house", "trap", "motivation", "energetic", "anthem", "hype"),
        "clashing": ("ambient", "lullaby", "sleep", "classical", "sad", "ballad", "acoustic", "meditation"),
        "keywords": ["motivational", "uplifting", "energetic", "workout", "power", "anthem", "drive", "phonk", "hype"],
        "queries": ["workout motivation anthem", "phonk workout bass", "high energy hip hop"],
    },
    "cinematic": {
        "energy": 0.56,
        "valence": 0.46,
        "bpm": 102.0,
        "deezer_category": "chill",
        "audius_category": "electronic",
        "preferred": ("soundtrack", "cinematic", "ambient", "orchestral", "indie", "alternative", "electronic", "synthwave", "instrumental", "atmospheric", "epic"),
        "clashing": ("comedy", "novelty", "bubblegum", "kids", "nursery"),
        "keywords": ["cinematic", "epic", "dramatic", "orchestral", "travel", "adventure", "ambient", "atmospheric"],
        "queries": ["cinematic epic soundtrack", "atmospheric indie electronic", "dreamy travel indie"],
    },
    "funny and playful": {
        "energy": 0.74,
        "valence": 0.88,
        "bpm": 118.0,
        "deezer_category": "pop",
        "audius_category": "pop",
        "preferred": ("pop", "funk", "groove", "disco", "indie", "dance", "upbeat", "happy", "jazz", "playful", "feel good"),
        "clashing": ("metal", "hardcore", "sad", "funeral", "dark", "goth", "ambient", "sleep"),
        "keywords": ["funny", "playful", "quirky", "upbeat", "comedy", "groove", "happy", "funk", "cheerful"],
        "queries": ["upbeat funk groove pop", "feel good indie pop", "happy viral dance pop"],
    },
    "emotional": {
        "energy": 0.34,
        "valence": 0.28,
        "bpm": 82.0,
        "deezer_category": "chill",
        "audius_category": "chill",
        "preferred": ("acoustic", "piano", "ballad", "indie", "singer/songwriter", "r&b", "soul", "lofi", "lo-fi", "classical", "sad", "romantic", "soft"),
        "clashing": ("phonk", "party", "club", "edm", "techno", "metal", "drill", "hardstyle", "comedy"),
        "keywords": ["emotional", "heartfelt", "piano", "acoustic", "sad", "nostalgic", "ballad", "romantic"],
        "queries": ["emotional piano acoustic", "sad indie ballad", "soft romantic acoustic"],
    },
    "calm and aesthetic": {
        "energy": 0.28,
        "valence": 0.64,
        "bpm": 86.0,
        "deezer_category": "chill",
        "audius_category": "chill",
        "preferred": ("lofi", "lo-fi", "chill", "ambient", "acoustic", "indie", "r&b", "soul", "jazz", "aesthetic", "piano", "soft", "folk"),
        "clashing": ("metal", "hard rock", "phonk", "trap", "drill", "techno", "edm", "club", "party", "punk", "rap"),
        "keywords": ["calm", "aesthetic", "lofi", "chill", "acoustic", "sunset", "soft", "ambient", "cozy"],
        "queries": ["lofi chill beats", "aesthetic indie acoustic", "chill r&b sunset"],
    },
    "educational and energetic": {
        "energy": 0.66,
        "valence": 0.70,
        "bpm": 115.0,
        "deezer_category": "electronic",
        "audius_category": "electronic",
        "preferred": ("house", "electronic", "lofi", "indie", "pop", "groove", "funk", "instrumental", "chill", "modern"),
        "clashing": ("metal", "screamo", "sad", "funeral", "lullaby"),
        "keywords": ["educational", "tutorial", "clean", "upbeat", "electronic", "modern", "tech", "house", "groove"],
        "queries": ["chill house instrumental", "upbeat electronic groove", "modern indie pop beat"],
    },
    "party and dance": {
        "energy": 0.91,
        "valence": 0.84,
        "bpm": 126.0,
        "deezer_category": "pop",
        "audius_category": "pop",
        "preferred": ("dance", "pop", "house", "afrobeats", "electronic", "hip-hop", "hip hop", "bollywood", "punjabi", "club", "party", "disco"),
        "clashing": ("ambient", "sleep", "lullaby", "sad", "classical", "meditation"),
        "keywords": ["dance", "party", "club", "viral", "afrobeats", "house", "bass", "pop", "upbeat"],
        "queries": ["trending dance pop", "afrobeats dance hits", "upbeat house party"],
    },
}

TOPIC_EXPANSIONS = [
    (
        ("gym", "fitness", "workout", "lift", "pr", "training", "run", "running", "boxing", "crossfit", "sport", "athlete"),
        "motivational",
        ["phonk workout bass", "gym hip hop hype", "high energy electronic"],
        0.12,
        0.0,
        10.0,
    ),
    (
        ("travel", "mountain", "drone", "roadtrip", "adventure", "flight", "nature", "hiking", "explore", "vlog", "scenic"),
        "cinematic",
        ["indie travel anthem", "cinematic electronic chill", "dreamy indie pop"],
        0.04,
        0.08,
        4.0,
    ),
    (
        ("beach", "sunset", "coffee", "cafe", "morning", "skincare", "aesthetic", "minimal", "journaling", "cozy", "study", "rain"),
        "calm and aesthetic",
        ["lofi chill beats", "aesthetic indie acoustic", "soft r&b groove"],
        -0.06,
        0.04,
        -4.0,
    ),
    (
        ("fashion", "ootd", "grwm", "outfit", "style", "makeup", "transition", "luxury", "streetwear", "model"),
        "party and dance",
        ["stylish pop r&b", "deep house fashion", "afrobeats pop groove"],
        0.04,
        0.05,
        2.0,
    ),
    (
        ("food", "recipe", "cooking", "baking", "restaurant", "streetfood", "brunch", "kitchen"),
        "funny and playful",
        ["feel good acoustic pop", "upbeat jazz hop", "chill indie groove"],
        -0.04,
        0.10,
        -4.0,
    ),
    (
        ("tutorial", "tips", "howto", "how to", "coding", "tech", "ai", "productivity", "business", "marketing", "finance"),
        "educational and energetic",
        ["chill house instrumental", "lofi hip hop beats", "modern electronic groove"],
        0.0,
        0.02,
        0.0,
    ),
    (
        ("car", "bike", "supercar", "drift", "night", "edit", "gaming", "anime", "speed", "racing"),
        "motivational",
        ["drift phonk bass", "synthwave night drive", "dark trap bass"],
        0.14,
        -0.14,
        14.0,
    ),
    (
        ("wedding", "couple", "love", "memory", "family", "tribute", "anniversary", "emotional", "story", "miss", "heartbreak"),
        "emotional",
        ["romantic acoustic indie", "emotional piano ballad", "soft indie love song"],
        -0.06,
        -0.04,
        -6.0,
    ),
    (
        ("comedy", "funny", "meme", "prank", "pet", "dog", "cat", "relatable", "dance"),
        "funny and playful",
        ["upbeat funk pop", "cheerful indie pop", "viral dance pop"],
        0.04,
        0.12,
        4.0,
    ),
    (
        ("bollywood", "desi", "punjabi", "hindi", "india", "indian", "shaadi", "sangeet", "garba", "bhangra"),
        "party and dance",
        ["trending bollywood hits", "punjabi pop beat", "bollywood lofi chill"],
        0.05,
        0.08,
        2.0,
    ),
]

# Explicit musical words that indicate the user typed a song/genre/artist preference directly
MUSIC_INTENT_KEYWORDS = {
    "phonk", "lofi", "lo-fi", "bollywood", "punjabi", "hindi", "tamil", "telugu",
    "malayalam", "marathi", "kpop", "k-pop", "afrobeat", "afrobeats", "jazz",
    "piano", "guitar", "edm", "house", "techno", "rap", "hip", "hop", "r&b",
    "indie", "acoustic", "orchestral", "synthwave", "remix", "slowed", "reverb",
    "classical", "sufi", "ghazal", "rock", "metal", "trap", "drill", "pop",
    "instrumental", "ambient", "chill", "funk", "disco", "soul", "blues",
    "arijit", "diljit", "ap", "dhillon", "weeknd", "taylor", "swift", "drake",
    "rahman", "anirudh", "shreya", "pritam", "badshah", "shubh", "talwiinder",
}

GENRE_PRIORS = {
    "pop": (0.72, 0.76, 118.0),
    "dance": (0.86, 0.80, 126.0),
    "electronic": (0.82, 0.62, 126.0),
    "house": (0.84, 0.72, 124.0),
    "deep house": (0.76, 0.66, 122.0),
    "afrobeats": (0.80, 0.82, 112.0),
    "phonk": (0.90, 0.34, 134.0),
    "synthwave": (0.74, 0.50, 116.0),
    "trap": (0.80, 0.42, 132.0),
    "drill": (0.82, 0.35, 140.0),
    "hip-hop": (0.76, 0.52, 102.0),
    "hip hop": (0.76, 0.52, 102.0),
    "rap": (0.78, 0.48, 105.0),
    "r&b": (0.48, 0.56, 92.0),
    "soul": (0.46, 0.58, 90.0),
    "funk": (0.78, 0.86, 116.0),
    "disco": (0.82, 0.88, 120.0),
    "indie": (0.50, 0.60, 104.0),
    "alternative": (0.56, 0.52, 110.0),
    "rock": (0.82, 0.55, 128.0),
    "ambient": (0.22, 0.52, 78.0),
    "lo-fi": (0.26, 0.60, 84.0),
    "lofi": (0.26, 0.60, 84.0),
    "chill": (0.30, 0.62, 88.0),
    "acoustic": (0.34, 0.60, 90.0),
    "ballad": (0.32, 0.34, 78.0),
    "piano": (0.30, 0.46, 82.0),
    "soundtrack": (0.54, 0.44, 100.0),
    "bollywood": (0.74, 0.76, 116.0),
    "punjabi": (0.82, 0.78, 118.0),
    "indian": (0.68, 0.70, 110.0),
    "sufi": (0.42, 0.50, 88.0),
    "singer/songwriter": (0.36, 0.52, 88.0),
    "jazz": (0.40, 0.64, 96.0),
    "classical": (0.32, 0.46, 84.0),
}


def _clamp(val, lo=0.0, hi=1.0):
    return max(lo, min(hi, float(val)))


def _safe_float(val, default=None):
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return None if math.isnan(num) or math.isinf(num) else num
    except (TypeError, ValueError):
        return default


def _clean_filename_hint(filename):
    stem = re.sub(r"\.[a-zA-Z0-9]{2,5}$", "", str(filename or ""))
    stem = re.sub(r"[_\-.]+", " ", stem)
    tokens = [
        tok for tok in re.findall(r"[a-zA-Z]{3,}", stem)
        if tok.lower() not in {"vid", "img", "pxl", "mov", "mp4", "reel", "video", "clip", "export", "final", "copy", "trimmed"}
    ]
    return " ".join(tokens[:6])


def _extract_music_intent_query(text):
    tokens = re.findall(r"[a-zA-Z0-9&'-]{2,}", str(text or "").lower())
    matched = [tok for tok in tokens if tok in MUSIC_INTENT_KEYWORDS]
    if not matched:
        return ""
    # Preserve neighboring context words when user named a music style/artist
    clean_tokens = [
        w for w in tokens
        if w not in {"this", "reel", "about", "video", "with", "that", "from", "have", "just", "make", "making", "showing", "where", "vibe", "song", "audio", "music", "track"}
    ]
    return " ".join(clean_tokens[:4])


def build_reel_profile(description="", mood="auto", video_features=None, region="in"):
    """Fuse Reel description, mood selection, and uploaded video signals into a target profile."""
    raw_desc = re.sub(r"\s+", " ", str(description or "")).strip()[:240]
    vf = video_features if isinstance(video_features, dict) else {}

    filename_hint = _clean_filename_hint(vf.get("filename", ""))
    combined_text = f"{raw_desc} {filename_hint}".strip().lower()

    duration = _safe_float(vf.get("duration_seconds"))
    motion = _safe_float(vf.get("motion_energy"))
    cut_rate = _safe_float(vf.get("cut_rate"))
    brightness = _safe_float(vf.get("brightness"))
    warmth = _safe_float(vf.get("warmth"))
    saturation = _safe_float(vf.get("saturation"))
    has_video = any(v is not None for v in (duration, motion, cut_rate, brightness))

    requested_mood = str(mood or "auto").strip().lower()
    if requested_mood not in MOOD_PROFILES:
        requested_mood = ""

    matched_topic_queries = []
    energy_delta, valence_delta, bpm_delta = 0.0, 0.0, 0.0
    inferred_mood = ""

    for words, topic_mood, queries, e_d, v_d, b_d in TOPIC_EXPANSIONS:
        if any(re.search(rf"\b{re.escape(word)}\b", combined_text) for word in words):
            if not inferred_mood:
                inferred_mood = topic_mood
            matched_topic_queries.extend(queries)
            energy_delta += e_d
            valence_delta += v_d
            bpm_delta += b_d

    if not inferred_mood and has_video:
        m_val = motion if motion is not None else 0.35
        c_val = cut_rate if cut_rate is not None else 1.5
        b_val = brightness if brightness is not None else 0.5
        w_val = warmth if warmth is not None else 0.5
        if m_val >= 0.52 or c_val >= 3.2:
            inferred_mood = "party and dance" if b_val >= 0.52 else "motivational"
        elif b_val < 0.36:
            inferred_mood = "cinematic" if m_val >= 0.25 else "emotional"
        elif w_val >= 0.53 and m_val < 0.38:
            inferred_mood = "calm and aesthetic"
        elif b_val >= 0.58 and m_val >= 0.32:
            inferred_mood = "funny and playful"
        else:
            inferred_mood = "cinematic"

    final_mood = requested_mood or inferred_mood or "cinematic"
    base = MOOD_PROFILES[final_mood]

    # When user explicitly overrides the mood, keep the base mood energy dominant
    if requested_mood and inferred_mood and requested_mood != inferred_mood:
        energy_delta *= 0.3
        valence_delta *= 0.3
        bpm_delta *= 0.3

    target_energy = base["energy"] + energy_delta
    target_valence = base["valence"] + valence_delta
    target_bpm = base["bpm"] + bpm_delta
    visual_tags = []

    if has_video:
        if motion is not None:
            target_energy = 0.62 * target_energy + 0.38 * _clamp(motion)
            if motion >= 0.55:
                visual_tags.append("high motion")
                target_bpm += 7.0
            elif motion <= 0.22:
                visual_tags.append("calm pacing")
                target_bpm -= 7.0
        if cut_rate is not None:
            if cut_rate >= 3.5:
                visual_tags.append("fast cuts")
                target_bpm = max(target_bpm, 122.0)
                target_energy = max(target_energy, 0.74)
            elif cut_rate <= 1.2:
                visual_tags.append("slow aesthetic shots")
                target_bpm = min(target_bpm, 100.0)
        if brightness is not None:
            target_valence = 0.72 * target_valence + 0.28 * _clamp(brightness)
            if brightness < 0.34:
                visual_tags.append("dark / moody tone")
            elif brightness > 0.64:
                visual_tags.append("bright visuals")
        if warmth is not None:
            if warmth > 0.58:
                visual_tags.append("warm palette")
            elif warmth < 0.42:
                visual_tags.append("cool palette")
        if saturation is not None and saturation > 0.55:
            visual_tags.append("vibrant colors")
        if duration is not None:
            if duration <= 12:
                visual_tags.append("short punchy Reel")
            elif duration >= 35:
                visual_tags.append("storytelling Reel")

    target_energy = round(_clamp(target_energy, 0.15, 0.98), 3)
    target_valence = round(_clamp(target_valence, 0.15, 0.95), 3)
    target_bpm = round(_clamp(target_bpm, 72.0, 152.0), 1)

    # Build *musical* search queries (avoid sending non-musical nouns as literal song titles)
    queries = []
    music_intent_q = _extract_music_intent_query(raw_desc or filename_hint)
    if music_intent_q:
        queries.append(music_intent_q)
    for q in matched_topic_queries:
        if q not in queries:
            queries.append(q)
    for q in base["queries"]:
        if q not in queries:
            queries.append(q)

    if region == "in" and final_mood in {"party and dance", "emotional", "calm and aesthetic", "motivational"}:
        indian_q = {
            "party and dance": "trending bollywood punjabi dance",
            "emotional": "hindi romantic acoustic lofi",
            "calm and aesthetic": "indian indie chill lofi",
            "motivational": "punjabi hip hop workout",
        }[final_mood]
        if indian_q not in queries:
            queries.insert(1 if music_intent_q else 0, indian_q)

    semantic_terms = list(dict.fromkeys(
        re.findall(r"[a-zA-Z0-9]{2,}", combined_text)
        + base["keywords"]
        + list(base["preferred"][:6])
        + visual_tags
    ))

    return {
        "description": raw_desc,
        "filename_hint": filename_hint,
        "detected_mood": final_mood,
        "has_video_analysis": has_video,
        "has_video_file": bool(vf.get("filename") or vf.get("file_size_bytes")),
        "duration_seconds": round(duration, 1) if duration is not None else None,
        "aspect_ratio": str(vf.get("aspect_ratio") or "")[:20],
        "target_energy": target_energy,
        "target_valence": target_valence,
        "target_bpm": target_bpm,
        "pace_label": "Fast / high-energy" if target_bpm >= 120 else ("Medium groove" if target_bpm >= 100 else "Slow / chill"),
        "visual_tags": visual_tags,
        "search_queries": queries[:3],
        "semantic_document": " ".join(semantic_terms),
    }


def _estimate_track_vector(track):
    """Estimate (energy, valence, bpm) for a candidate track from genre, tags, title, and BPM."""
    own_text = f"{track.get('genre') or ''} {' '.join(track.get('mood_tags') or [])} {track.get('title') or ''}".lower()
    matched_priors = [vec for key, vec in GENRE_PRIORS.items() if key in own_text]

    # When a search result lacks explicit genre/tags (e.g. Deezer search items),
    # let the targeted musical query hint supply a soft prior so all tracks don't look identical.
    if not matched_priors and track.get("_from_targeted_query") and track.get("_query_hint"):
        q_text = str(track.get("_query_hint")).lower()
        matched_priors = [vec for key, vec in GENRE_PRIORS.items() if key in q_text]

    if matched_priors:
        energy = float(np.mean([p[0] for p in matched_priors]))
        valence = float(np.mean([p[1] for p in matched_priors]))
        bpm_prior = float(np.mean([p[2] for p in matched_priors]))
    else:
        energy, valence, bpm_prior = 0.60, 0.56, 112.0

    # Keyword refinements from track title & mood tags
    if any(w in own_text for w in ("chill", "lofi", "lo-fi", "slow", "slowed", "sleep", "acoustic", "piano", "soft", "ambient", "breeze")):
        energy = min(energy, 0.36)
        bpm_prior = min(bpm_prior, 90.0)
    if any(w in own_text for w in ("sad", "broken", "cry", "dark", "lonely", "pain", "tears", "hurt")):
        valence = min(valence, 0.30)
    if any(w in own_text for w in ("phonk", "gym", "workout", "remix", "club", "party", "hype", "bass", "trap", "drift", "anthem")):
        energy = max(energy, 0.82)
        bpm_prior = max(bpm_prior, 124.0)
    if any(w in own_text for w in ("happy", "sun", "summer", "smile", "fun", "good", "groove", "funk", "dance")):
        valence = max(valence, 0.76)

    actual_bpm = _safe_float(track.get("bpm"))
    bpm = actual_bpm if (actual_bpm and 50 <= actual_bpm <= 210) else bpm_prior
    if actual_bpm:
        energy = _clamp(0.65 * energy + 0.35 * _clamp((actual_bpm - 65.0) / 85.0))

    return np.array([energy, valence, _clamp((bpm - 60.0) / 100.0)], dtype=float), bpm, bool(actual_bpm)


def _genre_vibe_compatibility(track, mood_name, target_bpm):
    """Score how well a track's genre, tags, and BPM align with the target Reel mood."""
    profile_def = MOOD_PROFILES.get(mood_name, MOOD_PROFILES["cinematic"])
    own_text = " ".join([
        str(track.get("genre") or ""),
        " ".join(track.get("mood_tags") or []),
        str(track.get("title") or ""),
    ]).lower()
    hint_text = str(track.get("_query_hint") or "").lower()

    pref_hits = sum(1 for tok in profile_def["preferred"] if tok in own_text)
    if pref_hits == 0 and track.get("_from_targeted_query"):
        pref_hits = sum(0.6 for tok in profile_def["preferred"] if tok in hint_text)
    clash_hits = sum(1 for tok in profile_def["clashing"] if tok in own_text)

    score = 0.60 + min(0.36, pref_hits * 0.14) - min(0.45, clash_hits * 0.24)

    actual_bpm = _safe_float(track.get("bpm"))
    if actual_bpm and 50 <= actual_bpm <= 210:
        if target_bpm <= 96 and actual_bpm >= 122:
            score -= 0.28
        elif target_bpm >= 122 and actual_bpm <= 88:
            score -= 0.28

    return _clamp(score, 0.12, 0.98)


def _gather_candidates(profile, region="in", source_mode="all"):
    queries = profile["search_queries"]
    mood_def = MOOD_PROFILES.get(profile["detected_mood"], MOOD_PROFILES["cinematic"])
    candidates = []

    if source_mode == "royalty_free":
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(fetch_audius_trending, mood_def["audius_category"], 12)]
            for q in queries[:3]:
                futures.append(pool.submit(search_audius_tracks, q, 8))
                futures.append(pool.submit(search_archive_tracks, q, profile["detected_mood"], 4))
            for fut in futures:
                res = fut.result()
                if isinstance(res, dict):
                    for t in res.get("tracks") or []:
                        candidates.append({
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
                            "mood_tags": [profile["detected_mood"], "royalty-free"],
                            "popularity_score": 0.55,
                            "chart_rank": None,
                            "is_trending": False,
                            "source_name": "Internet Archive CC",
                            "preview_label": "Full track (CC/PD)",
                            "license": t["license"],
                            "license_url": t["license_url"],
                            "attribution_required": t["attribution_required"],
                            "attribution": t["attribution"],
                            "_query_hint": profile["detected_mood"],
                            "_from_targeted_query": True,
                        })
                elif isinstance(res, list):
                    for t in res:
                        t_copy = dict(t)
                        t_copy["_query_hint"] = " ".join(queries[:1])
                        t_copy["_from_targeted_query"] = True
                        candidates.append(t_copy)
        return candidates

    with ThreadPoolExecutor(max_workers=10) as pool:
        # Fetch mood-aligned genre charts first, plus regional Apple Top hits
        chart_futs = [
            pool.submit(fetch_apple_chart, "us" if region == "global" else region, 10),
            pool.submit(fetch_deezer_chart, mood_def["deezer_category"], 12, True),
            pool.submit(fetch_audius_trending, mood_def["audius_category"], 12),
        ]
        search_futs = []
        for q in queries[:3]:
            search_futs.append((q, pool.submit(search_itunes_tracks, q, "us" if region == "global" else region, 8)))
            search_futs.append((q, pool.submit(search_deezer_tracks, q, 8, True)))
            search_futs.append((q, pool.submit(search_audius_tracks, q, 6)))

        for fut in chart_futs:
            for t in fut.result() or []:
                t_copy = dict(t)
                t_copy["_query_hint"] = "trending chart"
                t_copy["_from_targeted_query"] = False
                candidates.append(t_copy)

        for q, fut in search_futs:
            for t in fut.result() or []:
                t_copy = dict(t)
                t_copy["_query_hint"] = q
                t_copy["_from_targeted_query"] = True
                candidates.append(t_copy)

    if not candidates:
        arch = search_archive_tracks(
            profile["description"] or profile["detected_mood"],
            profile["detected_mood"],
            6,
        )
        for t in arch.get("tracks") or []:
            candidates.append({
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
                "mood_tags": [profile["detected_mood"]],
                "popularity_score": 0.45,
                "chart_rank": None,
                "is_trending": False,
                "source_name": "Internet Archive CC",
                "preview_label": "Full track (CC/PD)",
                "license": t["license"],
                "license_url": t["license_url"],
                "attribution_required": t["attribution_required"],
                "attribution": t["attribution"],
                "_query_hint": profile["detected_mood"],
                "_from_targeted_query": True,
            })

    return candidates


def recommend_reel_audio(
    description="",
    mood="auto",
    video_features=None,
    region="in",
    source_mode="all",
    limit=4,
):
    """Score candidate playable tracks with TF-IDF + audio-visual ML model and return top 3-4."""
    region = str(region or "in").strip().lower()
    if region not in SUPPORTED_REGIONS:
        region = "in"
    limit = max(3, min(4, int(limit or 4)))

    profile = build_reel_profile(
        description=description,
        mood=mood,
        video_features=video_features,
        region=region,
    )

    if not profile["description"] and not profile["has_video_analysis"] and not profile["has_video_file"] and mood in ("", "auto", "choose the mood automatically"):
        return {
            "profile": profile,
            "tracks": [],
            "message": "Upload a Reel video or describe what your Reel is about to get 3–4 playable audio suggestions.",
        }

    raw_candidates = _gather_candidates(profile, region=region, source_mode=source_mode)
    # Deduplicate by normalized (title, artist), preferring entries with BPM or targeted match
    dedup = {}
    for t in raw_candidates:
        if not t.get("audio_url"):
            continue
        key = _normalize_key(t.get("title"), t.get("artist"))
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = t
        else:
            prev_richness = (2 if prev.get("bpm") else 0) + (1 if prev.get("_from_targeted_query") else 0) + (1 if prev.get("is_trending") else 0)
            new_richness = (2 if t.get("bpm") else 0) + (1 if t.get("_from_targeted_query") else 0) + (1 if t.get("is_trending") else 0)
            if new_richness > prev_richness:
                dedup[key] = t

    pool = list(dedup.values())
    if not pool:
        return {
            "profile": profile,
            "tracks": [],
            "message": "No playable tracks could be fetched right now. Please try again in a moment.",
        }

    track_docs = [
        " ".join([
            str(t.get("title") or ""),
            str(t.get("artist") or ""),
            str(t.get("genre") or ""),
            " ".join(t.get("mood_tags") or []),
            str(t.get("_query_hint") or ""),
        ])
        for t in pool
    ]
    corpus = [profile["semantic_document"]] + track_docs
    try:
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", min_df=1)
        tfidf_matrix = vectorizer.fit_transform(corpus)
        semantic_scores = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:])[0]
    except ValueError:
        semantic_scores = np.zeros(len(pool), dtype=float)

    target_e = profile["target_energy"]
    target_v = profile["target_valence"]
    target_b_norm = _clamp((profile["target_bpm"] - 60.0) / 100.0)

    scored = []
    for idx, track in enumerate(pool):
        track_vec, est_bpm, has_actual_bpm = _estimate_track_vector(track)
        de = target_e - float(track_vec[0])
        dv = target_v - float(track_vec[1])
        db = target_b_norm - float(track_vec[2])
        tempo_weight = 5.5 if has_actual_bpm else 2.8
        av_affinity = math.exp(-(5.0 * (de ** 2) + 3.5 * (dv ** 2) + tempo_weight * (db ** 2)))

        genre_fit = _genre_vibe_compatibility(track, profile["detected_mood"], profile["target_bpm"])
        sem_sim = float(semantic_scores[idx]) if idx < len(semantic_scores) else 0.0
        target_query_boost = 0.20 if track.get("_from_targeted_query") else 0.0
        sem_component = min(1.0, sem_sim * 2.0 + target_query_boost)

        # Gate popularity by vibe alignment so off-vibe chart hits cannot outrank true vibe matches
        vibe_gate = 0.55 * av_affinity + 0.45 * genre_fit
        pop_prior = float(track.get("popularity_score") or 0.5)
        gated_pop = pop_prior * _clamp((vibe_gate - 0.28) / 0.62)

        compat = (
            0.44 * av_affinity
            + 0.30 * genre_fit
            + 0.16 * sem_component
            + 0.10 * gated_pop
        )
        compat = _clamp(compat, 0.0, 0.99)

        reasons = []
        if av_affinity >= 0.72:
            if profile["has_video_analysis"]:
                reasons.append(f"Fits video pace ({profile['pace_label'].lower()})")
            else:
                reasons.append(f"Matches {profile['detected_mood']} vibe")
        elif genre_fit >= 0.75:
            reasons.append(f"Aligned with {profile['detected_mood']}")
        if track.get("bpm"):
            reasons.append(f"{int(round(track['bpm']))} BPM")
        elif est_bpm:
            reasons.append(f"~{int(round(est_bpm))} BPM vibe")
        if track.get("is_trending") and track.get("chart_rank"):
            reasons.append(f"Chart #{track['chart_rank']}")
        elif track.get("genre"):
            reasons.append(track["genre"])

        clean_track = {k: v for k, v in track.items() if not k.startswith("_")}
        clean_track["match_score"] = int(round(min(98, max(52, 38 + compat * 62))))
        clean_track["match_reasons"] = reasons[:3]
        clean_track["recommended_hook_seconds"] = int(min(15, profile["duration_seconds"] or 15))
        scored.append((compat, clean_track))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    # Apply a soft compatibility floor when enough strong matches exist
    strong_matches = [pair for pair in scored if pair[0] >= 0.48]
    ranked_pool = strong_matches if len(strong_matches) >= limit else scored

    selected = []
    used_artists = set()
    for _score, item in ranked_pool:
        artist_key = item["artist"].lower().strip()
        if artist_key in used_artists and len(ranked_pool) > limit + 2:
            continue
        used_artists.add(artist_key)
        selected.append(item)
        if len(selected) >= limit:
            break

    if len(selected) < limit:
        selected_ids = {t["id"] for t in selected}
        for _score, item in ranked_pool:
            if item["id"] not in selected_ids:
                selected.append(item)
                if len(selected) >= limit:
                    break

    return {
        "profile": {
            "detected_mood": profile["detected_mood"],
            "has_video_analysis": profile["has_video_analysis"],
            "duration_seconds": profile["duration_seconds"],
            "aspect_ratio": profile["aspect_ratio"],
            "target_bpm": profile["target_bpm"],
            "target_energy": profile["target_energy"],
            "pace_label": profile["pace_label"],
            "visual_tags": profile["visual_tags"],
        },
        "tracks": selected,
        "region": region,
        "region_label": SUPPORTED_REGIONS[region],
        "message": "",
    }
