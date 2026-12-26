"""Live web search (DuckDuckGo) and weather (OpenWeatherMap or keyless Open-Meteo)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from config.settings import SettingsManager, settings_manager

WMO_WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}


def _clean_ddg_url(href: str) -> str:
    if not href:
        return ""
    if "uddg=" in href:
        qs = parse_qs(urlparse(href).query)
        if qs.get("uddg"):
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return "https:" + href
    return href


async def web_search(
    query: str,
    max_results: int = 6,
    settings: SettingsManager = settings_manager,
) -> Dict[str, Any]:
    if not settings.get("permissions", "allow_web_search", True):
        return {"error": "Web search is disabled in Settings → Permissions."}
    q = (query or "").strip()
    if not q:
        return {"error": "Search query cannot be empty."}

    results: List[Dict[str, str]] = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 16; Mobile) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
        )
    }

    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
            resp = await client.post("https://html.duckduckgo.com/html/", data={"q": q})
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "lxml")
                for block in soup.select(".result")[: max(1, min(12, max_results))]:
                    a = block.select_one(".result__a")
                    snip = block.select_one(".result__snippet")
                    if not a:
                        continue
                    url = _clean_ddg_url(a.get("href", ""))
                    if url.startswith(("http://", "https://")):
                        results.append({
                            "title": a.get_text(" ", strip=True),
                            "url": url,
                            "snippet": snip.get_text(" ", strip=True) if snip else "",
                        })
            if not results:
                ia = await client.get(
                    "https://api.duckduckgo.com/",
                    params={"q": q, "format": "json", "no_html": "1", "skip_disambig": "1"},
                )
                if ia.status_code == 200:
                    data = ia.json()
                    if data.get("AbstractText"):
                        results.append({
                            "title": data.get("Heading") or q,
                            "url": data.get("AbstractURL") or "",
                            "snippet": data["AbstractText"],
                        })
                    for rel in data.get("RelatedTopics", [])[:max_results]:
                        if isinstance(rel, dict) and rel.get("Text"):
                            results.append({
                                "title": rel["Text"][:70],
                                "url": rel.get("FirstURL", ""),
                                "snippet": rel["Text"],
                            })
        return {"query": q, "results": results, "source": "duckduckgo"}
    except Exception as exc:
        return {"error": f"Web search failed (check internet connectivity): {exc}", "query": q, "results": []}


async def get_weather(
    city: str = "",
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    settings: SettingsManager = settings_manager,
) -> Dict[str, Any]:
    target_city = (city or settings.get("automation", "default_city", "Mumbai")).strip()
    owm_key = settings.get_secret("OPENWEATHER_API_KEY")

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            # Prefer OpenWeatherMap if user explicitly configured key
            if owm_key:
                params: Dict[str, Any] = {"appid": owm_key, "units": "metric"}
                if latitude is not None and longitude is not None:
                    params["lat"] = latitude
                    params["lon"] = longitude
                else:
                    params["q"] = target_city
                resp = await client.get("https://api.openweathermap.org/data/2.5/weather", params=params)
                if resp.status_code == 200:
                    d = resp.json()
                    return {
                        "location": f"{d.get('name', target_city)}, {d.get('sys', {}).get('country', '')}".strip(", "),
                        "condition": d.get("weather", [{}])[0].get("description", "Unknown").title(),
                        "temperature_c": round(d.get("main", {}).get("temp", 0), 1),
                        "feels_like_c": round(d.get("main", {}).get("feels_like", 0), 1),
                        "humidity": d.get("main", {}).get("humidity"),
                        "wind_kmh": round(float(d.get("wind", {}).get("speed", 0)) * 3.6, 1),
                        "source": "OpenWeatherMap",
                    }

            # Free, keyless Open-Meteo fallback
            lat = latitude if latitude is not None else float(settings.get("automation", "default_latitude", 19.0760))
            lon = longitude if longitude is not None else float(settings.get("automation", "default_longitude", 72.8777))
            loc_label = target_city
            if city and (latitude is None or longitude is None):
                geo = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": target_city, "count": 1, "language": "en"},
                )
                if geo.status_code == 200:
                    matches = geo.json().get("results") or []
                    if matches:
                        top = matches[0]
                        lat = float(top["latitude"])
                        lon = float(top["longitude"])
                        loc_label = f"{top.get('name', target_city)}, {top.get('country_code', '')}".strip(", ")

            w = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                    "timezone": "auto",
                },
            )
            if w.status_code != 200:
                return {"error": f"Weather service returned HTTP {w.status_code}."}
            cur = w.json().get("current", {})
            code = int(cur.get("weather_code", 0))
            return {
                "location": loc_label,
                "condition": WMO_WEATHER_CODES.get(code, f"Code {code}"),
                "temperature_c": cur.get("temperature_2m"),
                "feels_like_c": cur.get("apparent_temperature"),
                "humidity": cur.get("relative_humidity_2m"),
                "wind_kmh": cur.get("wind_speed_10m"),
                "source": "Open-Meteo (no API key required)",
            }
    except Exception as exc:
        return {"error": f"Weather unavailable (offline or unreachable): {exc}"}


def validate_http_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not re.match(r"^https?://", cleaned, re.I):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    return cleaned
