import re
import os
import sys
import json
import base64
import html
import uuid
import httpx
import random
import asyncio
from datetime import datetime
from urllib.parse import quote
from typing import Optional, List, Dict, Any
from Crypto.Cipher import DES
from ytmusicapi import YTMusic
from supabase import Client
import pytz

IST = pytz.timezone("Asia/Kolkata")

TEMPLATE_SONG_MAP = {
    "song-khalifa-1": "2c640528-2f91-4b5f-b826-e92d34c57de9",
    "song-jimikki-2": "b92b2453-8080-4a84-9c4a-9abc2a47108a",
    "song-hukum-3": "4b3a58a3-0e51-4818-b0e8-ac2410c0579e",
    "song-starboy-4": "3c328ac7-bb20-4a4e-9b60-dcb10d9628cc",
    "song-phonk-5": "ced1b2ca-a2ad-488c-9456-832ab1207c60",
    "song-mix-6": "7bbfac8e-a54a-4266-8015-ba306989274c",
    "song-malayalam-7": "0c7f3fcb-2baa-436d-9185-e5cc76b2fce9",
    "song-tamil-8": "151df8fa-ed23-4931-bebf-6e4abdec53e3",
}

def is_valid_uuid(val: Any) -> bool:
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, AttributeError, TypeError):
        return False

def decrypt_saavn_url(enc_url: str) -> str:
    cipher = DES.new(b"38346591", DES.MODE_ECB)
    raw = cipher.decrypt(base64.b64decode(enc_url.strip()))
    pad_len = raw[-1]
    if 0 < pad_len <= 8:
        raw = raw[:-pad_len]
    url = raw.decode("utf-8", errors="ignore")
    return url.replace("_96.mp4", "_320.mp4")

def get_canonical_title(title: str) -> str:
    """Extract canonical stripped title for deduplication (removes remixes, movies, brackets, suffixes)."""
    if not title:
        return ""
    t = html.unescape(title)
    # Strip brackets and parentheses content like (From "..."), [Tamil], (Lyric Video), etc.
    t = re.sub(r'\(.*?\)|\[.*?\]|\{.*?\}', '', t)
    # Strip common after-hyphen / after-pipe descriptors like " - Duet", " - Lyrical", " | Movie", etc.
    t = re.sub(r'[-|/]\s*(?:from\s+)?(?:video|audio|lyric|lyrical|song|remix|cover|recreated|theme|bgm|ost|duet|male|female|version|acoustic|live|slowed|reverb|karaoke).*$', '', t, flags=re.I)
    # Strip trailing noise words
    t = re.sub(r'\b(?:video\s+song|lyric\s+video|lyrical\s+video|official\s+video|full\s+song|audio\s+song|video|audio|karaoke)\b', '', t, flags=re.I)
    # Normalize whitespace and non-alphanumeric
    return re.sub(r'[^a-z0-9]', '', t.lower())

def get_primary_artist(song: dict) -> str:
    """Extract normalized primary artist name for diversity checks."""
    art = song.get("artist") or ""
    return re.split(r"[,&|]|\sfeat\.?|\sft\.?", art, flags=re.I)[0].strip().lower()

REGIONAL_LANGS = {"hindi", "tamil", "malayalam", "telugu", "kannada", "bengali", "punjabi", "english", "phonk"}

def normalize_language(val: Optional[str]) -> str:
    if not val:
        return ""
    v = str(val).strip().lower()
    mapping = {
        "malayalam": "malayalam",
        "tamil": "tamil",
        "hindi": "hindi",
        "telugu": "telugu",
        "kannada": "kannada",
        "punjabi": "punjabi",
        "bengali": "bengali",
        "english": "english",
        "phonk": "phonk",
    }
    return mapping.get(v, v)

def detect_song_language(song: dict) -> str:
    """
    Infers song language by analyzing explicit language, genre, artist, and title/album markers.
    """
    if not song:
        return "mix"
    raw_l = normalize_language(song.get("language"))
    if raw_l and raw_l not in ("mix", "unknown", "instrumental"):
        return raw_l
    raw_g = normalize_language(song.get("genre"))
    if raw_g and raw_g not in ("mix", "unknown", "instrumental"):
        return raw_g

    t = (song.get("title") or "").lower()
    f = (song.get("film") or "").lower()
    a = (song.get("artist") or "").lower()
    comb = f"{t} {f} {a}"

    malayalam_keywords = [
        "karmukilil", "kaarmukilil", "rahul raj", "gopi sundar", "gopi sunder", "vineeth sreenivasan",
        "sushin shyam", "shaan rahman", "jakes bejoy", "vishnu vijay", "hesham abdul wahab", "rex vijayan",
        "bijibal", "job kurian", "k.s. harisankar", "ks harisankar", "sujatha mohan", "m.g. sreekumar",
        "mg sreekumar", "k.j. yesudas", "kj yesudas", "vijay yesudas", "unni menon", "p. jayachandran",
        "p jayachandran", "sithara krishnakumar", "neha nair", "rafeeq ahamed", "rafeeq ahammed",
        "manu manjith", "vinayak sasikumar", "bachelor party", "premam", "aavesham", "hridhyam",
        "hridayam", "kumbalangi", "manjummel", "bheeshma parvam", "minnal murali", "lucifer",
        "charlie", "ezra", "thattathin marayathe", "btech", "anju sundarikal", "narivetta"
    ]
    for mk in malayalam_keywords:
        if mk in comb:
            return "malayalam"

    tamil_keywords = [
        "anirudh", "ar rahman", "a.r. rahman", "yuvan shankar", "yuvan", "harris jayaraj",
        "ilayaraja", "ilayaraaja", "d. imman", "d imman", "santhosh narayanan", "sid sriram",
        "dhibu ninan", "hiphop tamizha", "g.v. prakash", "gv prakash", "jailer", "leo", "vikram",
        "ghilli", "master", "kaithi", "rathinamo", "putaapu", "masstamilan"
    ]
    for tk in tamil_keywords:
        if tk in comb:
            return "tamil"

    hindi_keywords = [
        "arijit singh", "pritam", "badshah", "neha kakkar", "vishal-shekhar", "atif aslam",
        "amit trivedi", "jubin nautiyal", "sachet tandon", "darshan raval", "armaan malik"
    ]
    for hk in hindi_keywords:
        if hk in comb:
            return "hindi"

    telugu_keywords = [
        "thaman", "devi sri prasad", "dsp", "ram miriyala", "anurag kulkarni", "geetha govindam",
        "pushpa", "ala vaikunthapurramuloo"
    ]
    for telk in telugu_keywords:
        if telk in comb:
            return "telugu"

    return "mix"

# ─── SONG FEATURES INFERENCE ───

