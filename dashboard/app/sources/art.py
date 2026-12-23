"""Famous paintings for the slideshow, from museums with free open-access APIs (no keys).

Sources: the Art Institute of Chicago, The Metropolitan Museum of Art and the Cleveland Museum
of Art. Public-domain works only (each API filters them), downloaded once into cache/art/ and
served locally, so the TV never pulls from a museum on every slide. Refreshed about once a day:
each refresh picks a random handful from a wider set of each artist's works and adds them to the
collection, which grows to MAX_WORKS and then swaps its oldest paintings for new ones.

Beside the artists there is a second set, "modern and recent art" (Settings → Photos): paintings
and drawings picked by date, 1900 to today, whoever made them. Open-access works stop at about
1930 because of copyright, so the newer ones come from the Art Institute of Chicago alone. Its
terms allow its images "for noncommercial educational and personal use" provided the author and
source are cited and copyright notices are kept (https://www.artic.edu/terms), and it serves those
images no larger than 843 pixels wide. That is the size fetched, and the notice is shown with the
credit. This set is for a screen at home; it is not a licence to publish the pictures anywhere.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from ..config import Settings

log = logging.getLogger("dashboard")
API = "https://api.artic.edu/api/v1/artworks/search"
IIIF = "https://www.artic.edu/iiif/2/{image_id}/full/1686,/0/default.jpg"
MET_SEARCH = "https://collectionapi.metmuseum.org/public/collection/v1.1/search"
MET_OBJECT = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{id}"
CMA_SEARCH = "https://openaccess-api.clevelandart.org/api/artworks/"
PROVIDERS = {"aic": "Art Institute of Chicago", "met": "The Metropolitan Museum of Art", "cma": "Cleveland Museum of Art"}
HEADERS = {"User-Agent": "WatcherDashboard/1.0 (home dashboard)", "AIC-User-Agent": "WatcherDashboard/1.0"}
DEFAULT_ARTISTS = ["Vincent van Gogh", "Claude Monet", "Johannes Vermeer", "Rembrandt van Rijn", "Katsushika Hokusai", "Edgar Degas",
                   "Pierre-Auguste Renoir", "Paul Cézanne", "Georges Seurat", "Gustave Caillebotte", "Edward Hopper", "Georgia O'Keeffe",
                   "Mary Cassatt", "J. M. W. Turner", "Winslow Homer", "Grant Wood", "Henri de Toulouse-Lautrec", "Camille Pissarro"]
CREDIT = "Art Institute of Chicago"
PER_ARTIST_DEFAULT = 5
MAX_WORKS = 240        # paintings kept on disk (about 100-200 MB); the oldest make room for new ones
NEW_PER_REFRESH = 60   # new paintings downloaded per daily refresh at most
SEARCH_WIDTH = 40      # results looked at per artist and museum, sampled from at random
_ID = re.compile(r"^[0-9]{1,9}$")

# ---- modern and recent art: by date, not by artist ------------------------------------------------
MODERN_FROM = 1900
RECENT_FROM = 1950        # two thirds of what is fetched is from this year on
MODERN_MAX = 90           # of the MAX_WORKS kept on disk
MODERN_PER_REFRESH = 24   # new ones a day once the set has started
MODERN_FIRST_FILL = 40    # the first day brings more, so the change shows at once
IIIF_SMALL = "https://www.artic.edu/iiif/2/{image_id}/full/843,/0/default.jpg"  # the largest size the museum serves for works still in copyright
AIC_TYPES = [1, 14]       # Painting; Drawing and Watercolor
CMA_TYPES = ("Painting", "Drawing")
# A light filter for a screen the whole family walks past. It reads the title and the museum's own subject tags.
_NOT_FOR_THE_LIVING_ROOM = re.compile(r"\b(nudes?|nudity|naked|erotic\w*|sexual\w*|violence|death|corpses?|torture)\b", re.I)


def sources(settings: Settings) -> list[str]:
    """Which museums to draw from (Settings → Photos); all three unless narrowed."""
    raw = (settings.cfg.get("photos") or {}).get("art_sources")
    if isinstance(raw, str):
        raw = raw.split(",")
    chosen = [str(x).strip().lower() for x in (raw or []) if str(x).strip().lower() in PROVIDERS]
    return chosen or list(PROVIDERS)


def modern(settings: Settings) -> bool:
    """Is the "modern and recent art" set switched on?"""
    return bool((settings.cfg.get("photos") or {}).get("art_modern", True))


def family_friendly(*texts: Any) -> bool:
    return not any(_NOT_FOR_THE_LIVING_ROOM.search(str(t or "")) for t in texts)


def _by(artist: str, name: str) -> bool:
    return artist.lower().split()[-1] in (name or "").lower()


def art_dir(settings: Settings) -> Path:
    return settings.cache_dir / "art"


def catalog_path(settings: Settings) -> Path:
    return art_dir(settings) / "catalog.json"


def artists(settings: Settings) -> list[str]:
    raw = (settings.cfg.get("photos") or {}).get("artists") or DEFAULT_ARTISTS
    if isinstance(raw, str):
        raw = raw.split(",")
    return [str(a).strip() for a in raw if str(a).strip()][:30]


def caption_for(work: dict[str, Any]) -> str:
    bits = [work.get("title") or "Untitled", work.get("artist") or ""]
    text = " — ".join(b for b in bits if b)
    return f"{text}, {work['date']}" if work.get("date") else text


def parse_search(raw: dict[str, Any], artist: str, limit: int) -> list[dict[str, Any]]:
    """Art Institute of Chicago: keep works that have an image and plausibly belong to the artist searched for."""
    out = []
    for a in raw.get("data") or []:
        if not a.get("image_id") or not a.get("title") or not _by(artist, a.get("artist_title")):
            continue
        out.append({"id": f"aic-{a['id']}", "title": a["title"].strip(), "artist": (a.get("artist_title") or artist).strip(), "date": (a.get("date_display") or "").strip(),
                    "image": IIIF.format(image_id=a["image_id"]), "credit": PROVIDERS["aic"]})
        if len(out) >= limit:
            break
    return out


def parse_met_object(obj: dict[str, Any], artist: str) -> dict[str, Any] | None:
    """The Met: one object record -> a work, or None when it is not a public-domain image by that artist."""
    if not obj.get("isPublicDomain") or not obj.get("primaryImageSmall") or not obj.get("title") or not _by(artist, obj.get("artistDisplayName")):
        return None
    return {"id": f"met-{obj['objectID']}", "title": str(obj["title"]).strip(), "artist": str(obj.get("artistDisplayName") or artist).strip(),
            "date": str(obj.get("objectDate") or "").strip(), "image": obj["primaryImageSmall"], "credit": PROVIDERS["met"]}


def parse_cma(raw: dict[str, Any], artist: str | None, limit: int) -> list[dict[str, Any]]:
    """Cleveland Museum of Art open-access search -> works (CC0 with a web image).
    With no artist it is the by-date search: any named artist, family filter on, marked as the modern set."""
    out = []
    for a in raw.get("data") or []:
        image = ((a.get("images") or {}).get("web") or {}).get("url")
        creators = a.get("creators") or []
        who = str((creators[0].get("description") if creators else "") or "").split(" (")[0].strip()
        if not image or not a.get("title"):
            continue
        if artist is None and (not who or not family_friendly(a.get("title"))):
            continue
        if artist is not None and not _by(artist, who):
            continue
        work = {"id": f"cma-{a['id']}", "title": str(a["title"]).strip(), "artist": who or artist, "date": str(a.get("creation_date") or "").strip(),
                "image": image, "credit": PROVIDERS["cma"]}
        out.append(work if artist is not None else {**work, "set": "modern"})
        if len(out) >= limit:
            break
    return out


def parse_aic_modern(raw: dict[str, Any], limit: int = 1000) -> list[dict[str, Any]]:
    """Art Institute of Chicago, by-date search -> works for the modern set.

    A work the museum marks public domain is fetched at full size. Any other is fetched at the size the
    museum serves for works in copyright, and carries its copyright notice in the credit line."""
    out = []
    for a in raw.get("data") or []:
        title, who, image_id = str(a.get("title") or "").strip(), str(a.get("artist_title") or "").strip(), str(a.get("image_id") or "")
        try:
            year = int(a.get("date_start"))
        except (TypeError, ValueError):
            continue
        if not title or not who or not re.fullmatch(r"[0-9a-f-]{36}", image_id) or year < MODERN_FROM or not _ID.match(str(a.get("id") or "")):
            continue
        if not family_friendly(title, *(a.get("term_titles") or []), *(a.get("subject_titles") or [])):
            continue
        free = a.get("is_public_domain") is True
        notice = " ".join(str(a.get("copyright_notice") or "").split())[:110]
        out.append({"id": f"aic-{a['id']}", "title": title, "artist": who, "date": str(a.get("date_display") or year).strip(),
                    "image": (IIIF if free else IIIF_SMALL).format(image_id=image_id),
                    "credit": PROVIDERS["aic"] + (f" · {notice}" if notice and not free else ""), "set": "modern"})
        if len(out) >= limit:
            break
    return out


async def search_aic(client: httpx.AsyncClient, artist: str, limit: int) -> list[dict[str, Any]]:
    resp = await client.get(API, params={"q": artist, "query[term][is_public_domain]": "true", "fields": "id,title,artist_title,date_display,image_id", "limit": SEARCH_WIDTH}, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return pick(parse_search(resp.json(), artist, SEARCH_WIDTH), limit)


async def search_met(client: httpx.AsyncClient, artist: str, limit: int) -> list[dict[str, Any]]:
    resp = await client.get(MET_SEARCH, params={"q": artist, "hasImages": "true", "isPublicDomain": "true", "artistOrCulture": "true"}, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    ids = list(resp.json().get("objectIDs") or [])[:SEARCH_WIDTH * 3]
    random.shuffle(ids)  # a different handful each day, not always the same first few
    for object_id in ids[:14]:
        try:
            obj = await client.get(MET_OBJECT.format(id=int(object_id)), headers=HEADERS, timeout=20)
            obj.raise_for_status()
            work = parse_met_object(obj.json(), artist)
        except Exception:  # noqa: BLE001 - one odd record must not stop the rest
            continue
        if work:
            out.append(work)
        if len(out) >= limit:
            break
    return out


async def search_cma(client: httpx.AsyncClient, artist: str, limit: int) -> list[dict[str, Any]]:
    resp = await client.get(CMA_SEARCH, params={"artists": artist, "has_image": 1, "cc0": 1, "type": "Painting", "limit": SEARCH_WIDTH, "fields": "id,title,creators,creation_date,images"}, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return pick(parse_cma(resp.json(), artist, SEARCH_WIDTH), limit)


def _aic_modern_query(first: int, last: int | None, page: int) -> dict[str, Any]:
    years: dict[str, int] = {"gte": first} if last is None else {"gte": first, "lte": last}
    return {"limit": 100, "page": page,
            "fields": ["id", "title", "artist_title", "date_display", "date_start", "image_id", "is_public_domain", "copyright_notice", "term_titles", "subject_titles"],
            "query": {"bool": {"must": [{"terms": {"artwork_type_id": AIC_TYPES}}, {"range": {"date_start": years}}, {"exists": {"field": "image_id"}},
                                        {"term": {"has_not_been_viewed_much": False}}]}}}  # the works people actually look at, not the whole store room


async def search_aic_modern(client: httpx.AsyncClient, limit: int) -> list[dict[str, Any]]:
    """Paintings and drawings from 1900 on: two thirds from 1950 to today, the rest from 1900-1949.
    The first page of each is the museum's best known; a second page, picked at random, adds variety."""
    out: list[dict[str, Any]] = []
    recent = max(1, round(limit * 2 / 3))
    for first, last, want in ((RECENT_FROM, None, recent), (MODERN_FROM, RECENT_FROM - 1, max(1, limit - recent))):
        resp = await client.post(API, json=_aic_modern_query(first, last, 1), headers=HEADERS, timeout=20)
        resp.raise_for_status()
        raw = resp.json()
        works = parse_aic_modern(raw)
        pages = min(10, int((raw.get("pagination") or {}).get("total_pages") or 1))  # the service stops paging at 1,000 results
        if pages > 1:
            more = await client.post(API, json=_aic_modern_query(first, last, random.randint(2, pages)), headers=HEADERS, timeout=20)
            more.raise_for_status()
            works += parse_aic_modern(more.json())
        out += pick(works, want)
    return out


