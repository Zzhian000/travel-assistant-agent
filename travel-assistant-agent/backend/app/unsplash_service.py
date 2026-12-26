from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import Settings


class UnsplashError(RuntimeError):
    """Raised when a configured Unsplash lookup cannot return a safe photo."""


@dataclass(slots=True)
class UnsplashPhoto:
    url: str
    thumb_url: str
    description: str
    photographer: str
    source_url: str

    def to_dict(self) -> dict[str, str]:
        return {
            "image_url": self.url,
            "image_thumb_url": self.thumb_url,
            "image_description": self.description,
            "image_credit": self.photographer,
            "image_source_url": self.source_url,
        }


class UnsplashService:
    """Small server-side adapter for the Unsplash photo search endpoint."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.unsplash_base_url.rstrip("/")
        self.access_key = (
            settings.unsplash_access_key.get_secret_value()
            if settings.unsplash_access_key is not None
            else ""
        )
        self.timeout = float(settings.unsplash_timeout_seconds)

    @property
    def enabled(self) -> bool:
        return bool(self.access_key) and self.settings.app_mode == "live"

    def search_photos(self, query: str, per_page: int = 1) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        cleaned = query.strip()
        if not cleaned:
            return []
        try:
            response = httpx.get(
                f"{self.base_url}/search/photos",
                params={
                    "query": cleaned,
                    "per_page": max(1, min(int(per_page), 10)),
                    "client_id": self.access_key,
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001 - never expose provider URLs or client_id
            raise UnsplashError("unsplash_request_failed") from exc
        if not isinstance(payload, dict):
            raise UnsplashError("unsplash_payload_invalid")
        results = payload.get("results")
        if not isinstance(results, list):
            raise UnsplashError("unsplash_results_invalid")
        photos: list[dict[str, Any]] = []
        for item in results[:10]:
            if not isinstance(item, dict):
                continue
            urls = item.get("urls")
            user = item.get("user")
            links = item.get("links")
            if not isinstance(urls, dict) or not isinstance(user, dict):
                continue
            regular = str(urls.get("regular") or "").strip()
            thumb = str(urls.get("small") or urls.get("thumb") or regular).strip()
            if not regular.startswith(("https://", "http://")) or not regular:
                continue
            photographer = str(user.get("name") or "Unsplash 摄影师").strip()
            username = str(user.get("username") or "").strip()
            profile_url = str(user.get("links", {}).get("html") or "").strip()
            if not profile_url and username:
                profile_url = f"https://unsplash.com/@{username}"
            if profile_url:
                separator = "&" if "?" in profile_url else "?"
                profile_url = (
                    profile_url
                    + separator
                    + urlencode(
                        {
                            "utm_source": "travel_assistant_agent",
                            "utm_medium": "referral",
                            "utm_content": str(item.get("id") or ""),
                        }
                    )
                )
            photo_page = str(links.get("html") or "").strip() if isinstance(links, dict) else ""
            if photo_page:
                photo_page += (
                    "&" if "?" in photo_page else "?"
                ) + "utm_source=travel_assistant_agent&utm_medium=referral"
            else:
                photo_page = profile_url
            photos.append(
                UnsplashPhoto(
                    url=regular,
                    thumb_url=thumb,
                    description=str(
                        item.get("description") or item.get("alt_description") or cleaned
                    ),
                    photographer=photographer,
                    source_url=profile_url or photo_page,
                ).to_dict()
            )
        return photos

    def get_photo(self, query: str) -> dict[str, Any] | None:
        photos = self.search_photos(query, per_page=1)
        return photos[0] if photos else None