def infer_mood(title: str, artist: str = "", genre: str = "") -> str:
    """
    Infers mood string based on title keywords and musical context.
    Allowed values: 'cinematic' | 'romantic' | 'sad' | 'energetic' | 'dark' | 'chill' | 'neutral'
    """
    t = (title or "").lower()
    g = (genre or "").lower()
    a = (artist or "").lower()

    # 1. Dark / Gothic / Devil / Horror / Shadow
    if re.search(r'\b(dark|demon|devil|shadow|evil|doom|horror|blood|gothic|sinister|nightmare|assassin|psycho|ghost|curse|wrath|rage|death|underworld|monster|hell|wicked|venom|creepy)\b', t):
        return "dark"

    # 2. Sad / Heartbreak / Pain / Grief / Melancholy
    if re.search(r'\b(sad|cry|crying|tears|dard|judaai|broken|alone|lonely|heartache|pain|sorrow|breakup|goodbye|yaadein|dukh|viraham|kanneer|pirivu|miss you|void|hurt|lost|distance|alvida|dhoke|bewafa|tanhai|marham|gham|rona|judai|channa mereya|sunn raha hai|agar tum saath ho|kabira|tujhe bhula diya|adhuri kahani|bekhayali|pachtaoge|thodi jagah|humdard|khamoshiyan|let her go|someone like you|glimpse of us|drivers license|traitor|arcade|another love|all i want|when i was your man|say something|happier|fix you)\b', t):
        return "sad"

    # 3. Energetic / Party / Gym / High Tempo / Drill / Banger / Kuthu
    if re.search(r'\b(rowdy|party|dance|club|remix|workout|gym|beat|blast|drop|jump|edm|electro|hyper|dhol|kuthu|kuththu|dappan|dappankuthu|gaana|gana|soorathenga|appadipodu|villu|thara local|fire|boost|bass|drill|fast|rock|groove|energy|power|banger|macho|dhamaka|dj|anthem|carnival|bhangra|trap|hardstyle|aaluma|marana|pathala|sodakku|morattu|jalabulajangu|chammak|chull|saki|garmi|nachde|nachle|kala chashma|thumakda|badtameez|hookah|sooraj dooba|ghungroo|balam pichkari|swag|makhna|zingaat|coca cola|aankh marey|bom diggy|sheila|chikni|kamariya|cutiepie|buzz|thumka|shava)\b', t) or any(k in a for k in ["gana ", "gaana ", "badshah", "honey singh", "raftaar", "karan aujla", "sidhu moose", "divine", "emiway", "skrillex", "marshmello", "dj snake"]):
        return "energetic"

    # 4. Romantic / Love / Melody / Ballad
    if re.search(r'\b(adiye|adiyae|kadhal\w*|kaadhal\w*|anb\w*|azhag\w*|uyir\w*|kanman\w*|kannam\w*|nenj\w*|kangal\w*|vizhi\w*|kavidha\w*|kavitha\w*|thendral\w*|mazha\w*|poov\w*|malar\w*|unakkul\w*|ennodu\w*|thodu\w*|sidu\w*|thuli\w*|idhazh\w*|premam?\w*|aaradhik\w*|darshan\w*|sneham\w*|priya\w*|swapnam\w*|priyathama\w*|hrudayam\w*|oohalu\w*|inkem\w*|cheliya\w*|undipora\w*|kesariya\w*|tum\w*|ishq\w*|pyaar\w*|dil\w*|mohabbat\w*|humsafar\w*|deewana\w*|saathiya\w*|khairiyat\w*|sukoon\w*|love|romantic|romance|darling|sweetheart|jaan|sanam|baby|kiss|wedding|soulmate|heartbeat|shona|beloved|tera|meri|humdum|aashiqui|baahon|naina|tere|lover|valentine|melody|melliname|vaseegara|kurumugil|kadhalaada|innum|mayakkama|until i found you|wanna be yours|die with a smile|hold me|stay with me|perfect|all of me|falling in love|say you won\'t let go|golden hour|as it was|yellow|forever|with you|only you|rab dikhta|tujh mein|rabba|heer|ranjha|baarish|hawayein|subhanallah|samjhawan|mast magan|bol na halke|tere bina|kasoor|baarishein|choo lo|gehraiyaan)\b', t) or any(k in a for k in ["stephen sanchez", "lauv", "anuv jain", "prateek kuhad", "ali gatie", "james arthur"]):
        return "romantic"

    # 5. Chill / Lofi / Calm / Acoustic / Relaxation
    if re.search(r'\b(chill|lofi|slow|acoustic|unplugged|calm|relax|peace|sleep|breeze|rain|soft|ambient|coffee|meditation|sunset|midnight|night|easy|sweet|sukoon|quiet|cloud|lazy|hawa|raat|dream|chai|breathe|serene)\b', t):
        return "chill"

    # 6. Cinematic / Mass / Trailer / OST / Score
    if re.search(r'\b(theme|ost|score|trailer|intro|symphony|orchestra|epic|interstellar|dune|bgm|mass|interval|teaser|climax|title track|villain|entry|roar|legend|warrior|kingdom|rise|tribute|soundtrack)\b', t):
        return "cinematic"

    # 7. Contextual Fallbacks
    if g in ["phonk", "edm", "rock"]:
        return "energetic"
    if g in ["lofi", "acoustic", "ambient"]:
        return "chill"
    if "orchestra" in a:
        return "cinematic"

    return "neutral"



def infer_energy_level(title: str, artist: str = "", genre: str = "", mood: str = "") -> str:
    """
    Infers energy level: 'low' | 'medium' | 'high'
    """
    t = (title or "").lower()
    a = (artist or "").lower()
    g = (genre or "").lower()
    m = (mood or infer_mood(title, artist, genre)).lower()

    if m == "energetic" or g in ["phonk", "rock", "edm"] or any(k in t for k in ["rowdy", "remix", "bass", "party", "gym", "fast", "drill", "boost", "kuthu", "kuththu", "gaana", "gana", "blast", "dhol", "chull", "saki", "garmi"]) or any(k in a for k in ["gana ", "gaana ", "badshah", "honey singh", "raftaar"]):
        return "high"
    if m in ["sad", "chill"] or g in ["lofi", "acoustic", "ambient"] or any(k in t for k in ["adiye", "acoustic", "unplugged", "slow", "lofi", "piano", "calm", "melliname", "soft", "jazz", "soul"]):
        return "low"
    return "medium"

def infer_vocal_type(title: str, artist: str = "") -> str:
    """
    Infers vocal type: 'instrumental' | 'vocal'
    """
    t = (title or "").lower()
    a = (artist or "").lower()
    if any(k in t for k in [
        "instrumental", "theme", "bgm", "score", "ost", "karaoke", "flute",
        "violin", "guitar", "beats", "orchestra", "without lyrics", "piano version"
    ]) or any(k in a for k in ["instrumental", "soundtrack", "orchestra"]):
        return "instrumental"
    return "vocal"

def infer_song_features(title: str, artist: str = "", genre: str = "") -> dict:
    """Convenience helper to extract mood, energy_level, and vocal_type."""
    m = infer_mood(title, artist, genre)
    e = infer_energy_level(title, artist, genre, mood=m)
    v = infer_vocal_type(title, artist)
    return {
        "mood": m,
        "energy_level": e,
        "vocal_type": v,
    }

# ─── SIMILARITY SCORING & ENERGY ARC ───

def similarity_score(seed: dict, candidate: dict) -> float:
    """
    Score 0.0-1.0 based on:
    - mood match: +0.4
    - energy match: +0.3
    - vocal_type match: +0.2
    - same language: +0.1
    """
    seed_t = seed.get("title") or ""
    seed_a = seed.get("artist") or ""
    seed_g = seed.get("genre") or ""

    cand_t = candidate.get("title") or ""
    cand_a = candidate.get("artist") or ""
    cand_g = candidate.get("genre") or ""

    seed_m = (seed.get("mood") or "").strip().lower()
    if not seed_m or seed_m in ("neutral", "unknown"):
        seed_m = infer_mood(seed_t, seed_a, seed_g)

    cand_m = (candidate.get("mood") or "").strip().lower()
    if not cand_m or cand_m in ("neutral", "unknown"):
        cand_m = infer_mood(cand_t, cand_a, cand_g)

    seed_e = (seed.get("energy_level") or "").strip().lower()
    if not seed_e or seed_e == "medium":
        seed_e = infer_energy_level(seed_t, seed_a, seed_g, mood=seed_m)

    cand_e = (candidate.get("energy_level") or "").strip().lower()
    if not cand_e or cand_e == "medium":
        cand_e = infer_energy_level(cand_t, cand_a, cand_g, mood=cand_m)

    seed_v = (seed.get("vocal_type") or infer_vocal_type(seed_t, seed_a)).strip().lower()
    cand_v = (candidate.get("vocal_type") or infer_vocal_type(cand_t, cand_a)).strip().lower()

    seed_l = normalize_language(seed.get("language") or seed_g)
    cand_l = normalize_language(candidate.get("language") or cand_g)

    score = 0.0
    if seed_m and cand_m and seed_m == cand_m:
        score += 0.4
    if seed_e and cand_e and seed_e == cand_e:
        score += 0.3
    if seed_v and cand_v and seed_v == cand_v:
        score += 0.2
    if seed_l and cand_l and seed_l == cand_l:
        score += 0.1
    elif seed_l and cand_l and seed_l in REGIONAL_LANGS and cand_l in REGIONAL_LANGS and seed_l != cand_l:
        score -= 1.0

    # Architectural source tier bonus: YouTube Music Up Next (Tier 1) & Saavn Native (Tier 2)
    # strictly outrank generic static database catalog items
    tier = candidate.get("tier", 5)
    if tier == 1:
        score += 0.35
    elif tier == 2:
        score += 0.25
    elif tier == 4:
        score += 0.15
    elif tier == 3:
        score += 0.05

    # Attach features and score to candidate in-place
    candidate["mood"] = cand_m
    candidate["energy_level"] = cand_e
    candidate["vocal_type"] = cand_v
    final_score = max(0.0, round(score, 2))
    candidate["similarity_score"] = final_score

    return final_score

