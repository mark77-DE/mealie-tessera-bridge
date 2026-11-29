# Mealie Tessera Bridge – native Home-Assistant-Schnittstelle

## Ziel

Die Bridge ist eine native Home-Assistant-Custom-Integration. Tessera kommuniziert ausschließlich über den Home-Assistant-Command-Kanal mit drei freigegebenen Response-Services. Es gibt keinen eigenen HTTP-Endpunkt.

Tessera benötigt und kennt weder Mealie-IP/Hostname noch Mealie-URL, Mealie-API-Token oder einen separaten Bridge-Schlüssel.

## Architektur

| Komponente | Aufgabe |
|---|---|
| Mealie | Quelle für Rezepte, Kategorien, Suche und Rezeptdetails |
| Offizielle HA-Mealie-Integration | Verwaltet Serververbindung, Authentifizierung und API-Client |
| Mealie Tessera Bridge | Registriert lesende HA-Response-Services und bereitet kompakte Antworten auf |
| Tessera-App | Ruft erlaubte HA-Services auf und übergibt die Antworten an das Plugin |
| ESP32 / GUITION | Zeigt die Rezeptauswahl und Rezeptdetails |

```text
Mealie
  ▲ authentifizierte Verbindung
Home Assistant – offizielle Mealie-Integration
  ▲ vorhandener Client
Mealie Tessera Bridge – HA Response Services
  ▲ Home Assistant Command Channel (tessera::send)
Tessera Plugin
  ▲
GUITION Display
```

## Home-Assistant-Services

Alle Services sind read-only und liefern Response-Daten zurück.

### `mealie_tessera_bridge.get_recipes`

Eingaben:

- `page`: Seitennummer ab 1
- `search`: optionaler Suchtext
- `category`: optionale Kategorie-ID

Antwort:

```json
{
  "items": [
    {"id": "recipe-slug", "name": "Rezeptname", "seconds": 1800, "servings": 4}
  ],
  "page": 1,
  "per_page": 5,
  "total": 120,
  "total_pages": 24
}
```

Eine Antwort enthält maximal fünf Rezepte. Tessera fragt mehrere Seiten separat ab und kann bis zu 24 Einträge auf der Auswahlseite darstellen. Filter werden bei jeder Seitenabfrage erneut übergeben.

### `mealie_tessera_bridge.get_categories`

Keine Eingaben. Antwort:

```json
{
  "items": [
    {"id": "category-id", "name": "Kategorie"}
  ]
}
```

Die Liste wird dynamisch aus Mealie geladen; Kategorien werden nicht im Plugin fest codiert.

### `mealie_tessera_bridge.get_recipe`

Eingaben: `slug` und optional `chunk` (nullbasiert, Standard 0).

Antwortfelder:

- `time`: Zubereitungszeit in Sekunden
- `serv`: Portionen
- `i0` bis `i2`: bis zu drei vollständige Zutaten-Einträge
- `s0` bis `s1`: bis zu zwei vollständige Zubereitungsschritte
- `more`: `true`, wenn weitere Datenpakete existieren

Die Bridge liest Mealie-Felder `ingredients` (Text aus `display`) und `instructions` (Text aus `text`). Tessera fordert fortlaufende Datenpakete an, bis `more` den Wert `false` liefert. Dadurch gibt es keine feste Gesamtzahl von Zutaten oder Schritten und keine künstliche Kürzung der einzelnen Texte.

## Tessera-Berechtigungen

Das Plugin deklariert ausschließlich diese HA-Kommandos:

- `call_service:mealie_tessera_bridge.get_recipes`
- `call_service:mealie_tessera_bridge.get_categories`
- `call_service:mealie_tessera_bridge.get_recipe`

Es gibt keine `permissions.network`, keine Fetch-URLs und keine API-Token-Inputs. Tessera nutzt die native Home-Assistant-Verbindung der App. Die App begrenzt Command-Antworten; deshalb bleiben Rezeptlisten bei fünf Einträgen pro Aufruf und die Detailantworten kompakt.

## Installation

1. `custom_components/mealie_tessera_bridge` nach `config/custom_components/` kopieren.
2. Home Assistant neu starten.
3. **Mealie Tessera Bridge** unter Einstellungen → Geräte & Dienste hinzufügen.
4. Die vorhandene Mealie-Integration auswählen.
5. Im Tessera-Plugin keine Serveradresse oder Zugangsdaten eintragen.

## Fehlerbehandlung und Tests

- Nicht verfügbare Mealie-Verbindung: HA-Service meldet einen Fehler.
- Ungültige Seitennummer oder fehlender Rezept-Slug: HA-Service meldet einen Fehler.
- Unbekannter Rezept-Slug: HA-Service meldet „Recipe was not found“.
- Die Services sind ausschließlich lesend.

Vor einem Release sind die verwendeten `aiomealie`-Clientmethoden, die Mealie-Kategorienroute, Filterparameter sowie die Response-Formate gegen die installierte Home-Assistant-/Mealie-Version zu testen. Zusätzlich muss das Tessera-Preview mit echten Serviceantworten geprüft werden.
