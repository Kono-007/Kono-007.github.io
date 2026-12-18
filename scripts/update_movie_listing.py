#!/usr/bin/env python3
"""Refresh the static movie listing and its RSS feed."""

from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "cartelera.json"
FEED_PATH = ROOT / "cartelera.xml"
CENTRAL_TICKET_URL = "https://centralticket.net/search?q=Paradiso+Cultural"
EMPIRE_URL = "https://www.alternativateatral.com/evento2936-empire-cine-2026"
MALBA_URL = "https://malba.org.ar/cine/"
LUMITON_URL = "https://lumiton.ar/agenda-presencial/"
EMPIRE_API_URL = "https://www.alternativateatral.com/get-json.php?" + urlencode(
    {
        "t": "eventos\\programacion",
        "r": "36\\2936",
        "callback": "movieListingCallback",
    }
)
SITE_URL = "https://kono-007.github.io/"
LOCAL_TZ = timezone(timedelta(hours=-3))
MONTHS_ES = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
MEDIA_NS = "http://search.yahoo.com/mrss/"

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def fetch_text(url: str, referer: str | None = None) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; KonoMovieListing/1.0; +https://kono-007.github.io/)",
    }
    if referer:
        headers["Referer"] = referer
    request = Request(
        url,
        headers=headers,
    )
    with urlopen(request, timeout=30) as response:
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"HTTP {response.status} al consultar {url}")
        return response.read().decode("utf-8", errors="replace")


def extract_balanced_object(text: str, opening: int) -> str:
    depth = 0
    in_string = False
    escaped = False
    for index in range(opening, len(text)):
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[opening : index + 1]
    raise ValueError("El objeto de evento de CentralTicket está incompleto.")


def parse_inline_object(value: str) -> dict:
    json_compatible = re.sub(
        r'([,{]\s*)([A-Za-z_$][\w$]*)(\s*:)',
        r'\1"\2"\3',
        value,
    )
    return json.loads(json_compatible)


def parse_central_ticket(html_text: str) -> list[dict]:
    listings = []
    marker = re.compile(r'venue:"Paradiso Cultural"', re.IGNORECASE)
    for match in marker.finditer(html_text):
        opening = html_text.rfind("{", 0, match.start())
        if opening < 0:
            continue
        event = parse_inline_object(extract_balanced_object(html_text, opening))
        date_parts = event.get("dateParts") or {}
        date_label = str(event.get("dateLabel") or "")
        time_match = re.search(r"(\d{1,2}):(\d{2})", date_label)
        month_name = str(date_parts.get("monthShort") or "").lower()[:3]
        month = MONTHS_ES.get(month_name)
        if not time_match or not month:
            logging.warning("No pude interpretar la fecha de CentralTicket: %s", date_label)
            continue

        start = datetime(
            int(date_parts["year"]),
            month,
            int(date_parts["day"]),
            int(time_match.group(1)),
            int(time_match.group(2)),
            tzinfo=LOCAL_TZ,
        )
        href = event.get("href") or "/"
        image = event.get("image") or ""
        listings.append(
            {
                "id": "centralticket:" + str(event.get("id") or href),
                "cinema": "C.C Cinema paradiso",
                "title": html.unescape(str(event.get("title") or "Película sin título")),
                "image": absolute_http_url(
                    html.unescape(str(image)),
                    "https://centralticket.net/",
                ),
                "source_url": absolute_http_url(str(href), "https://centralticket.net/"),
                "screenings": [
                    {
                        "start_at": start.isoformat(),
                        "label": date_label,
                    }
                ],
            }
        )
    return listings


def parse_jsonp(response_text: str):
    match = re.fullmatch(r"\s*[A-Za-z_$][\w.$]*\s*\((.*)\)\s*;?\s*", response_text, re.DOTALL)
    if not match:
        raise ValueError("Alternativa Teatral devolvió una respuesta JSONP no válida.")
    body = match.group(1).lstrip("\ufeff").strip()
    if not body:
        raise ValueError("Alternativa Teatral devolvió una cartelera JSONP vacía.")
    return json.loads(body)


def as_values(value):
    if isinstance(value, dict):
        return value.values()
    if isinstance(value, list):
        return value
    return []


