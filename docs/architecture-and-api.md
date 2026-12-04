# Mealie Tessera Bridge – native Home-Assistant-Schnittstelle

## Ziel

Die Bridge ist eine native Home-Assistant-Custom-Integration. Tessera kommuniziert über den Home-Assistant-Command-Kanal mit drei freigegebenen Response-Services. Zusätzlich stellt die Integration eine persistente Switch-Entität `Kochmodus` bereit. Es gibt keinen eigenen HTTP-Endpunkt.

Tessera benötigt und kennt weder Mealie-IP/Hostname noch Mealie-URL, Mealie-API-Token oder einen separaten Bridge-Schlüssel.

## Architektur

| Komponente | Aufgabe |
|---|---|
| Mealie | Quelle für Rezepte, Kategorien, Suche und Rezeptdetails |
| Offizielle HA-Mealie-Integration | Verwaltet Serververbindung, Authentifizierung und API-Client |
| Mealie Tessera Bridge | Registriert lesende HA-Response-Services, stellt den HA-Schalter `Kochmodus` bereit und bereitet kompakte Antworten auf |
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

Die drei Rezept-Services sind read-only und liefern Response-Daten zurück. Zusätzlich stellt die Integration die Switch-Entität `Kochmodus` bereit.

### `mealie_tessera_bridge.get_recipes`

Eingaben:

- `page`: Seitennummer ab 1
- `search`: optionaler Suchtext
- `category`: optionale Kategorie-ID
- `exclude_categories`: optionale Liste von Kategorienamen, die vollständig ausgeschlossen werden sollen

#### Ausschluss von Kategorien

Das Plugin kann über die Tile-Option `exclude_categories` bis zu 16 Kategorienamen übergeben.
Der Abgleich erfolgt ohne Beachtung der Groß-/Kleinschreibung gegen die Kategorien
(`recipeCategory`) der Mealie-Rezeptlisten-Antwort. Ein Rezept wird ausgeschlossen,
sobald mindestens eine seiner Kategorien in der Ausschlussliste steht.

Bei aktivem Ausschluss lädt die Bridge die Rezept-Kurzdatensätze vollständig,
wendet zuerst den optionalen Such- und Kategorie-Filter sowie anschließend die
Ausschlussliste an und berechnet erst danach Seitenzahl und Gesamtzahl. So bleiben
die von Tessera angeforderten Vierer-Seiten vollständig und die Gesamtzahl bezieht
sich auf die tatsächlich sichtbaren Rezepte. Die vollständige gefilterte Liste wird
für 30 Sekunden zwischengespeichert, damit die parallelen Seitenabfragen von Tessera
nicht jedes Mal erneut die gesamte Mealie-Liste abrufen. Ohne Ausschlussliste bleibt
der bisherige direkte Seitenabruf erhalten.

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

Eingabe: optional `exclude_categories` (Liste von Kategorienamen, max. 16; Groß-/Kleinschreibung wird ignoriert). Die Bridge nimmt nur Kategorien auf, denen mindestens ein Rezept zugeordnet ist, das nach Anwendung des Negativfilters und der Tessera-Sichtbarkeitsregel (`extras.show_tessera`) sichtbar bleibt. Kategorien ohne ein solches Rezept werden ebenfalls ausgeblendet. Die Rezeptdaten werden dafür vollständig seitenweise geprüft; Kategorieantworten werden 30 Sekunden zwischengespeichert. Antwort:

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

## Kochmodus-Schalter

Die Bridge legt eine echte Home-Assistant-Switch-Entität mit dem Namen **Kochmodus** an. Ihr Zustand wird in Home Assistant verwaltet und über `RestoreEntity` nach einem Neustart wiederhergestellt (Standard bei erstmaliger Einrichtung: AUS). Tessera kann den Zustand über die Switch-Domain lesen und mit `switch.turn_on` bzw. `switch.turn_off` ändern. Home-Assistant-Automationen können dieselbe Entität verwenden, etwa zum automatischen Ausschalten nach einer Stunde oder zu einer festen Uhrzeit.

**Wichtig: Der Schalter bewirkt für sich allein noch keine automatische Display-Steuerung.** Ohne eine selbst eingerichtete Home-Assistant-Automation ist er lediglich ein manuell schaltbarer, persistenter Zustand. Er startet keinen Timer und unterdrückt weder Bildschirmschoner noch Navigation oder den Wechsel zur Startansicht. Erst eine Automation legt fest, was beim Einschalten, Ausschalten oder nach einer bestimmten Zeit passieren soll. Der Schalter stellt dafür den gemeinsamen Zustand bereit; Tessera zeigt diesen Zustand an und kann ihn ändern.

Damit der Schalter in der Rezept-Detailansicht funktioniert, muss die Entität explizit dem Plugin-Tile zugeordnet werden. Dass der Schalter unter dem Bridge-Gerät in Home Assistant → Einstellungen → Geräte & Dienste → Mealie Tessera Bridge → Steuerung sichtbar ist, reicht allein nicht aus.

1. In der Tessera-App den Layout-Editor öffnen.
2. Das Tile **Mealie Recipe Browser** bearbeiten.
3. Im Feld **Entity** die Bridge-Entität **Kochmodus** auswählen. Der Plugin-Manifest-Eintrag `domains: [switch]` stellt dafür den Switch-Entity-Picker bereit.
4. Layout speichern und mit dem Display synchronisieren.
5. Ein Rezept öffnen. Der Status muss **AUS** oder **EIN** anzeigen. **HA fehlt** bedeutet, dass beim Plugin kein gültiger Switch-Zustand angekommen ist.

Der konkrete Entity-ID-Text wird von Home Assistant aus dem Config-Entry erzeugt und kann installationsabhängig sein. Deshalb im Picker anhand des Namens **Kochmodus** auswählen und keine feste Entity-ID voraussetzen.

Wenn die Entität zugewiesen ist, liest Tessera deren Zustand. Eine Änderung durch eine HA-Automation wird über die Entity-Aktualisierung an das Plugin weitergereicht. Ein Tap auf den Toggle ruft `switch.turn_on` bzw. `switch.turn_off` für genau diese Entität auf. Der lokale UI-Zustand wird nicht unabhängig gespeichert.

### Beispielautomation: Kochmodus nach einer Stunde ausschalten

Die Entity-ID muss in der Automation durch die in deiner Home-Assistant-Installation angezeigte ID ersetzt werden:

```yaml
alias: Kochmodus nach einer Stunde ausschalten
triggers:
  - trigger: state
    entity_id: switch.mealie_tessera_bridge_kochmodus
    to: "on"
    for: "01:00:00"
actions:
  - action: switch.turn_off
    target:
      entity_id: switch.mealie_tessera_bridge_kochmodus
mode: restart
```

Alternativ kann eine zeitgesteuerte Automation den Schalter jeden Tag zu einer festen Uhrzeit ausschalten. Beide Varianten ändern dieselbe HA-Entität; Tessera übernimmt den neuen Zustand automatisch.

## Tessera-Berechtigungen

Das Plugin deklariert ausschließlich diese HA-Kommandos:

- `call_service:mealie_tessera_bridge.get_recipes`
- `call_service:mealie_tessera_bridge.get_categories`
- `call_service:mealie_tessera_bridge.get_recipe`
- `switch.turn_on` und `switch.turn_off` für den Kochmodus
- Der Tile-Manifest-Eintrag `domains: [switch]` bindet den Zustand der ausgewählten Switch-Entität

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
