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

#### Tessera-Rezeptfilter über Mealie-Extras

Ein Rezept wird nur dann aus der Tessera-Übersicht ausgeblendet, wenn sein API-Extra
`show_tessera` ausdrücklich auf `false` gesetzt ist. Mealie speichert Extras je nach
Eingabe als Textwert; daher werden sowohl der JSON-Boolean `false` als auch der
Textwert `"false"` (ohne Beachtung der Groß-/Kleinschreibung und mit Leerzeichen-
Normalisierung) als Ausblenden interpretiert. `true`, ein fehlender Schlüssel oder
ein anderer Wert lassen das Rezept sichtbar. Das Rezept bleibt in Mealie und der
Wochenplanung unverändert erhalten.

Die Mealie-Rezeptlisten-Antwort enthält keine Extras. Die Bridge prüft deshalb bei
jedem Eintrag die vollständigen Rezeptdaten über den bereits authentifizierten
Mealie-Client. Das Ergebnis wird pro Client und Rezept zwischengespeichert. Wenn
Mealie in der Listen-Antwort ein Änderungsdatum liefert, wird der Cache bei einer
Rezeptänderung automatisch erneuert; falls kein Änderungsdatum verfügbar ist,
läuft der Cache nach fünf Minuten ab. Bei einem Fehler beim Prüfen bleibt das
Rezept sichtbar, damit ein vorübergehender Mealie-Fehler keine Rezepte versteckt.

Antwort:

```json
{
  "items": [
    {"id": "recipe-slug", "name": "Rezeptname", "seconds": 1800, "servings": 4}
  ],
  "page": 1,
  "per_page": 4,
  "total": 120,
  "total_pages": 24
}
```

Eine Antwort enthält maximal vier Rezepte. Tessera fragt mehrere Seiten separat ab und kann bis zu 24 Einträge auf der Auswahlseite darstellen. Filter werden bei jeder Seitenabfrage erneut übergeben.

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

Eingaben: `slug`, optional `chunk` (nullbasiert, Standard 0) und optional `servings` (Ziel-Portionszahl, 0,5 bis 200).

Antwortfelder:

- `time`: Zubereitungszeit in Sekunden
- `serv`: angeforderte Portionszahl
- `base_serv`: ursprüngliche Portionszahl aus Mealie
- `parts`: Liste kurzer Textfragmente mit `kind` (`i` Zutat, `g` Zutatenüberschrift, `s` Zubereitungsschritt, `h` Schrittüberschrift), `index`, `text` und `last`
- `more`: `true`, wenn weitere Fragmentpakete existieren

Die Bridge liest die strukturierten Zutaten aus Mealie. Bei Angabe von `servings` werden numerische Mengen mit `Zielportionen / Originalportionen` skaliert und mit Brüchen bzw. Dezimalzahlen formatiert. Nicht geparste oder nur teilweise erkannte Freitext-Zutaten bleiben unverändert, sofern keine verwertbare Menge plus Einheit oder Zutat vorliegt. Die gespeicherten Rezeptdaten in Mealie werden nie verändert. Zubereitungstexte werden unverändert übernommen. Da Tessera einzelne Textfelder auf 48 Bytes begrenzt und Antworten insgesamt nur ungefähr 3 KB groß sein dürfen, teilt die Bridge lange Einträge an UTF-8-Zeichengrenzen in maximal 48 Byte große Fragmente. Pro Antwort werden bis zu 16 Fragmente übertragen. Das Plugin setzt die Fragmente wieder zu vollständigen Zutaten und Schritten zusammen.

## Tessera-Berechtigungen

Das Plugin deklariert ausschließlich diese HA-Kommandos:

- `call_service:mealie_tessera_bridge.get_recipes`
- `call_service:mealie_tessera_bridge.get_categories`
- `call_service:mealie_tessera_bridge.get_recipe`

Es gibt keine `permissions.network`, keine Fetch-URLs und keine API-Token-Inputs. Tessera nutzt die native Home-Assistant-Verbindung der App. Die App begrenzt Command-Antworten; deshalb bleiben Rezeptlisten bei vier Einträgen pro Aufruf und die Detailantworten kompakt.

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
