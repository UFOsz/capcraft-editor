"""Biblioteca de música y efectos de sonido (Openverse: Creative Commons de Jamendo, Freesound y Wikimedia).

Solo se muestran obras con licencia que permite USO COMERCIAL (license_type=commercial):
CC0, dominio público, CC BY y CC BY-SA. Las que exigen atribución guardan el texto de créditos.
Las descargas se hacen por ID desde la API oficial (nunca desde una URL enviada por la interfaz),
con tamaño máximo y solo por HTTPS.
"""
from __future__ import annotations

import json
import re
import ssl
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.openverse.org/v1/audio/"
UA = "CapcraftEditor/0.5 (+https://github.com/UFOsz/capcraft-editor)"
MAX_BYTES = 60 * 1024 * 1024
ID_RE = re.compile(r"^[0-9a-fA-F-]{32,36}$")
ALLOWED_LICENSES = {"cc0", "pdm", "by", "by-sa"}  # sin NC (no comercial) ni ND (sin modificaciones)
LICENSE_PARAM = "cc0,pdm,by,by-sa"
EXTS = {"mp3", "ogg", "wav", "flac", "m4a", "opus", "aac"}

# (id, nombre, búsquedas en orden de preferencia, tipo). Si una búsqueda trae pocas pistas se suman las siguientes.
GENRES = [
    ("tendencias", "🔥 Tendencias", ["upbeat", "energetic pop", "happy"], "music"),
    ("phonk", "Phonk", ["phonk", "drift", "dark trap", "trap bass"], "music"),
    ("funk_br", "Funk brasileño / Montagem", ["baile funk", "funk brasileiro", "montagem", "brazilian funk", "funk carioca", "brazilian phonk"], "music"),
    ("slowed", "Slowed + Reverb", ["slowed reverb", "slowed", "dreamy", "chillwave"], "music"),
    ("reggaeton", "Reggaetón", ["reggaeton", "dembow", "moombahton", "latin urban"], "music"),
    ("latina", "Latina", ["latin", "cumbia", "salsa", "bossa nova"], "music"),
    ("pop", "Pop", ["pop", "indie pop"], "music"),
    ("electronica", "Electrónica", ["electronic", "synthwave"], "music"),
    ("edm", "EDM / Dance", ["edm", "dance", "house"], "music"),
    ("hiphop", "Hip hop", ["hip hop", "rap beat", "boom bap"], "music"),
    ("trap", "Trap", ["trap", "trap beat"], "music"),
    ("rock", "Rock", ["rock", "punk rock"], "music"),
    ("lofi", "Lo-fi", ["lofi", "chillhop", "lo-fi"], "music"),
    ("vlog", "Vlog", ["vlog", "travel", "upbeat acoustic"], "music"),
    ("alegre", "Alegre", ["happy", "cheerful"], "music"),
    ("relajante", "Relajante", ["relaxing", "chill", "calm"], "music"),
    ("cinematica", "Cinemática", ["cinematic", "soundtrack", "trailer"], "music"),
    ("epica", "Épica", ["epic", "orchestral"], "music"),
    ("corporativa", "Corporativa / Anuncios", ["corporate", "motivational", "business"], "music"),
    ("acustica", "Acústica", ["acoustic guitar", "acoustic"], "music"),
    ("jazz", "Jazz", ["jazz", "swing"], "music"),
    ("funk", "Funk", ["funk", "disco"], "music"),
    ("clasica", "Clásica", ["classical piano", "classical", "piano"], "music"),
    ("romantica", "Romántica", ["romantic", "love"], "music"),
    ("suspenso", "Suspenso", ["suspense", "tension", "dark ambient"], "music"),
    ("entrenamiento", "Entrenamiento", ["workout", "sport", "energetic"], "music"),
    ("infantil", "Infantil", ["children", "kids"], "music"),
    ("navidad", "Navidad", ["christmas"], "music"),
    ("ambiente", "Ambiente", ["ambient"], "music"),
]
SFX = [
    ("sfx_whoosh", "Whoosh / transición", ["whoosh", "swoosh"], "sfx"),
    ("sfx_pop", "Pop / burbuja", ["pop bubble", "pop"], "sfx"),
    ("sfx_click", "Clic / interfaz", ["click", "button click"], "sfx"),
    ("sfx_notif", "Notificación", ["notification", "alert"], "sfx"),
    ("sfx_aplausos", "Aplausos", ["applause"], "sfx"),
    ("sfx_risas", "Risas", ["laugh", "laughter"], "sfx"),
    ("sfx_caja", "Caja registradora / dinero", ["cash register", "coins"], "sfx"),
    ("sfx_impacto", "Impacto / golpe", ["impact", "hit"], "sfx"),
    ("sfx_explosion", "Explosión", ["explosion"], "sfx"),
    ("sfx_tambores", "Redoble", ["drum roll"], "sfx"),
    ("sfx_ding", "Ding / campana", ["ding", "bell"], "sfx"),
    ("sfx_glitch", "Glitch", ["glitch"], "sfx"),
]
ALL = {g[0]: g for g in GENRES + SFX}

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()
_ctx = ssl.create_default_context()


class MusicError(Exception):
    pass