def parse_datetime(value, hour_value=None):
    if not value:
        return None
    raw = str(value).strip()
    if hour_value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        time_match = re.search(r"(\d{1,2}):(\d{2})", str(hour_value))
        if not time_match:
            return None
        raw += f" {int(time_match.group(1)):02d}:{time_match.group(2)}"
    raw = raw.replace("Z", "+00:00")
    try:
        result = datetime.fromisoformat(raw)
    except ValueError:
        result = None
        for date_format in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                result = datetime.strptime(raw, date_format)
                break
            except ValueError:
                pass
        if result is None:
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=LOCAL_TZ)
    return result


def absolute_http_url(value, base_url):
    value = str(value or "").strip()
    if not value:
        return ""
    resolved = "https:" + value if value.startswith("//") else urljoin(base_url, value)
    if urlparse(resolved).scheme not in {"http", "https"}:
        raise ValueError(f"URL externa no permitida: {resolved}")
    return resolved


def normalize_poster_title(value):
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold())
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", ascii_text)


def is_missing_poster(image_url):
    path = urlparse(str(image_url or "")).path.lower()
    return not path or path.endswith("sinimagen.gif")


def search_wikimedia_poster(title, fetcher=fetch_text):
    normalized_title = normalize_poster_title(title)
    if not normalized_title:
        return None

    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"{title} film poster",
        "gsrnamespace": "6",
        "gsrlimit": "10",
        "prop": "imageinfo",
        "iiprop": "url|extmetadata",
        "iiurlwidth": "500",
    }
    request_url = "https://commons.wikimedia.org/w/api.php?" + urlencode(params)
    try:
        response_text = fetcher(request_url)
    except (URLError, TimeoutError) as error:
        logging.warning("No pude buscar un afiche libre para %s en Wikimedia Commons: %s", title, error)
        return None
    try:
        response = json.loads(response_text)
    except json.JSONDecodeError as error:
        logging.warning("Wikimedia Commons devolvió JSON inválido para %s: %s", title, error)
        return None
    if not isinstance(response, dict):
        raise ValueError("Wikimedia Commons devolvió una respuesta JSON no válida.")

    api_error = response.get("error")
    if api_error:
        logging.warning(
            "Wikimedia Commons no pudo buscar un afiche para %s: %s",
            title,
            api_error.get("info", "error desconocido"),
        )
        return None

    query = response.get("query", {})
    if not isinstance(query, dict):
        raise ValueError("Wikimedia Commons devolvió una consulta no válida.")
    pages = query.get("pages", {})
    if not isinstance(pages, dict):
        raise ValueError("Wikimedia Commons devolvió una lista de resultados no válida.")
    for page in sorted(pages.values(), key=lambda item: item.get("index", 999)):
        file_title = str(page.get("title") or "").split(":", 1)[-1]
        if normalized_title not in normalize_poster_title(file_title):
            continue
        image_info = (page.get("imageinfo") or [{}])[0]
        metadata = image_info.get("extmetadata") or {}
        license_name = strip_html((metadata.get("LicenseShortName") or {}).get("value", ""))
        license_is_free = (
            license_name.casefold() == "public domain"
            or re.fullmatch(
                r"CC(?:0(?:\s+\d+(?:\.\d+)?)?| BY(?:-SA)?(?:\s+\d+(?:\.\d+)?)?)",
                license_name,
                re.IGNORECASE,
            )
        )
        if not license_is_free:
            continue
        image_url = image_info.get("thumburl") or image_info.get("url")
        source_url = image_info.get("descriptionurl", "")
        image_host = urlparse(image_url or "").hostname
        source_host = urlparse(source_url).hostname
        if image_host not in {"upload.wikimedia.org", "thumb.wikimedia.org"}:
            continue
        if source_host != "commons.wikimedia.org":
            continue

        artist = strip_html((metadata.get("Artist") or {}).get("value", ""))
        credit_parts = [part for part in (artist, license_name) if part]
        return {
            "image": absolute_http_url(image_url, "https://commons.wikimedia.org/"),
            "source_url": absolute_http_url(source_url, "https://commons.wikimedia.org/"),
            "credit": " — ".join(credit_parts) or "Wikimedia Commons",
        }
    return None


