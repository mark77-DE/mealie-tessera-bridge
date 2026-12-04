# Mealie Tessera Bridge

Native Home Assistant custom integration that makes an existing Home Assistant Mealie connection available to Tessera through response services and provides a Home Assistant Kochmodus switch.

Tessera does **not** connect to Mealie directly. There is no Mealie URL, IP address, API token, bridge URL, bridge key, or network permission in the Tessera plugin.

## Features

- Reuses the configured Home Assistant Mealie connection and authenticated client.
- Exposes read-only Home Assistant response services for Tessera.
- Provides a persistent `Kochmodus` switch that Tessera and Home Assistant automations can control.
- Lists recipes in pages of four, retaining pagination metadata.
- Supports search and category filters on recipe lists.
- Returns the dynamic category list.
- Fetches every ingredient and instruction step in compact sequential chunks.
- Recalculates parsed ingredient quantities for a requested serving count without modifying the saved Mealie recipe.
- Leaves ingredients without a usable parsed quantity and unit or food as their original text.
- Splits long text into UTF-8-safe fragments to respect Tessera's 48-byte text-field limit.
- No separate HTTP server or bridge API key.

## Installation

1. Copy `custom_components/mealie_tessera_bridge` into Home Assistant's `config/custom_components/` directory.
2. Restart Home Assistant.
3. Add **Mealie Tessera Bridge** under Settings → Devices & services → Add integration.
4. Select the existing Mealie config entry.
5. Install the Tessera plugin. It asks Home Assistant for data through the native command channel.

## Home Assistant services

The three recipe services support response data and are read-only. The integration also creates a switch entity:

- **Kochmodus**: persistent on/off state, restored after a Home Assistant restart and controllable from Tessera or automations.

Select this switch as the entity of the Mealie Recipe Browser tile in Tessera. This lets the recipe detail card follow Home Assistant state changes and toggle the switch.

| Service | Fields | Purpose |
|---|---|---|
| `mealie_tessera_bridge.get_recipes` | `page`, optional `search`, optional `category` | One page of four recipe summaries |
| `mealie_tessera_bridge.get_categories` | none | Dynamic category list |
| `mealie_tessera_bridge.get_recipe` | `slug`, optional `chunk`, optional `servings` | Compact details for one recipe, optionally scaled to the requested servings |

The Tessera manifest declares these services under `permissions.ha_commands`. The app mediates each request through Home Assistant; the plugin has no network access to Mealie.

## Development

See [docs/architecture-and-api.md](docs/architecture-and-api.md) for the data flow, response formats, limits and verification checklist.
