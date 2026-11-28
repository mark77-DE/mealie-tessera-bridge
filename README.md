# Mealie Tessera Bridge

Home Assistant custom integration that exposes a small, read-only HTTP API for Tessera and reuses an existing Home Assistant Mealie integration entry.

## Features
- Reuses the configured Mealie connection and API token from Home Assistant.
- Uses a separate bridge API key for Tessera.
- Lists recipes in pages of five and passes through Mealie pagination metadata.
- Supports optional Mealie search and category filters on recipe lists.
- Returns the dynamic category list from Mealie.
- Fetches full recipe details only when requested.
- Read-only; no recipe changes are exposed.

## Installation
1. Copy `custom_components/mealie_tessera_bridge` into Home Assistant's `config/custom_components/` directory.
2. Restart Home Assistant.
3. Add **Mealie Tessera Bridge** under Settings → Devices & services → Add integration.
4. Select the existing Mealie config entry and keep or replace the generated bridge key.
5. Configure the Tessera plugin to send the key as a Bearer token.

## API
All endpoints require `Authorization: Bearer YOUR_BRIDGE_API_KEY`.

- `GET /api/mealie-tessera/recipes?page=1` — one page of five recipes.
- `GET /api/mealie-tessera/recipes?page=1&search=pasta` — search recipes.
- `GET /api/mealie-tessera/recipes?page=1&category=CATEGORY_ID` — filter by category.
- `GET /api/mealie-tessera/recipes?page=1&search=pasta&category=CATEGORY_ID` — combine search and category.
- `GET /api/mealie-tessera/categories` — dynamic category list.
- `GET /api/mealie-tessera/recipe/{slug}` — full recipe data.

The recipe list response retains Mealie's pagination metadata (`items`, `page`, `per_page`, `total`, `total_pages`, and navigation fields where supplied by Mealie). The bridge uses Mealie's native pagination and the existing authenticated client/session.

See [docs/architecture-and-api.md](docs/architecture-and-api.md) for the architecture, filter semantics, security notes and verification checklist.

## Security
Expose this API only on a trusted network or behind HTTPS. Use a unique bridge key; never reuse the Mealie API token. The API is read-only.