def fill_missing_posters(movies, poster_search=search_wikimedia_poster):
    search_cache = {}
    for movie in movies:
        if not is_missing_poster(movie.get("image")):
            continue
        cache_key = normalize_poster_title(movie.get("title"))
        if cache_key not in search_cache:
            search_cache[cache_key] = poster_search(movie.get("title", ""))
        poster = search_cache[cache_key]
        if not poster:
            logging.info(
                "No encontré un afiche con licencia libre para %s.",
                movie.get("title", "Película sin título"),
            )
            continue
        movie["image"] = poster["image"]
        movie["poster_source"] = poster["source_url"]
        movie["poster_credit"] = poster["credit"]
    return movies


def html_attributes(tag_text):
    attributes = {}
    pattern = re.compile(
        r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?"""
    )
    for match in pattern.finditer(tag_text[1:-1]):
        name = match.group(1).lower()
        if name in {"div", "article", "img", "a", "h1", "h2", "h3", "h4", "h5", "h6"}:
            continue
        value = next((part for part in match.groups()[1:] if part is not None), "")
        attributes[name] = html.unescape(value)
    return attributes


def extract_html_blocks(source, tag_name, predicate):
    tag_pattern = re.compile(rf"<{tag_name}\b[^>]*>", re.IGNORECASE)
    matching_starts = [
        match
        for match in tag_pattern.finditer(source)
        if predicate(html_attributes(match.group(0)))
    ]
    all_tags = re.compile(rf"<\s*(/?)\s*{tag_name}\b[^>]*>", re.IGNORECASE)
    blocks = []
    for opening in matching_starts:
        depth = 1
        for tag in all_tags.finditer(source, opening.end()):
            if tag.group(1):
                depth -= 1
            elif not tag.group(0).rstrip().endswith("/>"):
                depth += 1
            if depth == 0:
                blocks.append(source[opening.start() : tag.end()])
                break
        else:
            raise ValueError(f"El bloque <{tag_name}> de cartelera está incompleto.")
    return blocks


def strip_html(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", value))).strip()


def first_tag_value(block, tag_name, attribute_name):
    for match in re.finditer(rf"<{tag_name}\b[^>]*>", block, re.IGNORECASE):
        attributes = html_attributes(match.group(0))
        if attributes.get(attribute_name):
            return attributes[attribute_name]
    return ""


def extract_title(block):
    match = re.search(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]\s*>", block, re.IGNORECASE | re.DOTALL)
    return strip_html(match.group(1)) if match else ""


def event_source_url(block, base_url):
    for match in re.finditer(r"<a\b[^>]*>", block, re.IGNORECASE):
        href = html_attributes(match.group(0)).get("href", "")
        if "/evento/" in href or "/evento/" in urlparse(href).path:
            return absolute_http_url(href, base_url)
    return base_url


def parse_empire(response_text: str) -> list[dict]:
    response = parse_jsonp(response_text)
    if response is None:
        return []
    spectacles = response.get("espectaculos") if isinstance(response, dict) else None
    if spectacles is None:
        raise ValueError("La respuesta de Empire no contiene la cartelera esperada.")

    listings = []
    for spectacle in as_values(spectacles):
        if not isinstance(spectacle, dict):
            continue
        categories = {
            str(category.get("descripcion") or "").strip().casefold()
            for category in as_values(spectacle.get("clasificaciones") or {})
            if isinstance(category, dict)
        }
        if "cine" not in categories:
            continue
        title = html.unescape(str(spectacle.get("titulo") or "").strip())
        if not title:
            continue
        screenings = {}
        places = spectacle.get("lugares") or {}
        for place in as_values(places):
            if not isinstance(place, dict):
                continue
            for function in as_values(place.get("funciones") or {}):
                if not isinstance(function, dict):
                    continue
                start = parse_datetime(
                    function.get("proxima_fecha") or function.get("fecha"),
                    function.get("hora"),
                )
                if start is None:
                    logging.warning("No pude interpretar un horario de Empire para %s.", title)
                    continue
                screenings[start.isoformat()] = {
                    "start_at": start.isoformat(),
                    "label": str(function.get("dia") or function.get("hora") or ""),
                }
        identifier = spectacle.get("id") or spectacle.get("codigo") or spectacle.get("url") or title
        raw_image = str(spectacle.get("imagen_ficha") or "").strip()
        if raw_image.startswith("img.alternativateatral.com/"):
            image = "https://" + raw_image
        else:
            image = absolute_http_url(
                raw_image,
                "https://static.alternativateatral.com/",
            )
        listings.append(
            {
                "id": "empire:" + str(identifier),
                "cinema": "Cine Empire",
                "title": title,
                "image": image or "https://static.alternativateatral.com/img/sinimagen.gif",
                "source_url": absolute_http_url(spectacle.get("url"), EMPIRE_URL) or EMPIRE_URL,
                "screenings": list(screenings.values()),
            }
        )
    return listings


MALBA_DATED_SCHEDULE = re.compile(
    r"\b(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)\s+"
    r"(?P<days>\d{1,2}(?:\s*(?:,|y)\s*\d{1,2})*)\s+de\s+"
    r"(?P<month>[a-záéíóú]+)(?:\s+de\s+(?P<year>\d{4}))?\s+"
    r"(?:a\s+las\s+)?(?P<hour>\d{1,2}):(?P<minute>\d{2})",
    re.IGNORECASE,
)
MALBA_RECURRING_SCHEDULE = re.compile(
    r"\b(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)"
    r"\s+a\s+las\s+\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)


def parse_malba_schedule(text, now):
    screenings = {}
    for match in MALBA_DATED_SCHEDULE.finditer(text):
        month = MONTHS_ES.get(match.group("month").lower()[:3])
        if not month:
            continue
        year = int(match.group("year") or now.year)
        days = [int(day) for day in re.findall(r"\d{1,2}", match.group("days"))]
        for day in days:
            try:
                start = datetime(
                    year,
                    month,
                    day,
                    int(match.group("hour")),
                    int(match.group("minute")),
                    tzinfo=LOCAL_TZ,
                )
            except ValueError:
                logging.warning("Fecha de MALBA no válida: %s", match.group(0))
                continue
            screenings[start.isoformat()] = {
                "start_at": start.isoformat(),
                "label": match.group(0),
            }

    note = ""
    if not screenings:
        recurring = MALBA_RECURRING_SCHEDULE.search(text)
        if recurring:
            note = recurring.group(0)
        elif re.search(r"durante todo el mes", text, re.IGNORECASE):
            note = "Durante todo el mes; el sitio no indica funciones concretas."
    return list(screenings.values()), note


def parse_malba(html_text: str, now: datetime) -> list[dict]:
    cards = extract_html_blocks(
        html_text,
        "div",
        lambda attributes: "e-loop-item" in attributes.get("class", "").split(),
    )
    listings = []
    for card in cards:
        title = extract_title(card)
        if not title:
            continue
        source_url = event_source_url(card, MALBA_URL)
        image_value = first_tag_value(card, "img", "src") or first_tag_value(
            card, "img", "data-src"
        )
        image = absolute_http_url(image_value, MALBA_URL)
        text = strip_html(card)
        screenings, schedule_note = parse_malba_schedule(text, now)
        identifier = urlparse(source_url).path.rstrip("/") or title
        listings.append(
            {
                "id": "malba:" + identifier,
                "cinema": "MALBA Cine",
                "title": title,
                "image": image,
                "source_url": source_url,
                "screenings": screenings,
                "schedule_note": schedule_note,
            }
        )
    return listings


def parse_lumiton(html_text: str) -> list[dict]:
    cards = extract_html_blocks(
        html_text,
        "article",
        lambda attributes: "data-event" in attributes
        and "tipo-cine" in attributes.get("class", "").split(),
    )
    listings = []
    for card in cards:
        title = extract_title(card)
        if not title:
            continue
        article_tag = re.search(r"<article\b[^>]*>", card, re.IGNORECASE)
        attributes = html_attributes(article_tag.group(0))
        date = attributes.get("data-date", "")
        time_text = re.search(r"\b\d{1,2}:\d{2}\s*hs?\b", strip_html(card), re.IGNORECASE)
        screening = None
        if date and time_text:
            start = parse_datetime(date, time_text.group(0))
            if start:
                screening = {
                    "start_at": start.isoformat(),
                    "label": f"{date} {time_text.group(0).replace('hs', '').strip()}",
                }
        place = attributes.get("data-locations", "")
        if place:
            try:
                locations = json.loads(place)
            except json.JSONDecodeError:
                locations = [place]
            if not isinstance(locations, list):
                locations = [locations]
            location_names = {
                "cine-york": "Cine York",
                "centro-cultural-munro": "Centro Cultural Munro",
            }
            place = ", ".join(
                location_names.get(
                    str(location).strip().lower(),
                    str(location).replace("-", " ").title(),
                )
                for location in locations
                if location
            )
        if not place:
            place_match = re.search(
                r'class=["\'][^"\']*\bfont-semibold\b[^"\']*["\'][^>]*>(.*?)</span>',
                card,
                re.IGNORECASE | re.DOTALL,
            )
            if place_match:
                place = strip_html(place_match.group(1))
        source_url = event_source_url(card, LUMITON_URL)
        identifier = urlparse(source_url).path.rstrip("/") or title
        listings.append(
            {
                "id": "lumiton:" + identifier,
                "cinema": "Lumiton" + (" - " + place if place else ""),
                "title": title,
                "image": absolute_http_url(
                    first_tag_value(card, "img", "src")
                    or first_tag_value(card, "img", "data-src"),
                    LUMITON_URL,
                ),
                "source_url": source_url,
                "screenings": [screening] if screening else [],
            }
        )
    return listings


def parse_stored_time(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.tzinfo else result.replace(tzinfo=LOCAL_TZ)


def merge_listings(previous, scraped, now):
    by_id = {}
    for listings, is_current_source in ((previous, False), (scraped, True)):
        for listing in listings:
            if not isinstance(listing, dict) or not listing.get("id"):
                continue
            record = by_id.setdefault(
                listing["id"],
                {
                    "id": listing["id"],
                    "cinema": listing.get("cinema", ""),
                    "title": listing.get("title", ""),
                    "image": listing.get("image", ""),
                    "source_url": listing.get("source_url", ""),
                    "poster_source": listing.get("poster_source", ""),
                    "poster_credit": listing.get("poster_credit", ""),
                    "schedule_note": listing.get("schedule_note", ""),
                    "screenings": {},
                    "has_scheduled_functions": False,
                    "seen_in_current_source": False,
                    "published_at": "",
                },
            )
            if is_current_source:
                record["seen_in_current_source"] = True
            if listing.get("screenings"):
                record["has_scheduled_functions"] = True
            if listing.get("published_at"):
                record["published_at"] = listing["published_at"]
            for field in ("cinema", "title", "source_url"):
                if listing.get(field):
                    record[field] = listing[field]
            image = listing.get("image")
            if image and not is_missing_poster(image):
                if image != record["image"]:
                    record["poster_source"] = ""
                    record["poster_credit"] = ""
                record["image"] = image
            elif image and is_missing_poster(record["image"]):
                record["image"] = image
            for field in ("poster_source", "poster_credit"):
                if listing.get(field):
                    record[field] = listing[field]
            if "schedule_note" in listing:
                record["schedule_note"] = listing["schedule_note"]
            for screening in listing.get("screenings", []):
                start_at = screening.get("start_at")
                parsed_start = parse_stored_time(start_at)
                if parsed_start is None or parsed_start <= now:
                    continue
                record["screenings"][start_at] = {
                    "start_at": start_at,
                    "label": screening.get("label", ""),
                    "published_at": screening.get("published_at") or now.isoformat(),
                }

    merged = []
    for record in by_id.values():
        screenings = sorted(record["screenings"].values(), key=lambda item: item["start_at"])
        if not screenings and (
            not record["seen_in_current_source"]
            or (record["has_scheduled_functions"] and not record["schedule_note"])
        ):
            continue
        listing = {
            field: record[field]
            for field in (
                "id",
                "cinema",
                "title",
                "image",
                "source_url",
                "poster_source",
                "poster_credit",
            )
        }
        listing["screenings"] = screenings
        listing["schedule_note"] = record["schedule_note"]
        if not screenings:
            listing["published_at"] = record["published_at"] or now.isoformat()
        merged.append(listing)

    def sort_key(listing):
        first_screening = listing["screenings"][0]["start_at"] if listing["screenings"] else "9999"
        return first_screening, listing["cinema"].casefold(), listing["title"].casefold()

    return sorted(merged, key=sort_key)


def rss_document(movies, updated_at):
    ET.register_namespace("content", CONTENT_NS)
    ET.register_namespace("media", MEDIA_NS)
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Cartelera de cine"
    ET.SubElement(channel, "link").text = SITE_URL + "movie-folder.html"
    ET.SubElement(channel, "description").text = (
        "Próximas funciones de C.C Cinema paradiso, Cine Empire, MALBA y Lumiton."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = updated_at.strftime("%a, %d %b %Y %H:%M:%S GMT")

    items = []
    for movie in movies:
        if movie["screenings"]:
            items.extend(
                (screening["start_at"], movie, screening)
                for screening in movie["screenings"]
            )
        else:
            items.append(("9999", movie, None))
    for _, movie, screening in sorted(items, key=lambda item: (item[0], item[1]["title"].casefold())):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = f'{movie["title"]} — {movie["cinema"]}'
        ET.SubElement(item, "link").text = movie["source_url"]
        start_at = screening["start_at"] if screening else None
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = (
            movie["id"] + ":" + (start_at or "horarios-pendientes")
        )
        published_value = (
            screening.get("published_at") if screening else movie.get("published_at")
        )
        published = parse_stored_time(published_value) or updated_at
        ET.SubElement(item, "pubDate").text = published.astimezone(timezone.utc).strftime(
            "%a, %d %b %Y %H:%M:%S GMT"
        )
        showtime = parse_stored_time(start_at) if start_at else None
        readable_showtime = showtime.astimezone(LOCAL_TZ).strftime("%d/%m/%Y %H:%M") if showtime else ""
        status = readable_showtime or movie.get("schedule_note") or "Horarios aún no publicados"
        description = f'{movie["cinema"]} — {status}'
        ET.SubElement(item, "description").text = description
        if movie.get("image"):
            ET.SubElement(
                item,
                f"{{{MEDIA_NS}}}content",
                {"url": movie["image"], "medium": "image"},
            )
            content = ET.SubElement(item, f"{{{CONTENT_NS}}}encoded")
            content.text = (
                f'<p><strong>{html.escape(movie["cinema"])}</strong></p>'
                f'<p><img src="{html.escape(movie["image"], quote=True)}" '
                f'alt="{html.escape(movie["title"], quote=True)}"></p>'
                f'<p>{html.escape(status)}</p>'
            )
            if movie.get("poster_source"):
                content.text += (
                    f'<p>{html.escape(movie.get("poster_credit", ""))} — '
                    f'<a href="{html.escape(movie["poster_source"], quote=True)}">'
                    "Fuente del afiche</a></p>"
                )
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def read_previous():
    if not DATA_PATH.exists():
        return []
    try:
        value = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"No se pudo leer {DATA_PATH}: {error}") from error
    movies = value.get("movies")
    if not isinstance(movies, list):
        raise ValueError("El archivo de cartelera existente no tiene una lista de películas.")
    return movies


def write_atomic(path: Path, content: str | bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    if isinstance(content, bytes):
        temporary.write_bytes(content)
    else:
        temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def main():
    central_html = fetch_text(CENTRAL_TICKET_URL)
    empire_response = fetch_text(EMPIRE_API_URL, referer=EMPIRE_URL)
    malba_html = fetch_text(MALBA_URL)
    lumiton_html = fetch_text(LUMITON_URL)
    central = parse_central_ticket(central_html)
    empire = parse_empire(empire_response)
    now = datetime.now(LOCAL_TZ)
    malba = parse_malba(malba_html, now)
    lumiton = parse_lumiton(lumiton_html)
    if not central:
        logging.warning("CentralTicket no devolvió eventos del Cinema Paradiso.")
    if not empire:
        logging.warning("Empire no devolvió películas con funciones cargadas.")
    if not malba:
        logging.warning("MALBA no devolvió películas en cartelera.")
    if not lumiton:
        logging.warning("Lumiton no devolvió funciones de cine.")

    merge_now = datetime.now(LOCAL_TZ)
    movies = merge_listings(read_previous(), central + empire + malba + lumiton, merge_now)
    fill_missing_posters(movies)
    if not any(movie["cinema"] == "Cine Empire" for movie in movies):
        logging.warning("Empire no tiene funciones futuras; las fechas vencidas se quitaron de la cartelera.")
    updated_at = datetime.now(timezone.utc).replace(microsecond=0)
    data = {
        "updated_at": updated_at.isoformat(),
        "movies": movies,
    }
    write_atomic(DATA_PATH, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    write_atomic(FEED_PATH, rss_document(movies, updated_at))
    logging.info("Cartelera actualizada: %d películas, %d funciones.", len(movies), sum(len(movie["screenings"]) for movie in movies))


if __name__ == "__main__":
    main()
