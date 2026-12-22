"""Optional read-only search against xBloom's public community recipe hub (`collective-api.xbloom.com`).

Uses ``xbloom.community.XBloomCommunityClient`` without requiring any user login.
Network failures never block local validation or BLE brewing.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import ErrorCode, ExitCode, XBarError


async def search_community_recipes(
    query: str,
    *,
    lang: str = "zh",
    source: str | None = None,  # "official" | "community"
    sort: str = "likes",
    limit: int = 8,
) -> list[dict[str, Any]]:
    try:
        import aiohttp  # type: ignore[import-not-found]
        from xbloom.community import XBloomCommunityClient
    except ImportError as exc:
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            "Community hub search requires the optional 'community' dependency (`aiohttp`).",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            hint="Install via `pip install -e '.[community]'`.",
        ) from exc

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            client = XBloomCommunityClient(http, language=lang)
            kwargs: dict[str, Any] = {
                "keyword": query,
                "machines": ["J15"],
                "sort": sort,
                "page_size": max(1, min(limit, 20)),
            }
            if source in ("official", "community"):
                kwargs["source"] = source
            page = await client.search(**kwargs)
            results: list[dict[str, Any]] = []
            for item in page.recipes[:limit]:
                results.append(
                    {
                        "id": getattr(item, "table_id", None) or getattr(item, "id", None),
                        "name": getattr(item, "name", ""),
                        "author": getattr(item, "author", None),
                        "roaster": getattr(item, "roaster", None),
                        "origin": getattr(item, "origin", None),
                        "process": getattr(item, "process", None),
                        "roast": getattr(item, "roast", None),
                        "likes": getattr(item, "likes", None),
                        "share_url": getattr(item, "share_url", None),
                    }
                )
            return results
    except XBarError:
        raise
    except Exception as exc:
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            f"xBloom community recipe hub request failed: {exc}",
            exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            hint="Use local knowledge archetypes (`xbar kb archetypes`) when offline.",
            retryable=True,
        ) from exc
