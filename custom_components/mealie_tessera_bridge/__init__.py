"""Mealie Tessera Bridge integration using Home Assistant service responses.

Tessera talks to Home Assistant through its native command channel.  No
additional HTTP endpoint, bridge token, IP address or network permission is
needed by the Tessera plugin.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, time
from fractions import Fraction
import math
import json
import re
import logging
from time import monotonic
from typing import Any

from aiomealie import MealieConnectionError, MealieNotFoundError
from homeassistant.const import Platform
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_MEALIE_ENTRY,
    DOMAIN,
    PAGE_SIZE,
    SERVICE_GET_CATEGORIES,
    SERVICE_GET_RECIPE,
    SERVICE_GET_RECIPES,
    SERVICE_START_ALEXA_TIMER,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = (Platform.SWITCH,)


def _plain(value: Any) -> Any:
    """Convert Mealie models and values into plain JSON-compatible data."""
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(by_alias=True))
    if hasattr(value, "dict"):
        try:
            return _plain(value.dict(by_alias=True))
        except TypeError:
            return _plain(value.dict())
    if hasattr(value, "value"):
        return _plain(value.value)
    return value


def _get(mapping: dict[str, Any], *names: str, default: Any = None) -> Any:
    """Read the first available alias from a Mealie response."""
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def _text(value: Any) -> str:
    """Return a displayable string from a Mealie field."""
    if isinstance(value, dict):
        value = _get(value, "display", "text", "name", default="")
    return str(value or "").strip()


def _duration_seconds(mapping: dict[str, Any], *names: str) -> int:
    """Read a duration in seconds, accepting Mealie's numeric and ISO-8601 forms."""
    value = _get(mapping, *names)
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    raw = str(value).strip()
    if not raw:
        return 0
    try:
        return max(0, int(float(raw)))
    except ValueError:
        pass
    # Mealie commonly serializes durations as ISO-8601, e.g. PT45M or P2DT3H.
    match = re.fullmatch(
        r"P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?"
        r"(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?",
        raw,
        flags=re.IGNORECASE,
    )
    if match:
        days, hours, minutes, seconds = (float(part or 0) for part in match.groups())
        return max(0, int(days * 86400 + hours * 3600 + minutes * 60 + seconds))
    clock = re.fullmatch(r"(\d+):(\d{2}):(\d{2})", raw)
    if clock:
        hours, minutes, seconds = (int(part) for part in clock.groups())
        return hours * 3600 + minutes * 60 + seconds
    return 0


