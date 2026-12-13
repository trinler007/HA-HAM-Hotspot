# HAM-Radio Hotspot für Home Assistant

Eine lokale Integration für einen oder mehrere WPSD-Hotspots mit MMDVM Dual Hat. Sie liest die Last-Heard-API jedes Hotspots direkt aus. Ein optionaler Prozess auf WPSD nimmt lokale Sendeaufträge für POCSAG und private DMR-SMS an.

## Home Assistant einrichten

1. In HACS das Repository `trinler007/HA-HAM-Hotspot` als benutzerdefiniertes Repository der Kategorie **Integration** hinzufügen. Alternativ den Ordner `custom_components/dmr_hotspot` in das gleichnamige Verzeichnis unter `/config` kopieren. Home Assistant neu starten.
2. Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** nach **HAM-Radio Hotspot** suchen. Als Adresse beispielsweise `http://wpsd.local` oder die LAN-IP eintragen.
3. Für jeden weiteren Hotspot erneut eine Integration hinzufügen und einen eigenen Namen vergeben. Die Standardbezeichnung **DMR Hotspot** erzeugt bei einer frischen Einrichtung üblicherweise die Entitäts-IDs `sensor.dmr_hotspot_…`.
4. Das Abfrageintervall lässt sich unter **Konfigurieren** einstellen. Es beträgt standardmäßig fünf Sekunden.

Ab Home Assistant 2026.3 erscheint das gelbe **HOTSPOT**-Icon unter **Geräte & Dienste**. Die Integration liefert das Icon lokal über den von Home Assistant vorgesehenen `brand`-Ordner aus.

Getestete Schnittstelle für die Daten ist `GET /api/?limit=40&names=true&country=true`. Jeder Eintrag wird als eigenes Gerät angelegt und unabhängig abgefragt. Für die Anzeige genügt die native WPSD-API.

## Sensoren und Dashboards

