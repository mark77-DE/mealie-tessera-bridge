# Mealie Tessera Bridge – Architektur und API

## Zweck

Diese Home-Assistant-Integration stellt Tessera eine kleine, lesende HTTP-Schnittstelle für Mealie bereit. Sie verwendet **die bereits in Home Assistant eingerichtete Mealie-Integration** und deren authentifizierten API-Client.

Der lange Mealie-API-Token wird weder in Tessera gespeichert noch an das ESP32-Display übertragen. Tessera verwendet stattdessen einen separaten Bridge-Schlüssel.

## Komponenten und Zuständigkeiten

| Komponente | Aufgabe |
|---|---|
| Mealie | Quelle für Rezepte, Kategorien, Suchergebnisse und vollständige Rezeptdaten |
| Home Assistant Mealie-Integration | Hält Mealie-Serververbindung und Mealie-Token |
| Mealie Tessera Bridge | Prüft den Bridge-Schlüssel, leitet lesende Anfragen an den vorhandenen Mealie-Client weiter und liefert JSON |
| Tessera-App | Ruft Bridge-Endpunkte ab und bereitet kompakte Daten für das Display auf |
| ESP32 / GUITION | Zeigt die Rezeptübersicht und nimmt Touch-Eingaben entgegen; enthält keine Mealie-Zugangsdaten |

## Datenfluss

```text
Mealie
  ▲  authentifizierte API-Aufrufe
  │
Home Assistant – Mealie-Integration
  ▲
  │ vorhandener Client / Token
Mealie Tessera Bridge
  ▲  Authorization: Bearer <Bridge-Key>
  │
Tessera-App / Plugin
  ▲  kompakte, aufbereitete Daten
GUITION-Display
```

## Authentifizierung und Sicherheit

- Die Integration wird mit einer bestehenden Mealie-Konfiguration verknüpft.
- Der Bridge-Schlüssel wird separat erzeugt und kann in den Optionen geändert werden.
- Jede Bridge-Anfrage muss `Authorization: Bearer <Bridge-Key>` enthalten.
- Der Mealie-Token bleibt ausschließlich in Home Assistant.
- Die Schnittstelle ist read-only. Es gibt keine Endpunkte zum Erstellen, Ändern oder Löschen von Rezepten.
- Die Bridge sollte nur im vertrauenswürdigen LAN oder über HTTPS erreichbar sein.
- Niemals Mealie-Token, Bridge-Schlüssel oder private Zugangsdaten committen.

## HTTP-API

Basis: `/api/mealie-tessera`

Alle Endpunkte benötigen den Bridge-Bearer-Schlüssel.

### Rezeptübersicht

`GET /api/mealie-tessera/recipes?page=1`

Optionale Filter:

- `search=<Suchtext>` – Mealie-Suche.
- `category=<Kategorie-ID>` – Einschränkung auf eine Kategorie.
- `page=<Seitennummer>` – Mealie-Seite.

Die Bridge fordert fünf Rezepte je Seite an (`PAGE_SIZE = 5`). Die Mealie-Antwort einschließlich ihrer Pagination-Metadaten wird weitergereicht. Relevante Felder:

| Feld | Bedeutung |
|---|---|
| `items` | Rezeptzusammenfassungen dieser Seite |
| `page` | aktuelle Mealie-Seite |
| `per_page` / `perPage` | Seitengröße (je nach Mealie-Antwort) |
| `total` | Anzahl der Treffer für die aktuelle Filterkombination |
| `total_pages` | Anzahl der Seiten für die aktuelle Filterkombination |

Die Tessera-Oberfläche muss die Filter bei jedem Seitenwechsel erneut mitsenden. Ein Filterwechsel setzt die Seite auf 1 zurück.

### Kategorien

`GET /api/mealie-tessera/categories`

Liefert die Kategorien aus Mealie. Die Kategorien werden nicht fest in Tessera hinterlegt, da sie sich im Mealie-Kochbuch ändern können. Tessera soll die Liste beim Öffnen bzw. Aktualisieren der Rezeptübersicht dynamisch laden.

### Rezeptdetails

`GET /api/mealie-tessera/recipe/{slug}`

Liefert ein einzelnes vollständiges Rezept. Details werden erst geladen, wenn ein Benutzer ein Rezept auswählt. Die strukturierten Zutatenfelder (z. B. Menge, Einheit und Lebensmittel) müssen erhalten bleiben; `display` ist zusätzlich für die reine Textdarstellung geeignet.

## Filter- und Paging-Verhalten

- Standardansicht: alle Rezepte, alphabetisch nach Namen.
- Kategorien: dynamische Liste aus Mealie; Einzelauswahl mit Eintrag **Alle Rezepte**.
- Suche und Kategorie dürfen kombiniert werden.
- Seitenwechsel behält Suche und Kategorie bei.
- Kategorie- oder Suchänderung setzt die Pagination auf Seite 1 zurück.
- Jede Seite liefert maximal fünf Rezepte an Tessera. Die Oberfläche kann mehrere Antworten sammeln, soll aber nicht ungefragt die gesamte Mealie-Datenbank laden.

## Fehlerverhalten

| HTTP-Status | Bedeutung |
|---|---|
| 200 | Anfrage erfolgreich |
| 400 | Ungültiger Parameter |
| 401 | Bridge-Schlüssel fehlt oder ist falsch |
| 404 | Unbekannter Endpunkt oder Rezept nicht gefunden |
| 502 | Mealie-Anfrage fehlgeschlagen |
| 503 | Verknüpfte Mealie-Integration nicht verfügbar |

## Entwicklungs- und Verifikationshinweise

Die Bridge verwendet interne Methoden des von Home Assistant eingesetzten `aiomealie`-Clients, weil die dortige Komfortmethode `get_recipes()` keine Seitennummer entgegennimmt. Damit wird dieselbe authentifizierte Session weiterverwendet.

Vor einem Release sind die Kategorien-Route und die Filterparameter gegen die konkret installierte Mealie-Version zu testen. Die lokale API-Dokumentation unter `https://<mealie-host>/docs` ist dafür maßgeblich. Falls die installierte Version abweichende Routen oder Parameter verwendet, muss die Bridge angepasst werden; Tessera soll keine Mealie-spezifischen API-Details kennen.
