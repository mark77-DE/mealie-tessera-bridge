# Mealie Tessera Bridge

Home Assistant custom integration that exposes a small, read-only HTTP API for Tessera and reuses an existing Home Assistant Mealie integration entry.

## Features
- Reuses the configured Mealie connection and API token from Home Assistant.
- Uses a separate bridge API key for Tessera.
- Lists recipes in pages of five.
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
- `GET /api/mealie-tessera/recipe/{slug}` — full recipe data.

The list response contains `items`, `page`, and `perPage`. Page navigation is sent to Mealie's native API using the existing authenticated client.

## Security
Expose this API only on a trusted network or behind HTTPS. Use a unique bridge key; never reuse the Mealie API token.
