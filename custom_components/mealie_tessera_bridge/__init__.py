"""Mealie Tessera Bridge integration using Home Assistant service responses.

Tessera talks to Home Assistant through its native command channel.  No
additional HTTP endpoint, bridge token, IP address or network permission is
needed by the Tessera plugin.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime, time
import json
import logging
from typing import Any

from aiomealie import MealieConnectionError, MealieNotFoundError
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_MEALIE_ENTRY,
    DOMAIN,
    PAGE_SIZE,
    SERVICE_GET_CATEGORIES,
    SERVICE_GET_RECIPE,
    SERVICE_GET_RECIPES,
)

_LOGGER = logging.getLogger(__name__)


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


async def _async_get_recipes(client: Any, call: ServiceCall) -> dict[str, Any]:
    """Return one compact page of recipe summaries."""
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
    summaries = []
    for raw_item in payload.get("items", []):
        item = _plain(raw_item)
        if not isinstance(item, dict):
            continue
        slug = _get(item, "slug", "id", default="")
        name = _get(item, "name", "recipe_name", default="")
        if not slug or not name:
            continue
        summaries.append({
            "id": str(slug),
            "name": str(name),
            "seconds": int(_get(item, "totalTimeSeconds", "total_time_seconds", default=0) or 0),
            "servings": float(_get(item, "recipeServings", "recipe_servings", default=0) or 0),
        })

    return {
        "items": summaries,
        "page": int(_get(payload, "page", default=page) or page),
        "per_page": PAGE_SIZE,
        "total": int(_get(payload, "total", default=0) or 0),
        "total_pages": int(_get(payload, "total_pages", "totalPages", default=0) or 0),
    }


async def _async_get_categories(client: Any) -> dict[str, Any]:
    """Return a compact, dynamic list of recipe categories."""
    payload = await _async_get_json(
        client,
        "api/organizers/categories",
        {"page": 1, "perPage": -1, "orderBy": "name"},
    )
    items = []
    raw_items = payload.get("items", payload if isinstance(payload, list) else [])
    for raw_item in raw_items:
        item = _plain(raw_item)
        if not isinstance(item, dict):
            continue
        category_id = _get(item, "id", "slug", default="")
        name = _get(item, "name", default="")
        if category_id and name:
            items.append({"id": str(category_id), "name": str(name)[:48]})
    return {"items": items[:48]}


async def _async_get_recipe(client: Any, slug: str, chunk: int = 0) -> dict[str, Any]:
    """Return one compact chunk of a recipe, preserving every ingredient and step."""
    if not slug or len(slug) > 160 or "/" in slug:
        raise HomeAssistantError("A valid recipe slug is required")
    if not 0 <= chunk <= 10000:
        raise HomeAssistantError("Recipe chunk must be between 0 and 10000")

    recipe = _plain(await client.get_recipe(slug))
    if not isinstance(recipe, dict):
        raise HomeAssistantError("Mealie returned an unexpected recipe")

    # Mealie's current recipe detail model exposes these fields as ingredients
    # (each with a display value) and instructions (each with a text value).
    ingredients = _get(recipe, "ingredients", "recipeIngredient", "recipe_ingredient", default=[]) or []
    instructions = _get(recipe, "instructions", "recipeInstructions", "recipe_instructions", default=[]) or []
    ingredient_start = chunk * 3
    instruction_start = chunk * 2
    result: dict[str, Any] = {
        "time": int(_get(recipe, "totalTimeSeconds", "total_time_seconds", default=0) or 0),
        "serv": float(_get(recipe, "recipeServings", "recipe_servings", default=0) or 0),
        "more": ingredient_start + 3 < len(ingredients) or instruction_start + 2 < len(instructions),
    }
    for index in range(3):
        item_index = ingredient_start + index
        result[f"i{index}"] = _text(ingredients[item_index]) if item_index < len(ingredients) else ""
    for index in range(2):
        item_index = instruction_start + index
        result[f"s{index}"] = _text(instructions[item_index]) if item_index < len(instructions) else ""
    return result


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

    async def get_categories(_: ServiceCall) -> dict[str, Any]:
        try:
            return await _async_get_categories(_get_client(hass, entry))
        except (MealieConnectionError, MealieNotFoundError) as err:
            _LOGGER.warning("Mealie category request failed: %s", err)
            raise HomeAssistantError("Could not retrieve categories from Mealie") from err

    async def get_recipe(call: ServiceCall) -> dict[str, Any]:
        try:
            return await _async_get_recipe(
                _get_client(hass, entry), str(call.data.get("slug", "")), int(call.data.get("chunk", 0))
            )
        except MealieNotFoundError as err:
            raise HomeAssistantError("Recipe was not found in Mealie") from err
        except MealieConnectionError as err:
            _LOGGER.warning("Mealie detail request failed: %s", err)
            raise HomeAssistantError("Could not retrieve the recipe from Mealie") from err

    response = SupportsResponse.ONLY
    hass.services.async_register(
        DOMAIN, SERVICE_GET_RECIPES, get_recipes,
        schema=vol.Schema({
            vol.Optional("page", default=1): vol.All(int, vol.Range(min=1, max=10000)),
            vol.Optional("search", default=""): str,
            vol.Optional("category", default=""): str,
        }),
        supports_response=response,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_CATEGORIES, get_categories,
        schema=vol.Schema({}),
        supports_response=response,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_RECIPE, get_recipe,
        schema=vol.Schema({
            vol.Required("slug"): str,
            vol.Optional("chunk", default=0): vol.All(int, vol.Range(min=0, max=10000)),
        }),
        supports_response=response,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unregister the services when the integration is unloaded."""
    for service in (SERVICE_GET_RECIPES, SERVICE_GET_CATEGORIES, SERVICE_GET_RECIPE):
        hass.services.async_remove(DOMAIN, service)
    return True