def apply_energy_arc(songs: list, limit: int = 15) -> list:
    """
    Authentic YouTube Music Up Next energy arc:
    - Split scored songs into thirds:
        high_sim (top third): very similar to seed
        medium_sim (middle third): related but different
        discovery (bottom third): new territory
    - Arrange:
        Positions 1-4:   high_sim songs
        Positions 5-9:   alternating high + medium
        Positions 10-15: discovery songs
    - Artist diversity:
        First 5 slots (positions 1-5): max 1 song per primary artist
        Slots 6-15: max 2 songs per primary artist
    - Return arranged list capped at limit
    """
    if not songs:
        return []
    if len(songs) <= 2:
        return songs[:limit]

    # Ensure songs are sorted by similarity_score desc
    sorted_songs = sorted(songs, key=lambda s: s.get("similarity_score", 0.0), reverse=True)
    n = len(sorted_songs)

    # Split into thirds
    t1 = max(1, n // 3)
    t2 = max(t1 + 1, 2 * (n // 3)) if n >= 3 else n

    high_sim = list(sorted_songs[:t1])
    medium_sim = list(sorted_songs[t1:t2]) if t2 > t1 else []
    discovery = list(sorted_songs[t2:]) if n > t2 else []

    # Balance pools if catalogue is compact
    if not medium_sim and len(high_sim) > 2:
        sp = len(high_sim) // 2
        medium_sim = high_sim[sp:]
        high_sim = high_sim[:sp]
    if not discovery and len(medium_sim) > 2:
        sp = len(medium_sim) // 2
        discovery = medium_sim[sp:]
        medium_sim = medium_sim[:sp]

    arranged: List[dict] = []
    artist_counts: Dict[str, int] = {}
    used_ids = set()

    def try_pick(pool: list, slot_idx: int) -> Optional[dict]:
        eligible_indices = []
        for i, s in enumerate(pool):
            sid = str(s.get("id") or s.get("source_url") or "")
            if sid and sid in used_ids:
                continue
            art = get_primary_artist(s)
            curr = artist_counts.get(art, 0) if art else 0
            if slot_idx < 5:
                # First 5 slots: max 1 song per artist
                if curr >= 1:
                    continue
            else:
                # Slots 6-15: max 2 songs per artist
                if curr >= 2:
                    continue
            eligible_indices.append(i)
            if len(eligible_indices) >= 3:
                break

        if not eligible_indices:
            return None

        # Choose randomly among top 3 eligible matches to ensure fresh, dynamic queue flow
        chosen_i = random.choice(eligible_indices)
        s = pool.pop(chosen_i)
        sid = str(s.get("id") or s.get("source_url") or "")
        art = get_primary_artist(s)
        if sid:
            used_ids.add(sid)
        if art:
            artist_counts[art] = artist_counts.get(art, 0) + 1
        return s

    def pick_fallback(pools: list, slot_idx: int) -> Optional[dict]:
        # 1. Try strict picking across available pools
        for p in pools:
            s = try_pick(p, slot_idx)
            if s:
                return s
        # 2. Relax slot < 5 constraint if pool is exhausted, but strictly maintain global cap of 2
        for p in pools:
            eligible_indices = []
            for i, s in enumerate(p):
                sid = str(s.get("id") or s.get("source_url") or "")
                if sid and sid in used_ids:
                    continue
                art = get_primary_artist(s)
                curr = artist_counts.get(art, 0) if art else 0
                if curr >= 2:
                    continue
                eligible_indices.append(i)
                if len(eligible_indices) >= 3:
                    break
            if eligible_indices:
                chosen_i = random.choice(eligible_indices)
                s = p.pop(chosen_i)
                sid = str(s.get("id") or s.get("source_url") or "")
                art = get_primary_artist(s)
                if sid:
                    used_ids.add(sid)
                if art:
                    artist_counts[art] = artist_counts.get(art, 0) + 1
                return s
        return None

    # Positions 1-4: high_sim songs
    for _ in range(4):
        if len(arranged) >= limit:
            break
        idx = len(arranged)
        s = try_pick(high_sim, idx) or pick_fallback([medium_sim, discovery], idx)
        if s:
            arranged.append(s)

    # Positions 5-9: alternating high + medium
    for i in range(5):
        if len(arranged) >= limit:
            break
        idx = len(arranged)
        primary_pool = high_sim if (i % 2 == 0) else medium_sim
        secondary_pool = medium_sim if (i % 2 == 0) else high_sim
        s = try_pick(primary_pool, idx) or try_pick(secondary_pool, idx) or pick_fallback([discovery, high_sim, medium_sim], idx)
        if s:
            arranged.append(s)

    # Positions 10-15: discovery & variety songs (prefer high and medium sim if quality is high)
    for _ in range(6):
        if len(arranged) >= limit:
            break
        idx = len(arranged)
        s = try_pick(high_sim, idx) or try_pick(medium_sim, idx) or try_pick(discovery, idx) or pick_fallback([high_sim, medium_sim, discovery], idx)
        if s:
            arranged.append(s)

    # Backfill remaining if limit not yet satisfied
    while len(arranged) < limit:
        idx = len(arranged)
        s = pick_fallback([high_sim, medium_sim, discovery], idx)
        if not s:
            break
        arranged.append(s)

    return arranged[:limit]

# ─── CATALOG FETCH WITH FEATURE INGESTION ───

async def fetch_saavn_song_on_the_fly(
    query: str,
    client: Client,
    preferred_genre: Optional[str] = None,
    hclient: Optional[httpx.AsyncClient] = None,
) -> Optional[dict]:
    """Dynamically search and persist original song from JioSaavn CDN if missing from catalog."""
    try:
        q_clean = query.strip()
        url = f"https://www.jiosaavn.com/api.php?__call=search.getResults&_format=json&_marker=0&n=5&p=1&q={quote(q_clean)}"
        if hclient is not None:
            r = await hclient.get(url)
        else:
            async with httpx.AsyncClient(headers={"User-Agent": "Mozilla/5.0"}, timeout=6.5) as tmp_client:
                r = await tmp_client.get(url)
        if r.status_code != 200:
            return None
        data = json.loads(r.text.strip())
        results = data.get("results", [])
        if not results:
            return None

        top = results[0]
        if preferred_genre and preferred_genre != "mix":
            target_g = normalize_language(preferred_genre)
            matched_item = None
            for item in results:
                item_lang = normalize_language(item.get("language"))
                if item_lang == target_g:
                    matched_item = item
                    break
            if matched_item:
                top = matched_item
            elif target_g in REGIONAL_LANGS:
                # Strict linguistic filter: reject cross-lingual mismatch
                return None

        enc = top.get("encrypted_media_url")
        if not enc:
            return None
        stream_url = decrypt_saavn_url(enc)
        raw_title = html.unescape(top.get("song") or top.get("title") or q_clean)
        title = raw_title.replace("&quot;", '"').replace("&#039;", "'").strip()
        raw_artist = html.unescape(top.get("singers") or top.get("primary_artists") or "Various")
        artist = raw_artist.replace("&quot;", '"').replace("&#039;", "'").strip()
        raw_film = html.unescape(top.get("album") or "")
        film = raw_film.replace("&quot;", '"').replace("&#039;", "'").strip()
        thumb = (top.get("image") or "").replace("150x150", "500x500")
        raw_lang = normalize_language(top.get("language"))
        lang = raw_lang.capitalize() if raw_lang else (preferred_genre.capitalize() if preferred_genre else "Malayalam")
        genre = raw_lang if raw_lang in ["tamil", "hindi", "english", "malayalam", "phonk", "telugu"] else (normalize_language(preferred_genre) if preferred_genre else "mix")
        
        feats = infer_song_features(title, artist, genre)
        record = {
            "title": title,
            "artist": artist,
            "film": film,
            "genre": genre,
            "language": lang,
            "duration": int(top.get("duration") or 180),
            "thumbnail_url": thumb,
            "source_url": stream_url,
            "source_site": "jiosaavn_cdn",
            "play_count": 5000,
            "status": "available",
            "mood": feats["mood"],
            "energy_level": feats["energy_level"],
            "vocal_type": feats["vocal_type"],
        }
        try:
            res = client.table("songs").insert(record).execute()
            if res.data:
                saved = res.data[0]
                saved.setdefault("mood", feats["mood"])
                saved.setdefault("energy_level", feats["energy_level"])
                saved.setdefault("vocal_type", feats["vocal_type"])
                return saved
        except Exception as ins_err:
            err_str = str(ins_err)
            if "column" in err_str.lower() or "schema cache" in err_str.lower() or "42703" in err_str or "PGRST204" in err_str:
                fallback_record = {k: v for k, v in record.items() if k not in ("mood", "energy_level", "vocal_type")}
                try:
                    res = client.table("songs").insert(fallback_record).execute()
                    if res.data:
                        saved = res.data[0]
                        saved["mood"] = feats["mood"]
                        saved["energy_level"] = feats["energy_level"]
                        saved["vocal_type"] = feats["vocal_type"]
                        return saved
                except Exception as fb_err:
                    ins_err = fb_err
            if "idx_songs_source_url" in str(ins_err) or "23505" in str(ins_err):
                existing = client.table("songs").select("*").eq("source_url", stream_url).limit(1).execute()
                if existing.data:
                    found = existing.data[0]
                    found.setdefault("mood", feats["mood"])
                    found.setdefault("energy_level", feats["energy_level"])
                    found.setdefault("vocal_type", feats["vocal_type"])
                    return found
            raise

    except Exception as e:
        print(f"Saavn dynamic fetch notice for '{query}': {e}")
    return None

# ─── CORE QUEUE RECOMMENDATION ENGINE ───

async def build_ytmusic_mood_queue(
    seed_song: dict,
    limit: int,
    client: Client,
    redis = None,
    exclude_ids: List[str] = None,
    user_id: str = "guest",
    target_language: Optional[str] = None,
) -> List[dict]:
    """
    Builds the Up Next queue matching the exact musical mood of the seed song.
    5-Tier Architecture:
      1. YTMusic watch playlist (radio=True) [FIRST]
      2. Saavn native reco engine
      3. Semantic similarity from catalogue
      4. Same artist (recent songs only, last 2 years)
      5. Genre trending (last resort)
    
    Scores all candidates with similarity_score(), sorts by score,
    filters with anti-fatigue & strict linguistic constraints, and arranges via apply_energy_arc().
    """
    seed_id = str(seed_song.get("id", ""))
    seed_title = (seed_song.get("title") or "").strip()
    seed_artist = (seed_song.get("artist") or "").strip()
    seed_genre = normalize_language(seed_song.get("genre")) or "mix"
    raw_lang = normalize_language(seed_song.get("language")) or ""

    seed_lang = normalize_language(target_language) if target_language else ""
    if not seed_lang or seed_lang in ("mix", "unknown"):
        seed_lang = raw_lang
    if not seed_lang or seed_lang in ("mix", "unknown"):
        seed_lang = seed_genre
    if not seed_lang or seed_lang in ("mix", "unknown"):
        seed_lang = detect_song_language(seed_song)

    effective_target = seed_lang if seed_lang in REGIONAL_LANGS and seed_lang != "mix" else (seed_genre if seed_genre in REGIONAL_LANGS else "mix")

    # Ensure seed song has feature fields accurately populated
    seed_feats = infer_song_features(seed_title, seed_artist, seed_genre)
    seed_mood = (seed_song.get("mood") or seed_feats["mood"]).lower()
    if seed_mood in ("neutral", "", "unknown") and seed_feats["mood"] != "neutral":
        seed_mood = seed_feats["mood"]
    seed_energy = (seed_song.get("energy_level") or seed_feats["energy_level"]).lower()
    if seed_energy == "medium" and seed_feats["energy_level"] != "medium":
        seed_energy = seed_feats["energy_level"]
    seed_vocal = (seed_song.get("vocal_type") or seed_feats["vocal_type"]).lower()
    seed_song["mood"] = seed_mood
    seed_song["energy_level"] = seed_energy
    seed_song["vocal_type"] = seed_vocal


    excluded = {str(x).strip() for x in (exclude_ids or []) if str(x).strip()}
    if seed_id:
        excluded.add(seed_id)

    # Session context (Redis) exclusion
    if redis:
        try:
            sess_users = [user_id] if user_id and user_id not in ["guest", "anonymous"] else [user_id, "guest"]
            for u in sess_users:
                if not u:
                    continue
                session_key = f"beats:session:{u}"
                session_played = await redis.lrange(session_key, 0, -1)
                for sp in (session_played or []):
                    sp_str = sp.decode("utf-8", errors="ignore") if isinstance(sp, (bytes, bytearray)) else str(sp)
                    sp_clean = sp_str.strip()
                    if sp_clean:
                        excluded.add(sp_clean)
        except Exception as se_err:
            print(f"Redis session read notice: {se_err}")

    seen_ids = set(excluded)
    norm_seed_base = get_canonical_title(seed_title)
    seen_titles = {norm_seed_base} if norm_seed_base else set()

    # Pre-resolve canonical titles for all excluded IDs so alternative UUIDs of already-heard tracks are blocked
    if excluded:
        try:
            valid_u_ids = [x for x in excluded if is_valid_uuid(x)]
            if valid_u_ids:
                ex_res = client.table("songs").select("title").in_("id", valid_u_ids[:100]).execute()
                for row in (ex_res.data or []):
                    c = get_canonical_title(row.get("title"))
                    if c:
                        seen_titles.add(c)
        except Exception as ex_err:
            print(f"Excluded titles resolution notice: {ex_err}")

    # Anti-fatigue: exclude last 150 tracks played by this user from play_events (both UUIDs & canonical titles)
    if user_id and user_id not in ["guest", "anonymous"]:
        try:
            recent_res = client.table("play_events")\
                .select("song_id, songs(title)")\
                .eq("user_id", user_id)\
                .order("played_at", desc=True)\
                .limit(150)\
                .execute()
            for row in (recent_res.data or []):
                sid = row.get("song_id")
                if sid:
                    seen_ids.add(str(sid))
                s_obj = row.get("songs")
                if isinstance(s_obj, dict):
                    t_canon = get_canonical_title(s_obj.get("title"))
                    if t_canon:
                        seen_titles.add(t_canon)
        except Exception as e:
            print(f"Radio recent events exclusion error: {e}")

    # Soft anti-fatigue: recently served Up Next titles in Redis (last 120, 6h TTL)
    upnext_served_titles = set()
    upnext_served_key = f"beats:upnext_served:{user_id}" if user_id else "beats:upnext_served:guest"
    if redis:
        try:
            served_raw = await redis.lrange(upnext_served_key, 0, -1)
            for st in (served_raw or []):
                st_str = st.decode("utf-8", errors="ignore") if isinstance(st, (bytes, bytearray)) else str(st)
                st_clean = st_str.strip()
                if st_clean:
                    upnext_served_titles.add(st_clean)
        except Exception as us_err:
            print(f"Redis upnext_served read notice: {us_err}")

    candidate_pool: List[dict] = []
    pool_seen_keys = set()

    def add_candidate(s: dict):
        if not s:
            return
        cid = str(s.get("id") or s.get("source_url") or "")
        canon = get_canonical_title(s.get("title", ""))
        key = (cid, canon)
        if key in pool_seen_keys or cid in seen_ids or (canon and canon in seen_titles):
            return
        pool_seen_keys.add(key)
        candidate_pool.append(s)

    # ═══════════════════════════════════════════════════════════════════════
    # TIER 1: Full YouTube Music Up Next Replication (Watch + Related + Playlists + Seed-Hop)
    # ═══════════════════════════════════════════════════════════════════════
    try:
        yt_graph = None
        norm_graph_key = f"beats:yt_graph:{norm_seed_base or seed_id}"
        if redis:
            try:
                cached_graph = await redis.get(norm_graph_key)
                if cached_graph:
                    yt_graph = json.loads(cached_graph)
            except Exception:
                pass

        def _simplify_yt_track(t: dict) -> Optional[dict]:
            t_title = (t.get("title") or "").strip()
            if not t_title:
                return None
            artists = t.get("artists") or []
            primary_art = artists[0].get("name", "") if artists and isinstance(artists[0], dict) else ""
            return {
                "title": t_title,
                "primary_art": primary_art,
                "videoId": t.get("videoId"),
            }

        def _fetch_yt_base_graph():
            try:
                yt = YTMusic()
                clean_seed_t = re.sub(r'\(.*?\)|\[.*?\]', '', seed_title).strip()
                prim_art = get_primary_artist(seed_song) or seed_artist
                query = f"{clean_seed_t} {prim_art}".strip()
                search_res = yt.search(query, filter="songs")
                if not search_res:
                    search_res = yt.search(clean_seed_t, filter="songs")
                if not search_res:
                    search_res = yt.search(f"{seed_title} {seed_artist}".strip(), filter="songs")
                if not search_res or "videoId" not in search_res[0]:
                    return None

                vid = search_res[0]["videoId"]
                wp = yt.get_watch_playlist(videoId=vid, radio=True, limit=50)
                watch_tracks = [
                    x for x in (_simplify_yt_track(t) for t in (wp.get("tracks") or [])) if x
                ]

                related_tracks = []
                rec_playlists = []
                rel_id = wp.get("related")
                if rel_id:
                    try:
                        rel_sections = yt.get_song_related(rel_id)
                        for sec in (rel_sections or []):
                            sec_title = (sec.get("title") or "").lower()
                            contents = sec.get("contents") or []
                            if "you might also like" in sec_title:
                                for c in contents:
                                    st = _simplify_yt_track(c)
                                    if st:
                                        related_tracks.append(st)
                            elif "recommended playlists" in sec_title:
                                for c in contents:
                                    pl_id = c.get("playlistId")
                                    if pl_id:
                                        rec_playlists.append({
                                            "playlistId": pl_id,
                                            "title": c.get("title", ""),
                                        })
                    except Exception as rel_err:
                        print(f"YT related graph notice: {rel_err}")

                return {
                    "vid": vid,
                    "watch_tracks": watch_tracks,
                    "related_tracks": related_tracks,
                    "rec_playlists": rec_playlists,
                }
            except Exception as e:
                print(f"YT base graph error: {e}")
                return None

        if not yt_graph:
            yt_graph = await asyncio.wait_for(asyncio.to_thread(_fetch_yt_base_graph), timeout=9.0)
            if yt_graph and redis:
                try:
                    await redis.set(norm_graph_key, json.dumps(yt_graph), ex=1800)
                except Exception:
                    pass

        if yt_graph:
            watch_tracks = yt_graph.get("watch_tracks") or []
            related_tracks = yt_graph.get("related_tracks") or []
            rec_playlists = yt_graph.get("rec_playlists") or []

            # Merge watch_tracks + related_tracks, preserving order and deduplicating by canonical title
            merged_yt = []
            yt_seen_canon = set()
            for t in (watch_tracks + related_tracks):
                c = get_canonical_title(t.get("title", ""))
                if not c or c in seen_titles or c in yt_seen_canon:
                    continue
                yt_seen_canon.add(c)
                merged_yt.append(t)

            fresh_yt = [t for t in merged_yt if get_canonical_title(t.get("title", "")) not in upnext_served_titles]

            # Dynamic Graph Expansion:
            # Replicate YTMusic's radio continuation by expanding a recommended playlist (shuffled)
            # and/or hopping to an unseen related track if fresh candidates are running low.
            need_expansion = len(fresh_yt) < (limit * 2) or len(upnext_served_titles) > 10
            if need_expansion and (rec_playlists or fresh_yt):
                def _expand_yt_graph(playlists, hop_candidates):
                    extra = []
                    try:
                        yt = YTMusic()
                        # 1. Sample 1-2 recommended playlists with shuffle=True
                        if playlists:
                            sample_pls = random.sample(playlists[:6], k=min(2, len(playlists[:6])))
                            for pl in sample_pls:
                                try:
                                    pl_wp = yt.get_watch_playlist(playlistId=pl["playlistId"], shuffle=True, limit=25)
                                    for tr in (pl_wp.get("tracks") or []):
                                        st = _simplify_yt_track(tr)
                                        if st:
                                            extra.append(st)
                                except Exception:
                                    pass
                        # 2. Seed-hop to an unseen track's radio if we still have hop candidates
                        hop_vids = [h.get("videoId") for h in hop_candidates if h.get("videoId")]
                        if hop_vids:
                            hop_vid = random.choice(hop_vids[:8])
                            try:
                                hop_wp = yt.get_watch_playlist(videoId=hop_vid, radio=True, limit=30)
                                for tr in (hop_wp.get("tracks") or []):
                                    st = _simplify_yt_track(tr)
                                    if st:
                                        extra.append(st)
                            except Exception:
                                pass
                    except Exception as exp_err:
                        print(f"YT graph expansion notice: {exp_err}")
                    return extra

                hop_source = [t for t in (related_tracks + watch_tracks[5:]) if get_canonical_title(t.get("title", "")) not in seen_titles]
                expanded_raw = await asyncio.wait_for(
                    asyncio.to_thread(_expand_yt_graph, rec_playlists, hop_source),
                    timeout=6.0,
                )
                for t in (expanded_raw or []):
                    c = get_canonical_title(t.get("title", ""))
                    if not c or c in seen_titles or c in yt_seen_canon:
                        continue
                    yt_seen_canon.add(c)
                    merged_yt.append(t)

            # Recompute fresh vs recycled pools after expansion
            fresh_yt = [t for t in merged_yt if get_canonical_title(t.get("title", "")) not in upnext_served_titles]
            recycled_yt = [t for t in merged_yt if get_canonical_title(t.get("title", "")) in upnext_served_titles]

            # Build balanced resolution batch:
            # Top 6 primary fresh (shuffled slightly for variety) + up to 18 deeper/related/playlist fresh
            target_batch_size = max(limit * 2 + 4, 28)
            selected_tracks = []
            if fresh_yt:
                head = list(fresh_yt[:8])
                random.shuffle(head)
                tail = list(fresh_yt[8:])
                random.shuffle(tail)
                selected_tracks.extend((head + tail)[:target_batch_size])

            if len(selected_tracks) < target_batch_size and recycled_yt:
                random.shuffle(recycled_yt)
                selected_tracks.extend(recycled_yt[:(target_batch_size - len(selected_tracks))])

            if selected_tracks:
                sem = asyncio.Semaphore(10)
                async with httpx.AsyncClient(headers={"User-Agent": "Mozilla/5.0"}, timeout=6.5) as shared_hclient:
                    async def _resolve_yt_track(t):
                        t_title = (t.get("title") or "").strip()
                        canon_t = get_canonical_title(t_title)
                        if not canon_t or canon_t in seen_titles:
                            return None
                        clean_t = re.sub(r'\(.*?\)|\[.*?\]', '', t_title).strip()
                        primary_art = t.get("primary_art") or ""
                        if len(clean_t) >= 2:
                            # 1. Fast local catalog lookup first (10-20ms)
                            try:
                                clean_base = re.sub(r'\(.*?\)|\[.*?\]', '', clean_t).strip()
                                c_q = client.table("songs").select("*").eq("status", "available").ilike("title", f"%{clean_base}%")
                                if effective_target and effective_target != "mix":
                                    c_q = c_q.or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")
                                c_res = c_q.limit(3).execute()
                                if c_res.data:
                                    for found_s in c_res.data:
                                        if get_canonical_title(found_s.get("title")) == canon_t and str(found_s.get("id")) not in seen_ids:
                                            found_s["tier"] = 1
                                            return found_s
                            except Exception:
                                pass

                            # 2. Dynamic fetch from JioSaavn with shared HTTP client & preferred_genre constraint
                            async with sem:
                                res = await fetch_saavn_song_on_the_fly(
                                    f"{clean_t} {primary_art}".strip(),
                                    client,
                                    preferred_genre=effective_target if effective_target != "mix" else seed_genre,
                                    hclient=shared_hclient,
                                )
                                if res:
                                    res_canon = get_canonical_title(res.get("title"))
                                    if res_canon and res_canon not in seen_titles and str(res.get("id")) not in seen_ids:
                                        res["tier"] = 1
                                        return res
                                return None
                        return None

                    resolved_batch = await asyncio.gather(*[_resolve_yt_track(t) for t in selected_tracks])
                    for dyn in resolved_batch:
                        if dyn:
                            dyn["tier"] = 1
                            dyn_m = (dyn.get("mood") or "neutral").lower()
                            if dyn_m in ("neutral", "unknown") and seed_mood not in ("neutral", "unknown"):
                                dyn_e = (dyn.get("energy_level") or "medium").lower()
                                if seed_mood in ("romantic", "chill") and dyn_e != "high":
                                    dyn["mood"] = seed_mood
                                elif seed_mood == "sad" and dyn_e != "high":
                                    dyn["mood"] = seed_mood
                                elif seed_mood == "energetic" and dyn_e != "low":
                                    dyn["mood"] = seed_mood
                            add_candidate(dyn)
    except Exception as yt_err:
        print(f"Tier 1 (YTMusic Up Next graph) notice: {yt_err}")


    # ══════════════════════════════════════════════════════════
    # TIER 2: Saavn Native Reco Engine (only if Tier 1 needs more candidates)
    # ══════════════════════════════════════════════════════════
    saavn_candidates = []
    if len(candidate_pool) < limit + 6:
        cand_cache_key = f"beats:mood_cands:{seed_id}"
        if redis:
            try:
                cached_cands = await redis.get(cand_cache_key)
                if cached_cands:
                    saavn_candidates = json.loads(cached_cands)
            except Exception:
                pass

        if not saavn_candidates:
            try:
                async with httpx.AsyncClient(headers={"User-Agent": "Mozilla/5.0"}, timeout=6.0) as hclient:
                    s_query = f"{seed_title} {seed_artist}".strip()
                    s_url = f"https://www.jiosaavn.com/api.php?__call=search.getResults&_format=json&_marker=0&n=5&p=1&q={quote(s_query)}"
                    sr = await hclient.get(s_url)
                    s_results = sr.json().get("results", []) if sr.status_code == 200 else []
                    pids = [res.get("id") for res in s_results if res.get("id")]

                    raw_recos = []
                    for pid in pids[:2]:
                        try:
                            reco_url = f"https://www.jiosaavn.com/api.php?__call=reco.getreco&_format=json&_marker=0&pid={pid}"
                            rr = await hclient.get(reco_url)
                            rdata = rr.json()
                            if isinstance(rdata, list):
                                raw_recos.extend(rdata)
                            elif isinstance(rdata, dict):
                                raw_recos.extend(rdata.get(pid, []))
                        except Exception:
                            pass
                        if len(raw_recos) >= limit:
                            break

                    if len(raw_recos) < limit:
                        film_clean = re.sub(r'\(.*?\)|\[.*?\]', '', seed_song.get("film") or "").replace("Single", "").strip()
                        if film_clean.lower().startswith("from "):
                            film_clean = film_clean[5:].strip()

                        search_queries = []
                        if film_clean and len(film_clean) >= 3 and film_clean.lower() not in ("album", "single", "unknown"):
                            search_queries.append(f"{film_clean} {seed_lang}".strip() if seed_lang in REGIONAL_LANGS else film_clean)

                        primary_art = get_primary_artist(seed_song) or ""
                        if primary_art and len(primary_art) >= 3 and primary_art.lower() not in ("various", "unknown"):
                            search_queries.append(f"{primary_art} songs")

                        if seed_genre == "phonk":
                            search_queries.append("drift phonk")
                        elif seed_lang in REGIONAL_LANGS:
                            if seed_mood in ("romantic", "chill") or seed_energy == "low":
                                search_queries.append(f"{seed_lang} love melody hits")
                            elif seed_mood == "sad":
                                search_queries.append(f"{seed_lang} sad melody songs")
                            elif seed_mood == "energetic" or seed_energy == "high":
                                search_queries.append(f"{seed_lang} dance party hits")
                            elif seed_mood == "dark":
                                search_queries.append(f"{seed_lang} mass action theme")
                            else:
                                search_queries.append(f"latest {seed_lang} hits")
                        elif effective_target and effective_target != "mix":
                            search_queries.append(f"latest {effective_target} hits")
                        else:
                            search_queries.append(f"{seed_artist} songs" if seed_artist else "trending songs")

                        for sq in search_queries:
                            try:
                                fb_url = f"https://www.jiosaavn.com/api.php?__call=search.getResults&_format=json&_marker=0&n=15&p=1&q={quote(sq)}"
                                fr = await hclient.get(fb_url)
                                if fr.status_code == 200:
                                    raw_recos.extend(fr.json().get("results", []) or [])
                            except Exception:
                                pass
                            if len(raw_recos) >= limit * 2:
                                break

                    ingested = []
                    for item in raw_recos:
                        raw_t = html.unescape(item.get("song") or item.get("title") or "")
                        title = raw_t.replace("&quot;", '"').replace("&#039;", "'").strip()
                        canon = get_canonical_title(title)
                        if not canon or canon in seen_titles:
                            continue

                        enc = item.get("encrypted_media_url")
                        if not enc:
                            continue

                        raw_item_lang = (item.get("language") or "").strip().lower()
                        album_name = html.unescape(item.get("album") or "").strip()

                        if seed_lang in REGIONAL_LANGS:
                            if raw_item_lang in REGIONAL_LANGS and raw_item_lang != seed_lang:
                                continue
                            other_langs = REGIONAL_LANGS - {seed_lang}
                            pattern = r'\b(' + '|'.join(other_langs) + r')\b'
                            if re.search(pattern, title, re.I) or re.search(pattern, album_name, re.I):
                                continue

                        raw_a = html.unescape(item.get("singers") or item.get("primary_artists") or "Various")
                        artist = raw_a.replace("&quot;", '"').replace("&#039;", "'").strip()
                        stream_url = decrypt_saavn_url(enc)
                        thumb = (item.get("image") or "").replace("150x150", "500x500")
                        lang = raw_item_lang if raw_item_lang else (seed_lang if seed_lang != "mix" else "mix")
                        genre = lang if lang in ["tamil", "hindi", "english", "malayalam", "phonk", "telugu"] else "mix"

                        feats = infer_song_features(title, artist, genre)
                        cand_m = feats["mood"]
                        if cand_m in ("neutral", "unknown") and seed_mood not in ("neutral", "unknown"):
                            if seed_mood in ("romantic", "chill") and feats["energy_level"] != "high":
                                cand_m = seed_mood
                            elif seed_mood == "sad" and feats["energy_level"] != "high":
                                cand_m = seed_mood
                            elif seed_mood == "energetic" and feats["energy_level"] != "low":
                                cand_m = seed_mood

                        record = {
                            "title": title,
                            "artist": artist,
                            "film": album_name,
                            "genre": genre,
                            "language": lang,
                            "duration": int(item.get("duration") or 180),
                            "thumbnail_url": thumb,
                            "source_url": stream_url,
                            "source_site": "jiosaavn_cdn",
                            "play_count": 5000,
                            "status": "available",
                            "mood": cand_m,
                            "energy_level": feats["energy_level"],
                            "vocal_type": feats["vocal_type"],
                        }

                        saved = None
                        try:
                            ins = client.table("songs").insert(record).execute()
                            if ins.data:
                                saved = ins.data[0]
                        except Exception as ins_err:
                            err_str = str(ins_err)
                            if "column" in err_str.lower() or "schema cache" in err_str.lower() or "42703" in err_str or "PGRST204" in err_str:
                                fb_rec = {k: v for k, v in record.items() if k not in ("mood", "energy_level", "vocal_type")}
                                try:
                                    ins = client.table("songs").insert(fb_rec).execute()
                                    if ins.data:
                                        saved = ins.data[0]
                                except Exception:
                                    pass

                            if not saved:
                                try:
                                    ex = client.table("songs").select("*").eq("source_url", stream_url).limit(1).execute()
                                    if ex.data:
                                        saved = ex.data[0]
                                except Exception:
                                    pass

                        if saved:
                            saved.setdefault("mood", feats["mood"])
                            saved.setdefault("energy_level", feats["energy_level"])
                            saved.setdefault("vocal_type", feats["vocal_type"])
                            ingested.append(saved)
                        if len(ingested) >= limit * 2:
                            break

                    saavn_candidates = ingested
                    if redis and saavn_candidates:
                        try:
                            await redis.set(cand_cache_key, json.dumps(saavn_candidates), ex=300)
                        except Exception:
                            pass
            except Exception as saavn_err:
                print(f"Tier 2 (Saavn native reco) notice: {saavn_err}")

    shuffled_saavn = list(saavn_candidates)
    random.shuffle(shuffled_saavn)
    for s in shuffled_saavn:
        s["tier"] = 2
        add_candidate(s)

    # ══════════════════════════════════════════════════════════
    # TIER 3: Semantic Similarity from Catalogue (fallback only)
    # ══════════════════════════════════════════════════════════
    if len(candidate_pool) < limit + 4:
        try:
            cat_q = client.table("songs").select("*").eq("status", "available")
            if effective_target and effective_target != "mix":
                cat_q = cat_q.or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")
            
            # Dynamic offset over top 350 songs to rotate fresh catalogue songs rather than looping same 60
            rand_offset = random.randint(0, 150)
            cat_res = cat_q.order("play_count", desc=True).range(rand_offset, rand_offset + 80).execute()
            cat_pool = cat_res.data or []

            # Also pull recently added songs for freshness
            try:
                fresh_q = client.table("songs").select("*").eq("status", "available")
                if effective_target and effective_target != "mix":
                    fresh_q = fresh_q.or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")
                fresh_res = fresh_q.order("scraped_at", desc=True).limit(40).execute()
                if fresh_res.data:
                    cat_pool.extend(fresh_res.data)
            except Exception:
                pass

            random.shuffle(cat_pool)
            for s in cat_pool:
                s["tier"] = 3
                s_m = infer_mood(s.get("title", ""), s.get("artist", ""), s.get("genre", ""))
                s_e = infer_energy_level(s.get("title", ""), s.get("artist", ""), s.get("genre", ""), mood=s_m)
                if seed_mood in ("romantic", "chill") or seed_energy == "low":
                    if s_m not in ("romantic", "chill") or s_e == "high":
                        continue
                elif seed_mood == "sad":
                    if s_m not in ("sad", "chill") or s_e == "high":
                        continue
                elif seed_mood == "energetic" or seed_energy == "high":
                    if s_m in ("sad", "chill") or s_e == "low":
                        continue
                add_candidate(s)
        except Exception as cat_err:
            print(f"Tier 3 (Semantic catalogue) notice: {cat_err}")


    # ══════════════════════════════════════════════════════════
    # TIER 4: Same Artist (Recent songs only, last 2 years - fallback only)
    # ══════════════════════════════════════════════════════════
    if len(candidate_pool) < limit + 4 and seed_artist and seed_artist != "Unknown":
        primary_artist = re.split(r"[,&|]|\sfeat\.?|\sft\.?", seed_artist, flags=re.I)[0].strip()
        if len(primary_artist) >= 3:
            try:
                current_year = datetime.now(IST).year
                cutoff_year = current_year - 2

                art_q = client.table("songs")\
                    .select("*")\
                    .eq("status", "available")\
                    .ilike("artist", f"%{primary_artist}%")
                if effective_target and effective_target != "mix":
                    art_q = art_q.or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")

                # Prioritize recent songs with year >= cutoff_year
                recent_songs = []
                try:
                    recent_res = art_q.gte("year", cutoff_year).order("scraped_at", desc=True).limit(25).execute()
                    recent_songs = recent_res.data or []
                except Exception:
                    recent_songs = []

                # Fallback to most recently added if year column is sparse
                if not recent_songs:
                    fallback_res = art_q.order("scraped_at", desc=True).limit(25).execute()
                    recent_songs = fallback_res.data or []

                random.shuffle(recent_songs)
                for s in recent_songs:
                    s["tier"] = 4
                    add_candidate(s)
            except Exception as art_err:
                print(f"Tier 4 (Same artist recent) notice: {art_err}")

    # ══════════════════════════════════════════════════════════
    # TIER 5: Genre Trending (Last resort)
    # ══════════════════════════════════════════════════════════
    if len(candidate_pool) < limit:
        try:
            pop_q = client.table("songs").select("*").eq("status", "available")
            if effective_target and effective_target != "mix":
                pop_q = pop_q.or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")
            pop_offset = random.randint(0, 80)
            pop_res = pop_q.order("play_count", desc=True).range(pop_offset, pop_offset + 80).execute()
            pop_pool = pop_res.data or []
            random.shuffle(pop_pool)
            for s in pop_pool:
                s["tier"] = 5
                s_m = infer_mood(s.get("title", ""), s.get("artist", ""), s.get("genre", ""))
                s_e = infer_energy_level(s.get("title", ""), s.get("artist", ""), s.get("genre", ""), mood=s_m)
                if seed_mood in ("romantic", "chill") or seed_energy == "low":
                    if s_m not in ("romantic", "chill") or s_e == "high":
                        continue
                elif seed_mood == "sad":
                    if s_m not in ("sad", "chill") or s_e == "high":
                        continue
                elif seed_mood == "energetic" or seed_energy == "high":
                    if s_m in ("sad", "chill") or s_e == "low":
                        continue
                add_candidate(s)
        except Exception as pop_err:
            print(f"Tier 5 (Trending backfill) notice: {pop_err}")

    # ─── SCORING, SORTING & CAN_ADD_SONG FILTERING ───

    # 1. Score every candidate before filtering and store "similarity_score" with subtle freshness jitter
    for cand in candidate_pool:
        base_s = similarity_score(seed_song, cand)
        cand["similarity_score"] = round(base_s + random.uniform(-0.03, 0.03), 3)

    # 2. Sort candidates by score descending before can_add_song() filter
    candidate_pool.sort(key=lambda x: x.get("similarity_score", 0.0), reverse=True)

    # 3. Filter candidates
    artist_pool_counts: Dict[str, int] = {}
    film_pool_counts: Dict[str, int] = {}

    def can_add_song(s: dict) -> bool:
        sid = str(s.get("id", ""))
        if not sid or sid in seen_ids:
            return False
        canon = get_canonical_title(s.get("title", ""))
        if not canon or canon in seen_titles:
            return False

        # Strict linguistic integrity
        s_g = normalize_language(s.get("genre"))
        s_l = normalize_language(s.get("language"))
        s_title = (s.get("title") or "").strip()
        s_film = (s.get("film") or "").strip()

        cand_lang = s_l if (s_l and s_l not in ("mix", "unknown", "instrumental")) else s_g

        if effective_target and effective_target not in ("mix", "unknown"):
            # 1. Candidate language must match effective target
            if cand_lang and cand_lang not in ("mix", "unknown") and cand_lang != effective_target:
                return False
            # 2. Candidate genre must not conflict with effective target
            if s_g in REGIONAL_LANGS and s_g != effective_target:
                return False
            if s_l in REGIONAL_LANGS and s_l != effective_target:
                return False
            # 3. Check for other language mentions in title/film
            other_langs = REGIONAL_LANGS - {effective_target}
            pattern = r'\b(' + '|'.join(other_langs) + r')\b'
            if re.search(pattern, s_title, re.I) or re.search(pattern, s_film, re.I):
                return False

        # Strict acoustic mood and energy harmony (no jarring transitions)
        s_m = (s.get("mood") or "").strip().lower()
        if not s_m or s_m in ("neutral", "unknown"):
            s_m = infer_mood(s_title, s.get("artist", ""), s.get("genre", ""))

        s_e = (s.get("energy_level") or "").strip().lower()
        if not s_e or s_e == "medium":
            s_e = infer_energy_level(s_title, s.get("artist", ""), s.get("genre", ""), mood=s_m)

        # If seed is romantic or calm/chill melody (e.g. "Adiye"):
        # Strictly reject non-matching songs (require romantic or chill, forbid high energy)
        if seed_mood in ("romantic", "chill") or seed_energy == "low":
            if s_m not in ("romantic", "chill") or s_e == "high":
                return False

        # If seed is sad / heartbreak: strictly reject upbeat dance, party, or dark tracks
        if seed_mood == "sad":
            if s_m in ("energetic", "dark") or s_e == "high":
                return False

        # If seed is energetic / dance: strictly reject slow romantic ballads, sad, or low-energy acoustic tracks
        if seed_mood == "energetic" or seed_energy == "high":
            if s_m in ("romantic", "sad", "chill") or s_e == "low":
                return False
            if s_m not in ("energetic", "cinematic") and s_e != "high":
                return False

        # If seed is dark: reject light romantic pop
        if seed_mood == "dark":
            if s_m in ("romantic", "chill"):
                return False

        # Album / Film diversity: max 2 songs per film / album
        film_clean = s_film.lower()
        if film_clean and film_clean not in ("single", "album", "unknown", ""):
            if film_pool_counts.get(film_clean, 0) >= 2:
                return False

        # Artist diversity: check primary and all co-artists (allow up to 3 per artist in queue)
        all_art_names = set()
        art = get_primary_artist(s)
        if art:
            all_art_names.add(art)
        for a_name in [a.strip().lower() for a in re.split(r"[,&|]|\sfeat\.?|\sft\.?", s.get("artist") or "", flags=re.I) if len(a.strip()) >= 3]:
            all_art_names.add(a_name)
        if any(artist_pool_counts.get(a_name, 0) >= 3 for a_name in all_art_names):
            return False

        return True

    qualified_songs: List[dict] = []

    def _accept_qualified(s: dict):
        sid = str(s.get("id", ""))
        canon = get_canonical_title(s.get("title", ""))
        seen_ids.add(sid)
        if canon:
            seen_titles.add(canon)
        all_art_names = set()
        art = get_primary_artist(s)
        if art:
            all_art_names.add(art)
        for a_name in [a.strip().lower() for a in re.split(r"[,&|]|\sfeat\.?|\sft\.?", s.get("artist") or "", flags=re.I) if len(a.strip()) >= 3]:
            all_art_names.add(a_name)
        for a_name in all_art_names:
            artist_pool_counts[a_name] = artist_pool_counts.get(a_name, 0) + 1
        film_clean = (s.get("film") or "").strip().lower()
        if film_clean and film_clean not in ("single", "album", "unknown", ""):
            film_pool_counts[film_clean] = film_pool_counts.get(film_clean, 0) + 1
        qualified_songs.append(s)

    # Pass 1: Strictly fresh songs (never played AND not recently served in Up Next)
    recycled_candidates = []
    for s in candidate_pool:
        if can_add_song(s):
            canon = get_canonical_title(s.get("title", ""))
            if canon and canon in upnext_served_titles:
                recycled_candidates.append(s)
            else:
                _accept_qualified(s)

    # Pass 2: Only if strictly fresh pool < limit, allow recently served (but never played)
    if len(qualified_songs) < limit and recycled_candidates:
        for s in recycled_candidates:
            if can_add_song(s):
                _accept_qualified(s)
                if len(qualified_songs) >= limit:
                    break

    # 4. Guaranteed linguistic backfill if candidates pool was tight
    if len(qualified_songs) < limit and effective_target and effective_target != "mix":
        try:
            extra_q = client.table("songs")\
                .select("*")\
                .eq("status", "available")\
                .or_(f"genre.eq.{effective_target},language.ilike.{effective_target}")
            bf_offset = random.randint(0, 60)
            extra_res = extra_q.order("play_count", desc=True).range(bf_offset, bf_offset + limit * 4).execute()
            extra_pool = extra_res.data or []
            random.shuffle(extra_pool)
            for s in extra_pool:
                if can_add_song(s):
                    sid = str(s.get("id", ""))
                    canon = get_canonical_title(s.get("title", ""))
                    seen_ids.add(sid)
                    if canon:
                        seen_titles.add(canon)
                    s["tier"] = 5
                    qualified_songs.append(s)
                    if len(qualified_songs) >= limit:
                        break
        except Exception as bf_err:
            print(f"Linguistic backfill notice: {bf_err}")

    # ─── ENERGY ARC ARRANGEMENT & ARTIST DIVERSITY ───
    final_queue = apply_energy_arc(qualified_songs, limit=limit)

    # Record served titles in Redis so subsequent Up Next queues rotate fresh tracks
    if redis and final_queue:
        try:
            served_canons = [get_canonical_title(s.get("title", "")) for s in final_queue]
            served_canons = [c for c in served_canons if c]
            if served_canons:
                await redis.lpush(upnext_served_key, *served_canons)
                await redis.ltrim(upnext_served_key, 0, 119)
                await redis.expire(upnext_served_key, 21600)
        except Exception as us_write_err:
            print(f"Redis upnext_served write notice: {us_write_err}")

    return final_queue
