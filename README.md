# HAM-Radio Hotspot für Home Assistant

Eine lokale Integration für einen oder mehrere WPSD-Hotspots mit MMDVM Dual Hat. Sie liest die Last-Heard-API jedes Hotspots direkt aus. Ein optionaler Prozess auf WPSD nimmt lokale Sendeaufträge für POCSAG und private DMR-SMS an.

## Home Assistant einrichten

1. In HACS das Repository `trinler007/HA-HAM-Hotspot` als benutzerdefiniertes Repository der Kategorie **Integration** hinzufügen. Alternativ den Ordner `custom_components/dmr_hotspot` in das gleichnamige Verzeichnis unter `/config` kopieren. Home Assistant neu starten.
2. Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** nach **HAM-Radio Hotspot** suchen. Als Adresse beispielsweise `http://wpsd.local` oder die LAN-IP eintragen.
3. Für jeden weiteren Hotspot erneut eine Integration hinzufügen und einen eigenen Namen vergeben. Die Standardbezeichnung **DMR Hotspot** erzeugt bei einer frischen Einrichtung üblicherweise die Entitäts-IDs `sensor.dmr_hotspot_…`.
4. Das Abfrageintervall lässt sich unter **Konfigurieren** einstellen. Es beträgt standardmäßig fünf Sekunden.

Getestete Schnittstelle für die Daten ist `GET /api/?limit=40&names=true&country=true`. Jeder Eintrag wird als eigenes Gerät angelegt und unabhängig abgefragt. Für die Anzeige genügt die native WPSD-API.

## Sensoren und Dashboards

- Pro Zeitschlitz gibt es **Current Caller** und **Last Caller**. Rufzeichen, Ziel, Quelle, Zeit und die übrigen vom Hotspot gelieferten Felder stehen in den Attributen.
- **Current Caller** folgt dem jüngsten WPSD-Eintrag, solange dieser keine Abschlussdauer meldet und höchstens drei Minuten alt ist. Die API arbeitet mit einem Abfrageintervall. Kurze Rufe können daher direkt bei **Last Caller** erscheinen.
- **Last Caller** hält den letzten abgeschlossenen Ruf des jeweiligen Slots. Wenn er aus dem API-Fenster fällt, bleibt er bis zum nächsten Laden des Hotspot-Eintrags gespeichert.
- **POCSAG Last heard** zeigt die letzte POCSAG-Zeile aus WPSD. Manche WPSD-Versionen liefern hier nur eine allgemeine Sendeaktivität. RIC und Nachrichtentext stehen nur dann in WPSD selbst zur Verfügung, wenn dessen jeweilige Datenquelle sie liefert. Die Integration liest und speichert keine Nachrichtentexte aus dem Dashboard.
- BER und Temperatur erscheinen, sobald WPSD sie im JSON liefert. Welche Felder enthalten sind, hängt von der WPSD-Version ab.
- Die Entitätsnamen und der Domain-Name `dmr_hotspot` orientieren sich an der [Vorlage von rodgrech](https://github.com/rodgrech/WPSD-home-assistant). Die bestehende [WPSD Status Card](https://github.com/rodgrech/WPSD-Status-Card-Mod) kann dieselben Sensoren verwenden. Bei abweichenden Entitäts-IDs die Zuordnung in Lovelace anpassen. Eine vorhandene Installation mit dieser Domain beim Umstieg zuerst aus Home Assistant entfernen und danach die neue Integration einrichten. Die Konfigurationseinträge der Vorlage werden dabei neu angelegt.
- [Dual-Hat-Beispiel](examples/dual-hat.yaml) mit Home-Assistant-Standardkarten und [Status-Card-Beispiel](examples/wpsd-status-card.yaml) für die vorhandene Lovelace-Karte.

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