- Pro Zeitschlitz gibt es **Current Caller** und **Last Caller**. Rufzeichen, Ziel, Quelle, Zeit und die übrigen vom Hotspot gelieferten Felder stehen in den Attributen.
- **Current Caller** wechselt mit dem Live-Stream beim Beginn und Ende des DMR-Rufs. Ohne Live-Stream folgt der Sensor dem jüngsten WPSD-API-Eintrag ohne Abschlussdauer innerhalb der letzten drei Minuten. Beim Polling können kurze Rufe direkt bei **Last Caller** erscheinen.
- **Last Caller** hält den letzten abgeschlossenen Ruf des jeweiligen Slots. Wenn er aus dem API-Fenster fällt, bleibt er bis zum nächsten Laden des Hotspot-Eintrags gespeichert.
- **POCSAG Last heard** zeigt die letzte POCSAG-Zeile aus WPSD. Manche WPSD-Versionen liefern hier nur eine allgemeine Sendeaktivität. RIC und Nachrichtentext stehen nur dann in WPSD selbst zur Verfügung, wenn dessen jeweilige Datenquelle sie liefert. Die Integration liest und speichert keine Nachrichtentexte aus dem Dashboard.
- BER und Temperatur erscheinen, sobald WPSD sie im JSON liefert. Welche Felder enthalten sind, hängt von der WPSD-Version ab.
- Die Entitätsnamen und der Domain-Name `dmr_hotspot` orientieren sich an der [Vorlage von rodgrech](https://github.com/rodgrech/WPSD-home-assistant). Die bestehende [WPSD Status Card](https://github.com/rodgrech/WPSD-Status-Card-Mod) kann dieselben Sensoren verwenden. Bei abweichenden Entitäts-IDs die Zuordnung in Lovelace anpassen. Eine vorhandene Installation mit dieser Domain beim Umstieg zuerst aus Home Assistant entfernen und danach die neue Integration einrichten. Die Konfigurationseinträge der Vorlage werden dabei neu angelegt.
- [Dual-Hat-Beispiel](examples/dual-hat.yaml) mit Home-Assistant-Standardkarten und [Status-Card-Beispiel](examples/wpsd-status-card.yaml) für die vorhandene Lovelace-Karte.

### Live Caller Board

Das Live Caller Board zeigt TS1 und TS2 nebeneinander und auf schmalen Displays untereinander. Ein aktiver Ruf wird hervorgehoben, und seine Dauer zählt vom WPSD-Zeitstempel hoch. Im Leerlauf steht pro Zeitschlitz der letzte abgeschlossene Ruf im Vordergrund. Darunter erscheint die letzte von WPSD gemeldete POCSAG-Aktivität. Rufzeichen, Name, Land, Ziel, Quelle, Dauer, Paketverlust und BER werden angezeigt, soweit die vorhandenen Sensoren diese Werte liefern.

Das Board verwendet bevorzugt die Länderangabe von WPSD. Ab Version 0.1.4 kann es bei DMR auch dann eine Flagge zeigen, wenn das Land in der API fehlt. Dazu prüft die Integration das Rufzeichen gegen die lokal enthaltene [DXCC-Präfixtabelle](https://github.com/k0swe/dxcc-json) und verwendet nur eine eindeutige Länderzuordnung. Die Flagge kennzeichnet in diesem Fall das aus dem Rufzeichen abgeleitete Land. Bei POCSAG wird eine Flagge angezeigt, wenn WPSD ein Land liefert. Die Bildvorlagen stammen aus [flag-icons 7.6.0](https://github.com/lipis/flag-icons/tree/v7.6.0) und stehen unter der [MIT-Lizenz](custom_components/dmr_hotspot/frontend/FLAGS-LICENSE.txt).

1. Integration auf Version 0.1.4 oder höher aktualisieren und Home Assistant neu starten.
2. Unter **Einstellungen → Dashboards → Ressourcen** die URL `/ham-radio-hotspot/caller-board.js` als **JavaScript-Modul** hinzufügen. Wenn Ressourcen per YAML verwaltet werden, dieselbe URL in `lovelace.resources` mit `type: module` eintragen.
3. Für eine eigene Vollbreitenansicht die Datei [live-caller-board.yaml](examples/live-caller-board.yaml) in den Rohkonfigurationseditor eines neuen Dashboards übernehmen. In einem vorhandenen Dashboard lässt sich die Karte auch einzeln im Karteneditor unter **Manuell** einfügen:

```yaml
type: custom:ham-radio-caller-board
title: Live Caller Board
entity_prefix: sensor.dmr_hotspot
```

Für einen weiteren Hotspot eine zweite Karte mit dem Präfix seiner Entitäten erstellen. Wenn die Entitäten individuell umbenannt wurden, können ihre IDs unter `entities` angegeben werden. Die Schlüssel sind `status`, `ts1_current`, `ts1_last`, `ts2_current`, `ts2_last` und `pocsag`.

Wenn nach einem Update bereits geladene Dashboard-Dateien weiterverwendet werden, die vorhandene Ressourcen-URL auf `/ham-radio-hotspot/caller-board.js?v=0.2.2` ändern und das Dashboard neu laden.

### Live-Übertragung vom Hotspot

Ab Version 0.2.0 kann der WPSD-Agent DMR-Rufbeginn, Rufende und gemeldete POCSAG-Aussendungen per Server-Sent Events an Home Assistant übertragen. Dafür die Integration **und** den [Agent auf dem Hotspot](agent/README.md#live-aktivität-per-push) aktualisieren. Bei bereits eingerichteter Agent-URL und gültigem Token startet die Verbindung automatisch. Die Karte verwendet dieselben Entitäten.

Im Statussensor zeigt `activity_update: push` an, dass Live-Ereignisse ankommen. Bei `poll` verwendet die Integration das konfigurierte Abfrageintervall. Solange Push läuft, dient die WPSD-API in größeren Abständen für zusätzliche Angaben wie den Stationsnamen.

### Talkgroup-Nummern und Namen

Ab Version 0.2.1 gibt es acht zusätzliche Sensoren pro Hotspot. Für **TS1** und **TS2** gibt es jeweils **Current Talkgroup ID**, **Current Talkgroup Name**, **Last Talkgroup ID** und **Last Talkgroup Name**. Das [Dual-Hat-Beispiel](examples/dual-hat.yaml) bindet alle acht Entitäten direkt ein. Das Live Caller Board zeigt ID und Name pro Zeitschlitz in einer eigenen Zeile und ergänzt während eines aktiven Rufs die Talkgroup des zuvor abgeschlossenen Rufs. Dafür nutzt es die Attribute `talkgroup_id` und `talkgroup_name` der vorhandenen Caller-Sensoren.

Die ID ist die auf dem Hotspot verwendete Nummer, bei WPSD-Rewrites also gegebenenfalls samt Netzpräfix. Der Name stammt aus der WPSD-API oder bei Push aus der zugehörigen lokalen Talkgroup-Liste. Für eigene oder umgeschriebene Gruppen lassen sich [lokale Aliase](agent/README.md#talkgroup-namen) hinterlegen. Bei privaten Rufen bleiben die Talkgroup-Sensoren leer. Ist nur die TG-Nummer bekannt, ist allein der Namenssensor leer.

Ab Version 0.2.3 fragt Home Assistant bei fehlenden Namen zusätzlich die lokale WPSD-Aktivitätstabelle ab. Dafür muss im WPSD-Dashboard **Display TG Names** aktiv sein, sofern das jeweilige Gerät den Schalter anbietet. Ein älterer Push-Agent kann dabei weiterlaufen. `talkgroup_lookup` am Statussensor zeigt nach dem Abruf `dashboard` bei mindestens einem gefundenen Namen, `no_names` bei einer Tabelle ohne Namen oder `unavailable` bei einem fehlgeschlagenen Abruf.

Ab Version 0.2.4 liest die Integration bei weiterhin fehlenden Namen auch das lokale WPSD Live Caller Board. Das Statusattribut `talkgroup_unresolved_ids` nennt die aktuell angezeigten TG-Nummern, für die nach dem Abgleich weiterhin ein Name fehlt. Ist die Liste leer, sind alle aktuell angezeigten Talkgroups benannt oder es wird gerade keine Talkgroup angezeigt.

Alternativ lassen sich unter **Geräte & Dienste → HAM-Radio Hotspot → Konfigurieren** Talkgroup-Aliase pro Hotspot hinterlegen. Sie haben Vorrang. Beispiel für BrandMeister Deutschland:

```text
262,Deutschland
2628,Bayern
```

## Lokal senden

Die [Anleitung für den WPSD-Agent](agent/README.md) beschreibt Installation, TLS und die DMR-Loopback-Konfiguration. Danach unter **Geräte & Dienste → HAM-Radio Hotspot → Konfigurieren** die Agent-URL und den zugehörigen Schlüssel für den jeweiligen Hotspot hinterlegen.

| Home-Assistant-Aktion | Ziel und Format |
| --- | --- |
| `dmr_hotspot.send_pocsag` | Numerische RIC, bis zu 160 druckbare ASCII-Zeichen, über `RemoteCommand 7642 page` |
| `dmr_hotspot.send_dmr` | Private DMR-ID, TS1 oder TS2, Motorola TMS/M-SMS, bis zu 123 UTF-16-Codeeinheiten |

Beide Aktionen bieten in **Entwicklerwerkzeuge → Aktionen** eine Hotspot-Auswahl. Beispiel für Skripte oder Automationen mit dynamisch ermittelter Eintrags-ID:

```yaml
- action: dmr_hotspot.send_pocsag
  data:
    config_entry_id: "{{ config_entry_id('sensor.dmr_hotspot_status') }}"
    ric: 123456
    message: "Test von Home Assistant"
- action: dmr_hotspot.send_dmr
  data:
    config_entry_id: "{{ config_entry_id('sensor.dmr_hotspot_status') }}"
    destination: 1234567
    slot: 2
    message: "Test von Home Assistant"
```

Der optionale Antwortwert `status: submitted` bedeutet, dass `RemoteCommand` erfolgreich zurückkam oder alle DMR-Datagramme an MMDVMHost übergeben wurden. Der Empfang lässt sich am Pager bzw. Funkgerät prüfen. Der Sendeweg verwendet weder die DAPNET-API noch einen BrandMeister-Master.

## Prüfung und Lizenz

Die Tests laufen mit `python -m unittest discover -s tests -v`. Sie prüfen die Zuordnung beider Zeitschlitze, den lokalen POCSAG-Aufruf und den DMR-Encoder bytegenau gegen den Referenzvektor des MMDVMHost-Testprogramms. Den Funkbetrieb mit einem WPSD Dual Hat und Home Assistant bitte gemäß der Agent-Anleitung abnehmen.

GPL-3.0. Der DMR-Encoder ist ein Python-Port der Sendefunktionen von [Waypoint](https://github.com/KN4OQW/waypoint/tree/6358a67a919f6b0f83c00219983bea6ea49a0c9c/internal/dmrdata), die auf dem [MMDVM-Host](https://github.com/g4klx/MMDVM-Host) aufbauen. Das Entitätsmapping orientiert sich an [WPSD-home-assistant](https://github.com/rodgrech/WPSD-home-assistant). Der Referenzvektor stammt aus dem Waypoint-Testbestand. Siehe [LICENSE](LICENSE).