def _get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx) as r:
            return json.loads(r.read(5 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise MusicError("Openverse limitó las búsquedas por un rato (demasiadas seguidas). Intenta en unos minutos.")
        raise MusicError(f"Openverse respondió {e.code}")
    except urllib.error.URLError as e:
        raise MusicError(f"Sin conexión con la biblioteca de música ({e.reason}).")


def _clean(s, n=200) -> str:
    return re.sub(r"[\x00-\x1f]", " ", str(s or ""))[:n].strip()


def _norm(r: dict) -> dict | None:
    lic = str(r.get("license") or "").lower()
    if lic not in ALLOWED_LICENSES or not ID_RE.match(str(r.get("id", ""))):
        return None
    dur = r.get("duration") or 0
    try:
        dur = float(dur) / 1000.0
    except (TypeError, ValueError):
        dur = 0
    title = _clean(r.get("title"), 120) or "Sin título"
    creator = _clean(r.get("creator"), 80) or "Desconocido"
    lic_name = "CC0" if lic == "cc0" else "Dominio público" if lic == "pdm" else f"CC {lic.upper()} {r.get('license_version') or ''}".strip()
    credit = _clean(r.get("attribution"), 400) or f'"{title}" de {creator}, licencia {lic_name}.'
    return {
        "id": str(r["id"]), "title": title, "creator": creator, "duration": round(dur, 1),
        "license": lic, "license_name": lic_name, "attribution_required": lic not in ("cc0", "pdm"),
        "credit": credit, "license_url": _clean(r.get("license_url"), 300),
        "landing": _clean(r.get("foreign_landing_url"), 300), "source": _clean(r.get("source") or r.get("provider"), 40),
        "filetype": _clean(r.get("filetype"), 8).lower(),
    }


def _query(query: str, kind: str, page: int) -> tuple[list, bool]:
    params = {"q": query, "license": LICENSE_PARAM, "page_size": 20, "page": page, "mature": "false"}
    if kind == "music":
        params["category"] = "music"
    else:  # los efectos de Freesound no traen categoría en Openverse
        params["source"] = "freesound"
    url = API + "?" + urllib.parse.urlencode(params)
    with _lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < 6 * 3600:
            return hit[1]
    last = None
    for attempt in range(2):  # Openverse a veces responde 500 de forma intermitente
        try:
            data = _get_json(url)
            break
        except MusicError as e:
            last = e
            if "limitó" in str(e):
                raise
            time.sleep(1.0)
    else:
        raise last
    items = [x for x in (_norm(r) for r in data.get("results", [])) if x]
    if kind == "sfx":
        items = [x for x in items if 0 < x["duration"] <= 60] or items
    out = (items, page < int(data.get("page_count") or 1))
    with _lock:
        _cache[url] = (time.time(), out)
        if len(_cache) > 400:
            _cache.pop(next(iter(_cache)))
    return out


def search(genre: str | None, q: str | None, page: int = 1) -> dict:
    page = max(1, min(int(page or 1), 20))
    g = ALL.get(genre or "tendencias") or ALL["tendencias"]
    kind = g[3]
    queries = [_clean(q, 80)] if q else list(g[2])
    if page > 1:  # "cargar más": continúa con la búsqueda principal
        items, more = _query(queries[0], kind, page)
        return {"items": items, "page": page, "has_more": more}
    seen, items, more, errors = set(), [], False, []
    for i, query in enumerate(queries):
        try:
            got, m = _query(query, kind, 1)
        except MusicError as e:
            errors.append(str(e))
            continue
        if i == 0:
            more = m
        for x in got:
            if x["id"] not in seen:
                seen.add(x["id"]); items.append(x)
        if len(items) >= 15:
            break
    if not items and errors:
        raise MusicError(errors[0])
    return {"items": items[:40], "page": 1, "has_more": more}


def fetch(track_id: str, folder: Path) -> dict:
    """Descarga (o reutiliza) la pista por su ID oficial. Devuelve ruta local + metadatos."""
    if not ID_RE.match(track_id or ""):
        raise MusicError("ID de pista inválido")
    folder.mkdir(parents=True, exist_ok=True)
    meta_path = folder / f"{track_id}.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if Path(meta.get("path", "")).is_file():
            return meta
    info = _get_json(API + urllib.parse.quote(track_id) + "/")
    item = _norm(info)
    if not item:
        raise MusicError("Esta pista no tiene una licencia que permita uso comercial.")
    src = str(info.get("url") or "")
    if not src.lower().startswith("https://"):
        raise MusicError("La pista no tiene una descarga segura (HTTPS).")
    ext = item["filetype"] if item["filetype"] in EXTS else (Path(urllib.parse.urlparse(src).path).suffix.lstrip(".").lower() or "mp3")
    if ext not in EXTS:
        ext = "mp3"
    dest = folder / f"{track_id}.{ext}"
    tmp = dest.with_suffix(".part")
    req = urllib.request.Request(src, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=40, context=_ctx) as r, open(tmp, "wb") as f:
            if not r.geturl().lower().startswith("https://"):
                raise MusicError("La descarga fue redirigida a un sitio no seguro.")
            total = 0
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    raise MusicError("El archivo es demasiado grande.")
                f.write(chunk)
        tmp.replace(dest)
    except urllib.error.URLError as e:
        tmp.unlink(missing_ok=True)
        raise MusicError(f"No se pudo descargar la pista ({getattr(e, 'reason', e)}).")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    meta = {**item, "path": str(dest)}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def genres() -> dict:  # noqa: D103
    return {"music": [{"id": g[0], "name": g[1]} for g in GENRES], "sfx": [{"id": g[0], "name": g[1]} for g in SFX]}
