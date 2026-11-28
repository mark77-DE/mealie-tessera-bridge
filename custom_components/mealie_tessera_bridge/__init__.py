"""Mealie Tessera Bridge integration."""

from __future__ import annotations

from datetime import date, datetime, time
import hmac
import json
import logging
from typing import Any

from aiohttp import web
from aiomealie import MealieConnectionError, MealieNotFoundError

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import API_PREFIX, CONF_API_KEY, CONF_MEALIE_ENTRY, DOMAIN, PAGE_SIZE

_LOGGER = logging.getLogger(__name__)


def _serialize(value: Any) -> Any:
    """Convert values returned by Mealie to JSON-safe values."""
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if hasattr(value, "value"):
        return value.value
    return value


class MealieTesseraView(HomeAssistantView):
    """Authenticated, read-only API for Tessera."""

    requires_auth = False
    url = f"{API_PREFIX}/{{resource:.*}}"
    name = f"{DOMAIN}:api"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry

    def _authorized(self, request: web.Request) -> bool:
        """Validate the bridge bearer key."""
        expected = self.entry.options.get(
            CONF_API_KEY, self.entry.data[CONF_API_KEY]
        )
        authorization = request.headers.get("Authorization", "")
        supplied = (
            authorization[7:].strip()
            if authorization.startswith("Bearer ")
            else ""
        )
        return bool(expected) and hmac.compare_digest(supplied, expected)

    async def get(self, request: web.Request, resource: str) -> web.Response:
        """Return recipe pages, categories, or recipe details."""
        if not self._authorized(request):
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})

        resource = resource.strip("/")
        mealie_entry = self.hass.config_entries.async_get_entry(
            self.entry.data[CONF_MEALIE_ENTRY]
        )
        if mealie_entry is None or mealie_entry.runtime_data is None:
            raise web.HTTPServiceUnavailable(text="Mealie integration is unavailable")

        client = mealie_entry.runtime_data.client
        try:
            if resource == "recipes":
                try:
                    page = int(request.query.get("page", "1"))
                except ValueError as err:
                    raise web.HTTPBadRequest(text="page must be an integer") from err
                if not 1 <= page <= 10000:
                    raise web.HTTPBadRequest(text="page must be between 1 and 10000")

                params: dict[str, Any] = {
                    "page": page,
                    "perPage": PAGE_SIZE,
                    "orderBy": "name",
                    "orderDirection": "asc",
                }
                search = request.query.get("search", "").strip()
                category = request.query.get("category", "").strip()
                if search:
                    params["search"] = search[:200]
                if category:
                    # Mealie's categories filter accepts category IDs.
                    params["categories"] = category

                raw = await client._get("api/recipes", params=params)
                payload = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(payload, dict):
                    raise web.HTTPBadGateway(text="Unexpected Mealie recipe response")
                payload = _serialize(payload)
                payload.setdefault("page", page)
                payload.setdefault("perPage", PAGE_SIZE)
                payload.setdefault("items", [])
                return web.json_response(payload)

            if resource == "categories":
                raw = await client._get(
                    "api/organizers/categories",
                    params={"page": 1, "perPage": -1, "orderBy": "name"},
                )
                payload = json.loads(raw) if isinstance(raw, str) else raw
                return web.json_response(_serialize(payload))

            if resource.startswith("recipe/"):
                slug = resource.removeprefix("recipe/").strip()
                if not slug or "/" in slug:
                    raise web.HTTPBadRequest(text="A recipe slug is required")
                recipe = await client.get_recipe(slug)
                return web.json_response({"recipe": _serialize(recipe)})

            raise web.HTTPNotFound(text="Unknown endpoint")
        except MealieNotFoundError as err:
            raise web.HTTPNotFound(text="Recipe not found") from err
        except MealieConnectionError as err:
            _LOGGER.warning("Mealie request failed: %s", err)
            raise web.HTTPBadGateway(text="Mealie request failed") from err


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the bridge HTTP view."""
    hass.http.register_view(MealieTesseraView(hass, entry))
    # The view reads entry.options on each request, so changing the bridge key
    # does not require reloading and registering the same HTTP route again.
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the bridge."""
    return True