async def search_cma_modern(client: httpx.AsyncClient, limit: int) -> list[dict[str, Any]]:
    """Open-access paintings and drawings made after 1900, from a random place in each list."""
    out: list[dict[str, Any]] = []
    for kind in CMA_TYPES:
        params = {"has_image": 1, "cc0": 1, "type": kind, "created_after": MODERN_FROM, "fields": "id,title,creators,creation_date,images"}
        count = await client.get(CMA_SEARCH, params={**params, "limit": 1, "fields": "id"}, headers=HEADERS, timeout=20)
        count.raise_for_status()
        total = int((count.json().get("info") or {}).get("total") or 0)
        resp = await client.get(CMA_SEARCH, params={**params, "limit": SEARCH_WIDTH, "skip": random.randint(0, max(0, total - SEARCH_WIDTH))}, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        out += pick(parse_cma(resp.json(), None, SEARCH_WIDTH), max(1, -(-limit // len(CMA_TYPES))))
    return out


SEARCHERS = {"aic": search_aic, "met": search_met, "cma": search_cma}
# The Met is not here: its by-date search returns works without usable images, so it would only waste requests.
# Most of the modern set comes from Chicago, the only one of the three with art after about 1930.
MODERN_SEARCHERS = {"aic": (search_aic_modern, 0.75), "cma": (search_cma_modern, 0.25)}


def pick(works: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """A random `limit` of the works found (all of them when there are fewer)."""
    return random.sample(works, limit) if len(works) > limit else list(works)


def merge(found: list[dict[str, Any]], previous: list[dict[str, Any]], wanted_artists: list[str], chosen: list[str],
          cap: int = MAX_WORKS, new_cap: int = NEW_PER_REFRESH) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(new works to download, earlier works to keep). Earlier works stay while their artist and museum
    are still chosen; new ones are those not already held; the oldest earlier ones make room past `cap`."""
    def still_wanted(w: dict[str, Any]) -> bool:
        return w.get("set") != "modern" and str(w.get("id", "")).split("-")[0] in chosen and any(_by(a, w.get("artist") or "") for a in wanted_artists)

    old = [w for w in previous if still_wanted(w)]
    have = {w["id"] for w in old}
    new: list[dict[str, Any]] = []
    for w in found:
        if w["id"] not in have:
            have.add(w["id"])
            new.append(w)
    new = new[:new_cap]
    old.sort(key=lambda w: w.get("added") or 0, reverse=True)
    return new, old[:max(0, cap - len(new))]


def merge_modern(found: list[dict[str, Any]], previous: list[dict[str, Any]], chosen: list[str], on: bool, taken: set[str] | None = None,
                 cap: int = MODERN_MAX) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The same for the modern set: (new works to download, earlier works to keep). Switched off, both are
    empty and the set leaves the disk. Works the artists' set already holds (`taken`) are not fetched twice."""
    if not on:
        return [], []
    old = [w for w in previous if w.get("set") == "modern" and str(w.get("id", "")).split("-")[0] in chosen]
    have = {w["id"] for w in old} | set(taken or ())
    new: list[dict[str, Any]] = []
    for w in found:
        if w["id"] not in have:
            have.add(w["id"])
            new.append(w)
    new = new[:MODERN_PER_REFRESH if old else MODERN_FIRST_FILL]
    old.sort(key=lambda w: w.get("added") or 0, reverse=True)
    return new, old[:max(0, cap - len(new))]


def _save(resp_bytes: bytes, dest: Path, max_size: int) -> None:
    tmp = dest.with_suffix(".tmp")
    import io

    with Image.open(io.BytesIO(resp_bytes)) as im:
        im = im.convert("RGB")
        im.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        im.save(tmp, "JPEG", quality=88)
    tmp.replace(dest)


async def refresh(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
    """Fetch the catalogue and any missing images. Returns the catalogue (works with a local file)."""
    folder = art_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    per_artist = int((settings.cfg.get("photos") or {}).get("art_per_artist", PER_ARTIST_DEFAULT))
    max_size = int(settings.cfg["photos"].get("max_size", 1920))
    found: list[dict[str, Any]] = []
    errors: list[str] = []
    chosen = sources(settings)
    wanted = artists(settings)
    share = max(1, -(-per_artist // len(chosen)))  # each museum contributes its share of the per-artist count
    order = list(wanted)
    random.shuffle(order)  # if today's download limit is reached, different artists miss out each day
    for name in order:
        for key in chosen:
            try:
                found.extend(await SEARCHERS[key](client, name, share))
            except Exception as exc:  # noqa: BLE001 - one museum or artist failing must not stop the rest
                errors.append(f"{name} ({key}): {exc}")
    previous = [w for w in _load(settings) if (folder / str(w.get("file") or "-")).exists()]
    modern_on = modern(settings)
    modern_found: list[dict[str, Any]] = []
    if modern_on:
        had = any(w.get("set") == "modern" for w in previous)
        for key, (search, part) in MODERN_SEARCHERS.items():
            if key not in chosen:
                continue
            try:  # asks for a few more than are needed, since some will already be here
                modern_found.extend(await search(client, max(2, round((MODERN_PER_REFRESH if had else MODERN_FIRST_FILL) * part * 1.5))))
            except Exception as exc:  # noqa: BLE001 - the artists' paintings must still arrive
                errors.append(f"modern art ({key}): {exc}")
        random.shuffle(modern_found)
    classic_ids = {w["id"] for w in previous if w.get("set") != "modern"} | {w["id"] for w in found}
    new_modern, old_modern = merge_modern(modern_found, previous, chosen, modern_on, classic_ids)
    room = len(new_modern) + len(old_modern)
    kept_modern = {w["id"] for w in old_modern}
    found = [w for w in found if w["id"] not in kept_modern]  # already here as part of the modern set
    new, old = merge(found, previous, wanted, chosen, cap=MAX_WORKS - room, new_cap=max(0, NEW_PER_REFRESH - len(new_modern)))
    new, old = new_modern + new, old_modern + old
    now = time.time()
    kept: list[dict[str, Any]] = []
    for w in new:
        dest = folder / f"{w['id']}.jpg"
        if not dest.exists():
            try:
                img = await client.get(w["image"], headers=HEADERS, timeout=60)
                img.raise_for_status()
                await asyncio.to_thread(_save, img.content, dest, max_size)
                await asyncio.sleep(0.5)  # be polite to the museums' image servers
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{w['title'][:30]}: {exc}")
                continue
        kept.append({**w, "file": dest.name, "caption": caption_for(w), "added": now})
    kept += old
    files = {w["file"] for w in kept}
    for path in folder.glob("*.jpg"):  # drop paintings that left the collection (oldest, or artists no longer wanted)
        if path.name not in files and kept:
            path.unlink(missing_ok=True)
    catalog_path(settings).write_text(json.dumps({"fetched_at": time.time(), "works": kept, "errors": errors[:10]}), encoding="utf-8")
    if not kept:
        raise RuntimeError("no paintings could be fetched: " + "; ".join(errors[:3]))
    return {"count": len(kept), "works": kept, "errors": errors}


def _load(settings: Settings) -> list[dict[str, Any]]:
    """The works saved by the last refresh (older catalogues have no "added" time; they count as oldest)."""
    try:
        data = json.loads(catalog_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [w for w in (data.get("works") or []) if isinstance(w, dict) and w.get("id") and w.get("file")]


def catalog(settings: Settings) -> list[dict[str, Any]]:
    """Paintings ready to show: [{url, caption, art: True}] (empty until the first refresh)."""
    if settings.mock:
        works = [{"id": f"mock{i}", "url": f"/static/mock/painting{i}.jpg", "caption": c, "credit": cr, "art": True}
                 for i, c, cr in ((1, "Wheat Field with Cypresses — Vincent van Gogh, 1889", PROVIDERS["met"]), (2, "Water Lilies — Claude Monet, 1906", PROVIDERS["aic"]), (3, "The Great Wave — Katsushika Hokusai, 1831", PROVIDERS["cma"]))]
        if modern(settings):  # one from the modern set, with the long credit line such a work carries
            works.append({"id": "mock4", "url": "/static/mock/painting2.jpg", "caption": "Starry Night and the Astronauts — Alma Thomas, 1972", "art": True, "modern": True,
                          "credit": PROVIDERS["aic"] + " · © Estate of Alma Thomas (Courtesy of the Hart Family) / Artists Rights Society (ARS), New York"})
        return works
    path = catalog_path(settings)
    if not path.exists():
        return []
    try:
        works = json.loads(path.read_text(encoding="utf-8")).get("works") or []
    except (OSError, ValueError):
        return []
    folder = art_dir(settings)
    return [{"id": w["id"], "url": f"/art/{w['file']}", "caption": w["caption"], "credit": w.get("credit") or "Art Institute of Chicago", "art": True, **({"modern": True} if w.get("set") == "modern" else {})}
            for w in works if (folder / w["file"]).exists()]