def _instruction_duration_seconds(entry: Any, text: str) -> int:
    """Read a structured Mealie step duration, then fall back to its text."""
    if isinstance(entry, dict):
        seconds = _duration_seconds(
            entry, "duration_seconds", "durationSeconds", "duration"
        )
        if seconds > 0:
            return seconds

    # Use the first explicit duration in the step. Decimal comma notation is
    # accepted for German recipes (e.g. 1,5 Stunden).
    match = re.search(
        r"(?<![\w])(?P<amount>\d+(?:[.,]\d+)?)\s*"
        r"(?P<unit>sekunden?|sek\.?|secs?|seconds?|s|minuten?|min\.?|mins?|minutes?|"
        r"stunden?|std\.?|hrs?|hours?|h)(?![\w])",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return 0
    amount = float(match.group("amount").replace(",", "."))
    unit = match.group("unit").casefold()
    if unit.startswith(("sek", "sec")) or unit == "s":
        multiplier = 1
    elif unit.startswith(("min",)) or unit in {"m"}:
        multiplier = 60
    else:
        multiplier = 3600
    return max(0, int(round(amount * multiplier)))


def _prep_seconds(item: dict[str, Any]) -> int:
    """Extract Mealie preparation time, with fallback for ISO duration fields."""
    return _duration_seconds(
        item, "prepTimeSeconds", "prep_time_seconds", "prepTime", "prep_time"
    )




def _format_quantity(value: float, fraction: bool = True) -> str:
    """Format a scaled quantity as a readable fraction or compact decimal."""
    rounded = round(value, 3)
    if fraction:
        exact = Fraction(rounded).limit_denominator(32)
        if abs(float(exact) - rounded) < 0.005:
            whole, numerator = divmod(exact.numerator, exact.denominator)
            if numerator == 0:
                return str(whole)
            fraction_text = f"{numerator}/{exact.denominator}"
            return f"{whole} {fraction_text}" if whole else fraction_text
    return f"{rounded:.3f}".rstrip("0").rstrip(".")


def _ingredient_display(entry: Any, factor: float) -> str:
    """Return one ingredient line, scaling only a structured numeric quantity."""
    if not isinstance(entry, dict):
        return _text(entry)

    quantity = _get(entry, "quantity")
    try:
        original_quantity = float(quantity)
    except (TypeError, ValueError):
        return _text(entry) or _text(_get(entry, "originalText", "original_text"))

    if not math.isfinite(original_quantity) or original_quantity <= 0 or factor <= 0:
        return _text(entry) or _text(_get(entry, "originalText", "original_text"))
    if abs(factor - 1.0) < 0.0001:
        return _text(entry) or _text(_get(entry, "originalText", "original_text"))

    scaled_quantity = round(original_quantity * factor, 3)
    unit = _get(entry, "unit")
    food = _get(entry, "food")
    note = _text(_get(entry, "note"))
    if not unit and not food:
        return _text(entry) or _text(_get(entry, "originalText", "original_text"))

    unit_name = ""
    if isinstance(unit, dict):
        use_abbreviation = bool(_get(unit, "useAbbreviation", "use_abbreviation", default=False))
        if use_abbreviation:
            if scaled_quantity > 1:
                unit_name = _text(_get(unit, "pluralAbbreviation", "plural_abbreviation"))
            if not unit_name:
                unit_name = _text(_get(unit, "abbreviation"))
        if not unit_name:
            if scaled_quantity > 1:
                unit_name = _text(_get(unit, "pluralName", "plural_name"))
            if not unit_name:
                unit_name = _text(_get(unit, "name"))
    elif isinstance(unit, str):
        unit_name = unit.strip()

    food_name = ""
    if isinstance(food, dict):
        if scaled_quantity > 1 and not unit_name:
            food_name = _text(_get(food, "pluralName", "plural_name"))
        if not food_name:
            food_name = _text(_get(food, "name"))
    elif isinstance(food, str):
        food_name = food.strip()

    use_fraction = bool(_get(unit, "fraction", default=True)) if isinstance(unit, dict) else True
    parts = [_format_quantity(scaled_quantity, use_fraction)]
    if unit_name:
        parts.append(unit_name)
    if food_name:
        parts.append(food_name)
    if note:
        parts.append(note)

    # Keep an original free-text ingredient intact if Mealie supplied no usable parsed fields.
    if len(parts) == 1 and not unit_name and not food_name and not note:
        return _text(entry) or _text(_get(entry, "originalText", "original_text"))
    return " ".join(part for part in parts if part).strip()


def _append_fragments(
    fragments: list[dict[str, Any]], kind: str, index: int, value: str,
    duration_seconds: int = 0,
) -> None:
    """Append one text entry as UTF-8-safe Tessera fragments."""
    if not value:
        return
    pieces = _utf8_fragments(value)
    for part_index, piece in enumerate(pieces):
        fragments.append({
            "kind": kind,
            "index": index,
            "text": piece,
            "last": part_index == len(pieces) - 1,
            "duration_seconds": duration_seconds if part_index == len(pieces) - 1 else 0,
        })


def _get_client(hass: HomeAssistant, entry: ConfigEntry) -> Any:
    """Return the client from the linked Home Assistant Mealie entry."""
    mealie_entry = hass.config_entries.async_get_entry(
        entry.data[CONF_MEALIE_ENTRY]
    )
    if mealie_entry is None or mealie_entry.runtime_data is None:
        raise HomeAssistantError("The linked Mealie integration is unavailable")
    return mealie_entry.runtime_data.client


async def _async_get_json(client: Any, path: str, params: dict[str, Any]) -> dict[str, Any]:
    """Use the authenticated Mealie session already owned by Home Assistant."""
    raw = await client._get(path, params=params)
    payload = json.loads(raw) if isinstance(raw, str) else _plain(raw)
    if not isinstance(payload, dict):
        raise HomeAssistantError("Mealie returned an unexpected response")
    return payload


# Cache recipe visibility by client and slug. Mealie's RecipeSummary omits extras.
_VISIBILITY_CACHE: dict[tuple[int, str], tuple[str | None, bool, float]] = {}
_VISIBILITY_CACHE_TTL = 300.0


def _show_in_tessera(extras: Any) -> bool:
    """Hide a recipe only when extras.show_tessera is explicitly false."""
    if not isinstance(extras, dict) or "show_tessera" not in extras:
        return True
    value = extras.get("show_tessera")
    if value is False:
        return False
    return not (
        isinstance(value, str) and value.strip().casefold() == "false"
    )


async def _async_show_in_tessera(
    client: Any,
    slug: str,
    updated_at: str | None,
    semaphore: asyncio.Semaphore,
) -> bool:
    """Read and cache a recipe's Tessera visibility flag."""
    key = (id(client), slug)
    now = monotonic()
    cached = _VISIBILITY_CACHE.get(key)
    if cached is not None:
        cached_updated_at, cached_visible, checked_at = cached
        if updated_at is not None and cached_updated_at == updated_at:
            return cached_visible
        if updated_at is None and now - checked_at < _VISIBILITY_CACHE_TTL:
            return cached_visible

    async with semaphore:
        # Another concurrent request may have populated the cache while we waited.
        cached = _VISIBILITY_CACHE.get(key)
        now = monotonic()
        if cached is not None:
            cached_updated_at, cached_visible, checked_at = cached
            if updated_at is not None and cached_updated_at == updated_at:
                return cached_visible
            if updated_at is None and now - checked_at < _VISIBILITY_CACHE_TTL:
                return cached_visible

        try:
            recipe = _plain(await client.get_recipe(slug))
            extras = recipe.get("extras", {}) if isinstance(recipe, dict) else {}
            visible = _show_in_tessera(extras)
        except Exception as err:  # Keep recipes visible if the flag cannot be checked.
            _LOGGER.warning(
                "Could not check show_tessera for recipe %s; keeping it visible: %s",
                slug,
                err,
            )
            return True

        _VISIBILITY_CACHE[key] = (updated_at, visible, monotonic())
        if len(_VISIBILITY_CACHE) > 2000:
            cutoff = monotonic() - 3600.0
            for cached_key, cached_value in list(_VISIBILITY_CACHE.items()):
                if cached_value[2] < cutoff:
                    _VISIBILITY_CACHE.pop(cached_key, None)
        return visible


async def _async_get_recipes_unfiltered(client: Any, call: ServiceCall) -> dict[str, Any]:
    """Return one page of recipe summaries, omitting recipes marked for hiding."""
    page = int(call.data.get("page", 1))
    if not 1 <= page <= 10000:
        raise HomeAssistantError("Page must be between 1 and 10000")

    params: dict[str, Any] = {
        "page": page,
        "perPage": PAGE_SIZE,
        "orderBy": "name",
        "orderDirection": "asc",
    }
    search = str(call.data.get("search", "")).strip()
    category = str(call.data.get("category", "")).strip()
    if search:
        params["search"] = search[:100]
    if category:
        params["categories"] = category[:100]

    payload = await _async_get_json(client, "api/recipes", params)
    candidates: list[tuple[dict[str, Any], str, str | None]] = []
    for raw_item in payload.get("items", []):
        item = _plain(raw_item)
        if not isinstance(item, dict):
            continue
        slug = _get(item, "slug", "id", default="")
        name = _get(item, "name", "recipe_name", default="")
        if not slug or not name:
            continue
        updated_at = _get(
            item, "dateUpdated", "date_updated", "updatedAt", "updated_at"
        )
        candidates.append((item, str(slug), str(updated_at) if updated_at else None))

    semaphore = asyncio.Semaphore(4)

    async def is_visible(candidate: tuple[dict[str, Any], str, str | None]) -> bool:
        item, slug, updated_at = candidate
        # Some Mealie versions or compatible clients may include extras in summaries.
        if "extras" in item:
            return _show_in_tessera(item.get("extras"))
        return await _async_show_in_tessera(client, slug, updated_at, semaphore)

    visibility = await asyncio.gather(*(is_visible(item) for item in candidates))
    summaries = []
    hidden_count = 0
    for (item, slug, _), visible in zip(candidates, visibility):
        if not visible:
            hidden_count += 1
            continue
        summaries.append({
            "id": slug,
            "name": str(_get(item, "name", "recipe_name", default="")),
            "prep_seconds": _prep_seconds(item),
            "seconds": _duration_seconds(
                item, "totalTimeSeconds", "total_time_seconds", "totalTime", "total_time"
            ),
            "servings": float(_get(item, "recipeServings", "recipe_servings", default=0) or 0),
        })

    if hidden_count:
        _LOGGER.debug(
            "Filtered %s recipe(s) from Tessera page %s using extras.show_tessera",
            hidden_count,
            page,
        )

    # Mealie's total remains the source-library count and therefore includes hidden recipes.
    return {
        "items": summaries,
        "page": int(_get(payload, "page", default=page) or page),
        "per_page": PAGE_SIZE,
        "total": int(_get(payload, "total", default=0) or 0),
        "total_pages": int(_get(payload, "total_pages", "totalPages", default=0) or 0),
    }


# Cache the complete, category-filtered recipe list briefly. Tessera requests several
# four-recipe pages in parallel; the lock prevents each request from rescanning Mealie.
_RECIPE_LIST_CACHE: dict[tuple[int, str, str, tuple[str, ...]], tuple[float, list[dict[str, Any]]]] = {}
_RECIPE_LIST_LOCKS: dict[tuple[int, str, str, tuple[str, ...]], asyncio.Lock] = {}
_RECIPE_LIST_CACHE_TTL = 30.0


async def _async_get_recipes_excluding(
    client: Any,
    call: ServiceCall,
    excluded_categories: list[str],
) -> dict[str, Any]:
    """Filter categories before paging so Tessera gets full pages and accurate totals."""
    page = int(call.data.get("page", 1))
    if not 1 <= page <= 10000:
        raise HomeAssistantError("Page must be between 1 and 10000")

    search = str(call.data.get("search", "")).strip()[:100]
    category = str(call.data.get("category", "")).strip()[:100]
    excluded = tuple(sorted({name.strip().casefold() for name in excluded_categories if name.strip()}))
    excluded_set = frozenset(excluded)
    cache_key = (id(client), search, category, excluded)

    cached = _RECIPE_LIST_CACHE.get(cache_key)
    if cached is not None and monotonic() - cached[0] < _RECIPE_LIST_CACHE_TTL:
        summaries = cached[1]
    else:
        lock = _RECIPE_LIST_LOCKS.setdefault(cache_key, asyncio.Lock())
        async with lock:
            cached = _RECIPE_LIST_CACHE.get(cache_key)
            if cached is not None and monotonic() - cached[0] < _RECIPE_LIST_CACHE_TTL:
                summaries = cached[1]
            else:
                # Use ordinary Mealie pagination instead of perPage=-1. Some
                # Mealie versions reject -1 with a validation error, which used to
                # make the complete Tessera list fail whenever exclusions were active.
                per_page = 100
                params: dict[str, Any] = {
                    "page": 1,
                    "perPage": per_page,
                    "orderBy": "name",
                    "orderDirection": "asc",
                }
                if search:
                    params["search"] = search
                if category:
                    params["categories"] = category

                payload = await _async_get_json(client, "api/recipes", params)
                raw_items = list(payload.get("items", []))
                expected_total = int(_get(payload, "total", default=len(raw_items)) or len(raw_items))
                reported_pages = int(
                    _get(payload, "total_pages", "totalPages", default=0) or 0
                )
                actual_per_page = int(
                    _get(payload, "per_page", "perPage", default=per_page) or per_page
                )
                if actual_per_page <= 0:
                    actual_per_page = per_page

                # Follow the server-reported page count. If it is absent, continue
                # until the reported total is collected or Mealie returns an empty page.
                page_number = 2
                while page_number <= 10000:
                    if reported_pages > 0 and page_number > reported_pages:
                        break
                    if reported_pages <= 0 and expected_total > 0 and len(raw_items) >= expected_total:
                        break
                    list_params = dict(params)
                    list_params["page"] = page_number
                    list_params["perPage"] = actual_per_page
                    page_payload = await _async_get_json(client, "api/recipes", list_params)
                    page_items = page_payload.get("items", [])
                    if not page_items:
                        break
                    raw_items.extend(page_items)
                    page_number += 1

                candidates: list[tuple[dict[str, Any], str, str | None]] = []
                for raw_item in raw_items:
                    item = _plain(raw_item)
                    if not isinstance(item, dict):
                        continue
                    slug = _get(item, "slug", "id", default="")
                    name = _get(item, "name", "recipe_name", default="")
                    if not slug or not name:
                        continue

                    recipe_categories = _get(item, "recipeCategory", "recipe_category", default=[]) or []
                    category_names = {
                        _text(_get(_plain(raw_category), "name", default="")).casefold()
                        for raw_category in recipe_categories
                        if isinstance(_plain(raw_category), dict)
                    }
                    if not excluded_set.isdisjoint(category_names):
                        continue

                    updated_at = _get(
                        item, "dateUpdated", "date_updated", "updatedAt", "updated_at"
                    )
                    candidates.append((item, str(slug), str(updated_at) if updated_at else None))

                semaphore = asyncio.Semaphore(4)

                async def is_visible(candidate: tuple[dict[str, Any], str, str | None]) -> bool:
                    item, slug, updated_at = candidate
                    if "extras" in item:
                        return _show_in_tessera(item.get("extras"))
                    return await _async_show_in_tessera(client, slug, updated_at, semaphore)

                visibility = await asyncio.gather(*(is_visible(item) for item in candidates))
                summaries = []
                for (item, slug, _), visible in zip(candidates, visibility):
                    if not visible:
                        continue
                    summaries.append({
                        "id": slug,
                        "name": str(_get(item, "name", "recipe_name", default="")),
                        "prep_seconds": _prep_seconds(item),
                        "seconds": _duration_seconds(
                            item, "totalTimeSeconds", "total_time_seconds", "totalTime", "total_time"
                        ),
                        "servings": float(_get(item, "recipeServings", "recipe_servings", default=0) or 0),
                    })

                _RECIPE_LIST_CACHE[cache_key] = (monotonic(), summaries)
                # Keep this small cache bounded if many searches are used.
                if len(_RECIPE_LIST_CACHE) > 32:
                    oldest = sorted(_RECIPE_LIST_CACHE.items(), key=lambda entry: entry[1][0])
                    for old_key, _ in oldest[:-24]:
                        _RECIPE_LIST_CACHE.pop(old_key, None)
                        _RECIPE_LIST_LOCKS.pop(old_key, None)

    start = (page - 1) * PAGE_SIZE
    total = len(summaries)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    _LOGGER.debug(
        "Applied Tessera category exclusions %s: %s visible recipes, page %s/%s",
        excluded,
        total,
        page,
        total_pages,
    )
    return {
        "items": summaries[start:start + PAGE_SIZE],
        "page": page,
        "per_page": PAGE_SIZE,
        "total": total,
        "total_pages": total_pages,
    }


async def _async_get_recipes(client: Any, call: ServiceCall) -> dict[str, Any]:
    """Use the efficient Mealie page path unless a negative category filter is active."""
    excluded_names = _excluded_names(call.data.get("exclude_categories", []))
    if excluded_names:
        return await _async_get_recipes_excluding(client, call, excluded_names)
    return await _async_get_recipes_unfiltered(client, call)


def _excluded_names(data: Any) -> list[str]:
    """Return the non-empty category names from an exclude_categories value."""
    if isinstance(data, str):
        data = [data]
    return [str(name) for name in (data or []) if str(name).strip()]


_CATEGORY_LIST_CACHE: dict[tuple[int, tuple[str, ...]], tuple[float, dict[str, Any]]] = {}
_CATEGORY_LIST_CACHE_TTL = 30.0


async def _async_get_categories(
    client: Any,
    excluded_categories: list[str] | None = None,
) -> dict[str, Any]:
    """Return categories that are not excluded and contain a visible recipe."""
    excluded = tuple(sorted({
        name.strip().casefold()
        for name in excluded_categories or []
        if name.strip()
    }))
    cache_key = (id(client), excluded)
    cached = _CATEGORY_LIST_CACHE.get(cache_key)
    if cached is not None and monotonic() - cached[0] < _CATEGORY_LIST_CACHE_TTL:
        return cached[1]

    payload = await _async_get_json(
        client,
        "api/organizers/categories",
        {"page": 1, "perPage": 100, "orderBy": "name"},
    )
    raw_categories = payload.get("items", [])
    if not isinstance(raw_categories, list):
        raise HomeAssistantError("Mealie returned an unexpected category response")

    # Build the set from recipes, not category counters: only recipes that survive
    # both the configured category exclusion and show_tessera visibility count.
    recipe_params = {
        "page": 1,
        "perPage": 100,
        "orderBy": "name",
        "orderDirection": "asc",
    }
    recipe_payload = await _async_get_json(client, "api/recipes", recipe_params)
    raw_recipes = list(recipe_payload.get("items", []))
    expected_total = int(_get(recipe_payload, "total", default=len(raw_recipes)) or len(raw_recipes))
    reported_pages = int(
        _get(recipe_payload, "total_pages", "totalPages", default=0) or 0
    )
    actual_per_page = int(
        _get(recipe_payload, "per_page", "perPage", default=100) or 100
    )
    if actual_per_page <= 0:
        actual_per_page = 100

    page_number = 2
    while page_number <= 10000:
        if reported_pages > 0 and page_number > reported_pages:
            break
        if reported_pages <= 0 and expected_total > 0 and len(raw_recipes) >= expected_total:
            break
        page_params = dict(recipe_params)
        page_params["page"] = page_number
        page_params["perPage"] = actual_per_page
        page_data = await _async_get_json(client, "api/recipes", page_params)
        page_items = page_data.get("items", [])
        if not page_items:
            break
        raw_recipes.extend(page_items)
        page_number += 1

    candidates: list[tuple[str, str | None, set[str], bool | None]] = []
    for raw_recipe in raw_recipes:
        recipe = _plain(raw_recipe)
        if not isinstance(recipe, dict):
            continue
        slug = str(_get(recipe, "slug", "id", default="") or "")
        if not slug:
            continue
        raw_recipe_categories = _get(
            recipe, "recipeCategory", "recipe_category", default=[]
        ) or []
        names = {
            _text(_get(_plain(category), "name", default="")).casefold()
            for category in raw_recipe_categories
            if isinstance(_plain(category), dict)
        }
        names.discard("")
        if not names or not excluded_set_is_disjoint(names, excluded):
            continue
        updated_at = _get(
            recipe, "dateUpdated", "date_updated", "updatedAt", "updated_at"
        )
        visible = (
            _show_in_tessera(recipe.get("extras"))
            if "extras" in recipe
            else None
        )
        candidates.append((slug, str(updated_at) if updated_at else None, names, visible))

    semaphore = asyncio.Semaphore(4)

    async def is_visible(candidate: tuple[str, str | None, set[str], bool | None]) -> bool:
        slug, updated_at, _, visible = candidate
        if visible is not None:
            return visible
        return await _async_show_in_tessera(client, slug, updated_at, semaphore)

    visibility = await asyncio.gather(*(is_visible(candidate) for candidate in candidates))
    visible_category_names: set[str] = set()
    for (_, _, names, _), visible in zip(candidates, visibility):
        if visible:
            visible_category_names.update(names)

    items = []
    for raw_category in raw_categories:
        category = _plain(raw_category)
        if not isinstance(category, dict):
            continue
        category_id = _get(category, "id", "slug", default="")
        name = _get(category, "name", default="")
        normalized_name = _text(name).casefold()
        if (
            category_id
            and name
            and normalized_name
            and normalized_name not in excluded
            and normalized_name in visible_category_names
        ):
            items.append({"id": str(category_id), "name": str(name)[:48]})

    result = {"items": items[:48]}
    _CATEGORY_LIST_CACHE[cache_key] = (monotonic(), result)
    if len(_CATEGORY_LIST_CACHE) > 32:
        oldest = sorted(_CATEGORY_LIST_CACHE.items(), key=lambda entry: entry[1][0])
        for old_key, _ in oldest[:-24]:
            _CATEGORY_LIST_CACHE.pop(old_key, None)
    return result


def excluded_set_is_disjoint(names: set[str], excluded: tuple[str, ...]) -> bool:
    """Return whether a recipe has no category in the exclusion list."""
    return not any(name in excluded for name in names)


def _utf8_fragments(value: str, max_bytes: int = 48) -> list[str]:
    """Split text into UTF-8-safe fragments no longer than Tessera's 48-byte field limit."""
    encoded = value.encode("utf-8")
    fragments: list[str] = []
    start = 0
    while start < len(encoded):
        end = min(start + max_bytes, len(encoded))
        while end < len(encoded) and end > start and (encoded[end] & 0xC0) == 0x80:
            end -= 1
        if end == start:
            # A UTF-8 code point is at most four bytes, so this is defensive only.
            end = min(start + max_bytes, len(encoded))
        fragments.append(encoded[start:end].decode("utf-8"))
        start = end
    return fragments


async def _async_get_recipe(
    client: Any, slug: str, chunk: int = 0, servings: float | None = None
) -> dict[str, Any]:
    """Return a page of short text fragments within Tessera's per-field and response limits."""
    if not slug or len(slug) > 160 or "/" in slug:
        raise HomeAssistantError("A valid recipe slug is required")
    if not 0 <= chunk <= 10000:
        raise HomeAssistantError("Recipe chunk must be between 0 and 10000")

    recipe = _plain(await client.get_recipe(slug))
    if not isinstance(recipe, dict):
        raise HomeAssistantError("Mealie returned an unexpected recipe")

    ingredients = _get(recipe, "ingredients", "recipeIngredient", "recipe_ingredient", default=[]) or []
    instructions = _get(recipe, "instructions", "recipeInstructions", "recipe_instructions", default=[]) or []

    base_servings = float(_get(recipe, "recipeServings", "recipe_servings", default=0) or 0)
    selected_servings = float(servings) if servings is not None and base_servings > 0 else base_servings
    factor = selected_servings / base_servings if base_servings > 0 else 1.0

    fragments: list[dict[str, Any]] = []
    for index, entry in enumerate(ingredients):
        title = _text(_get(entry, "title")) if isinstance(entry, dict) else ""
        if title:
            _append_fragments(fragments, "g", index, title)
        value = _ingredient_display(entry, factor)
        if value:
            _append_fragments(fragments, "i", index, value)

    for index, entry in enumerate(instructions):
        title = _text(_get(entry, "title")) if isinstance(entry, dict) else ""
        if title:
            _append_fragments(fragments, "h", index, title)
        value = _text(entry)
        if value:
            duration_seconds = _instruction_duration_seconds(entry, value)
            _append_fragments(
                fragments, "s", index, value, duration_seconds=duration_seconds
            )

    # 16 short fragments stay comfortably below Tessera's ~3 KB answer limit.
    page_size = 16
    start = chunk * page_size
    page = fragments[start:start + page_size]
    return {
        "time": int(_get(recipe, "totalTimeSeconds", "total_time_seconds", default=0) or 0),
        "serv": selected_servings,
        "base_serv": base_servings,
        "parts": page,
        "more": start + len(page) < len(fragments),
    }


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migrate existing HTTP-bridge entries to the native-service setup."""
    if config_entry.version == 1:
        new_data = {CONF_MEALIE_ENTRY: config_entry.data[CONF_MEALIE_ENTRY]}
        hass.config_entries.async_update_entry(
            config_entry, data=new_data, version=2
        )
        _LOGGER.info("Migrated Mealie Tessera Bridge to native HA services")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Register native Home Assistant response services for Tessera."""

    async def get_recipes(call: ServiceCall) -> dict[str, Any]:
        try:
            return await _async_get_recipes(_get_client(hass, entry), call)
        except (MealieConnectionError, MealieNotFoundError) as err:
            _LOGGER.warning("Mealie recipe request failed: %s", err)
            raise HomeAssistantError("Could not retrieve recipes from Mealie") from err

    async def get_categories(call: ServiceCall) -> dict[str, Any]:
        try:
            return await _async_get_categories(
                _get_client(hass, entry),
                _excluded_names(call.data.get("exclude_categories", [])),
            )
        except (MealieConnectionError, MealieNotFoundError) as err:
            _LOGGER.warning("Mealie category request failed: %s", err)
            raise HomeAssistantError("Could not retrieve categories from Mealie") from err

    async def get_recipe(call: ServiceCall) -> dict[str, Any]:
        try:
            requested_servings = call.data.get("servings")
            return await _async_get_recipe(
                _get_client(hass, entry),
                str(call.data.get("slug", "")),
                int(call.data.get("chunk", 0)),
                float(requested_servings) if requested_servings is not None else None,
            )
        except MealieNotFoundError as err:
            raise HomeAssistantError("Recipe was not found in Mealie") from err
        except MealieConnectionError as err:
            _LOGGER.warning("Mealie detail request failed: %s", err)
            raise HomeAssistantError("Could not retrieve the recipe from Mealie") from err

    async def start_alexa_timer(call: ServiceCall) -> None:
        """Resolve the selected Alexa media player to its device ID and start a timer."""
        entity_id = str(call.data.get("entity_id", "")).strip()
        text_command = str(call.data.get("text_command", "")).strip()
        if not entity_id or not text_command:
            raise HomeAssistantError("An Alexa speaker and timer command are required")

        entity = er.async_get(hass).async_get(entity_id)
        if entity is None or entity.platform != "alexa_devices":
            raise HomeAssistantError(
                f"{entity_id} is not an entity provided by the Alexa Devices integration"
            )
        if not entity.device_id:
            raise HomeAssistantError(
                f"The Alexa speaker entity {entity_id} has no linked Home Assistant device"
            )
        if not hass.services.has_service("alexa_devices", "send_text_command"):
            raise HomeAssistantError("The Alexa Devices action is not available")

        await hass.services.async_call(
            "alexa_devices",
            "send_text_command",
            {"device_id": entity.device_id, "text_command": text_command},
            blocking=True,
        )
        _LOGGER.info("Started Alexa timer through %s: %s", entity_id, text_command)

    response = SupportsResponse.ONLY
    hass.services.async_register(
        DOMAIN, SERVICE_GET_RECIPES, get_recipes,
        schema=vol.Schema({
            vol.Optional("page", default=1): vol.All(int, vol.Range(min=1, max=10000)),
            vol.Optional("search", default=""): str,
            vol.Optional("category", default=""): str,
            vol.Optional("exclude_categories", default=[]): vol.All(list, vol.Length(max=16)),
        }),
        supports_response=response,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_CATEGORIES, get_categories,
        schema=vol.Schema({
            vol.Optional("exclude_categories", default=[]): vol.All(list, vol.Length(max=16)),
        }),
        supports_response=response,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_RECIPE, get_recipe,
        schema=vol.Schema({
            vol.Required("slug"): str,
            vol.Optional("chunk", default=0): vol.All(int, vol.Range(min=0, max=10000)),
            vol.Optional("servings"): vol.All(float, vol.Range(min=0.5, max=200)),
        }),
        supports_response=response,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_START_ALEXA_TIMER, start_alexa_timer,
        schema=vol.Schema({
            vol.Required("entity_id"): str,
            vol.Required("text_command"): str,
        }),
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload platforms and unregister services."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    for service in (SERVICE_GET_RECIPES, SERVICE_GET_CATEGORIES, SERVICE_GET_RECIPE, SERVICE_START_ALEXA_TIMER):
        hass.services.async_remove(DOMAIN, service)
    return True
