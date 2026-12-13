# Lokaler Agent auf WPSD

Der Agent benötigt Python 3.10 oder höher. Er läuft unter einem unprivilegierten Benutzer. Ein Prozess bedient einen Hotspot und stellt Live-Aktivität sowie die lokalen Sendeaktionen bereit.

## Installation

1. Den Ordner `agent` aus diesem Repository nach `/opt/ha-ham-hotspot/agent` kopieren und die Dateien für Root schreibbar halten. Wo das WPSD-Dateisystem schreibgeschützt eingehängt ist, den für das Image vorgesehenen Schreibmodus für die Installation verwenden.
2. Für den systemd-Dienst die Datei [wpsd-hotspot-agent.service](wpsd-hotspot-agent.service) nach `/etc/systemd/system/` kopieren. Der Dienst verwendet einen temporären unprivilegierten Benutzer über `DynamicUser=yes`.
3. Mit `openssl rand -hex 32` einen individuellen Schlüssel erzeugen. In `/etc/wpsd-hotspot-agent.env` mit Modus `0600` die Zeile `WPSD_AGENT_TOKEN=...` eintragen. Der systemd-Manager liest die Datei und reicht den Schlüssel an den Prozess weiter.
4. Der Beispieldienst bindet an `127.0.0.1:8765`. Für Home Assistant auf einem anderen Gerät entweder einen HTTPS-Reverse-Proxy auf WPSD auf diesen Port weiterleiten oder im Dienst `--bind <WPSD-LAN-IP> --tls-cert <Zertifikat> --tls-key <Schlüssel>` ergänzen. Das Zertifikat muss zur Agent-URL passen und für Home Assistant vertrauenswürdig sein. Beim eingebauten TLS müssen Zertifikat und Schlüssel für den Dienstbenutzer lesbar sein. Unverschlüsseltes HTTP nur im dafür vorgesehenen vertrauenswürdigen Netz betreiben. Den Port für den HA-Rechner freigeben.
5. Mit `sudo systemctl daemon-reload` und `sudo systemctl enable --now wpsd-hotspot-agent` starten. Mit `sudo journalctl -u wpsd-hotspot-agent -n 40` prüfen, welche Sendewege verfügbar sind.
6. In Home Assistant unter den Optionen des Hotspots die Agent-URL, z. B. `https://wpsd-shack.example.lan:8765`, und den Schlüssel hinterlegen. Die Optionen prüfen den authentifizierten Endpunkt `/v1/capabilities`.

## Live-Aktivität per Push

1. Bei einer bestehenden Installation den vollständigen Ordner `agent` aus Version 0.2.0 oder neuer nach `/opt/ha-ham-hotspot/agent` übernehmen. Anschließend `sudo systemctl restart wpsd-hotspot-agent` ausführen. Die bestehende Service-Konfiguration mit HTTPS, Token und gegebenenfalls DMR-Ports weiterverwenden.
2. Der Agent liest standardmäßig `MMDVM-*.log` bzw. `MMDVMHost-*.log` unter `/var/log/pi-star`. Für abweichende Pfade `--activity-log /pfad/zur/datei-oder-zum-ordner` in `ExecStart` ergänzen. Der Dienstbenutzer braucht Leserechte an den Logdateien und Zugriff auf ihr Verzeichnis. Falls `journalctl -u wpsd-hotspot-agent` einen Zugriffsfehler meldet, die Gruppenrechte des Logs prüfen. Gehören die Logs beispielsweise zur Gruppe `adm` und sind für diese lesbar, kann ein systemd-Drop-in mit `SupplementaryGroups=adm` den Zugriff erlauben.
3. Falls ein Reverse-Proxy vorgeschaltet ist, die Antwort auf `/v1/activity` ohne Pufferung weiterreichen. Der Agent signalisiert dies mit `X-Accel-Buffering: no` und sendet alle fünf Sekunden einen Keepalive. Bei Nginx kann zusätzlich `proxy_buffering off;` für diesen Pfad gesetzt werden.
4. Nach dem Update der Home-Assistant-Integration den Statussensor öffnen und `activity_update: push` prüfen. Bei `poll` lässt sich mit dem authentifizierten Endpunkt `/v1/capabilities` und dem Agent-Journal prüfen, ob der Logzugriff funktioniert. `live_activity: true` bestätigt, dass der Agent eine Logdatei lesen kann.

Der Agent liefert den Start und das Ende aus den MMDVMHost-Logzeilen und beendet einen aktiven Ruf auch bei einem vom Host gemeldeten Timeout. Fehlt die Endzeile ganz, verwirft der Agent den aktiven Ruf nach drei Minuten. POCSAG wird angezeigt, wenn MMDVMHost die Aussendung ins Log schreibt. `--activity-log off` schaltet den Live-Stream auf dem jeweiligen Agent ab.

## Talkgroup-Namen

Ab Version 0.2.1 liest der Agent die DMRGateway-Konfiguration aus `/etc/dmrgateway` und die von WPSD bereitgestellten Talkgroup-Listen aus `/usr/local/etc`. Er verwendet die Liste des konfigurierten Primärnetzes und ordnet die üblichen WPSD-Rewrite-Präfixe den passenden Sekundärnetzen zu. Unterstützt sind BrandMeister, die erkannten DMR+-Varianten, SystemX und TGIF mit den jeweiligen WPSD-Listen. Abweichende Pfade lassen sich mit `--dmrgateway-config` und `--talkgroup-directory` angeben.

Eigene Namen oder abweichende Rewrite-Regeln können mit einer lokalen CSV-Datei abgedeckt werden. Standardpfad ist `/etc/wpsd-hotspot-talkgroups.csv`, ein anderer lässt sich mit `--talkgroup-aliases` angeben. Pro Zeile steht die vom Hotspot verwendete Nummer und der gewünschte Name. Ein Alias hat Vorrang vor den WPSD-Listen.

```csv
9,Lokal
2000262,Deutschland
```

Der Agent liest nur vorhandene lokale Dateien und fragt für die Namensauflösung keinen externen Dienst ab. Wenn die DMRGateway-Konfiguration für den Dienstbenutzer unlesbar ist, können Namen direkt als Aliase hinterlegt werden. Die CSV-Datei muss für den Dienstbenutzer lesbar sein.

## POCSAG

MMDVMHost muss POCSAG und Remote Control am lokalen Port 7642 aktiviert haben. Der von deinem WPSD-System bereits verwendete Aufruf lautet:

```sh
RemoteCommand 7642 page 123456 "Test von Home Assistant"
```

Der Agent sucht `RemoteCommand` im Dienst-PATH. Falls erforderlich, in `ExecStart` zusätzlich `--remote-command /absoluter/pfad/RemoteCommand` setzen. Der lokale Remote-Control-Port kann mit `--pocsag-port` eingestellt werden. Für den ersten Test ohne DAPNET den POCSAG-Funkmodus aktiv lassen und die Verbindung zum DAPNET-Gateway deaktivieren. Den Empfang auf der bereits in WPSD und am Pager abgestimmten Frequenz prüfen.

## DMR-SMS für den Dual Hat

Der Agent setzt auf die lokale UDP-Verbindung zwischen MMDVMHost und DMRGateway. Er verbindet beide Seiten weiterhin miteinander und sendet eigene DMR-SMS-Datagramme ausschließlich an MMDVMHost. Jede SMS ist eine private, unbestätigte M-SMS. Im Empfangsgerät den passenden Zeitschlitz und Motorola/M-SMS wählen. Bei AnyTone/BTECH muss der Kanal gegebenenfalls APRS-Empfang deaktiviert haben. Für Hytera H-SMS und andere SMS-Formate ist ein eigener Encoder erforderlich.

1. In WPSD ein Backup oder Profil der funktionierenden Konfiguration speichern. Das folgende Beispiel setzt die übliche lokale Gateway-Verbindung voraus. MMDVMHost lauscht auf `62032`, DMRGateway auf `62031`. Beide UDP-Adressen sind `127.0.0.1`.
2. Im Dienst an `ExecStart` die eigene lokale DMR-ID und den Color Code anhängen, z. B. `--dmr-source 1234567 --dmr-color-code 1`. Das Relay bindet standardmäßig hostseitig an `62033` und gatewayseitig an `62034`. Danach den systemd-Dienst neu laden und starten.
3. In der aktiven MMDVMHost-Konfiguration unter `[DMR Network]` den **Zielport** von `62031` auf `62033` setzen. Bei WPSD-Varianten mit `Type=Gateway` ist dies meist `RemotePort`. Aktuelle Upstream-Versionen verwenden `GatewayPort`. Enthält das WPSD-Image zusätzlich den Legacy-Schlüssel `Port` mit dem alten Gateway-Port, diesen Wert ebenfalls auf `62033` angleichen. Die lokale Bindung `LocalPort` bzw. `Local` bleibt bei `62032`. Der DMR-Netzwerkabschnitt muss für beide benutzten Slots aktiv sein.
4. In der aktiven DMRGateway-Konfiguration unter `[General]` `RptPort=62034` setzen. `LocalPort=62031` bleibt die Bindung von DMRGateway. Beide WPSD-Funkdienste neu starten. Ein funktionierendes lokales Relay empfängt danach normalerweise innerhalb weniger Sekunden ein Paket von MMDVMHost.
5. In Home Assistant `dmr_hotspot.send_dmr` mit eigener Ziel-ID, TS2 und einem kurzen Testtext auslösen. Danach TS1 separat testen. Für die Offline-Abnahme externe DMR-Verbindungen deaktivieren und den Empfang auf dem Funkgerät erneut prüfen. Der lokale UDP-Pfad bleibt aktiv. Bei einem belegten Zeitschlitz meldet der Agent nach kurzer Wartezeit einen Fehler.

Andere lokale Ports lassen sich mit `--host-port`, `--gateway-port`, `--host-bind` und `--gateway-bind` abbilden. Die Adresse `127.0.0.1` gehört auf allen vier UDP-Endpunkten dazu. Die Pins, Funkfrequenzen und der Duplex-Modus werden weiterhin in WPSD konfiguriert.

WPSD kann die Konfigurationsdateien beim Anwenden seiner Einstellungen neu schreiben. Nach einer Änderung in WPSD die beiden Zielports kontrollieren. Für den Rückbau `RemotePort` bzw. `GatewayPort` auf `62031` und `RptPort` auf `62032` stellen und MMDVMHost/DMRGateway neu starten. Anschließend den lokalen Agent-Dienst bei Bedarf deaktivieren.

Quellen zu den Ports und zur Funkkonfiguration [WPSD DMRGateway](https://manual.wpsd.radio/advanced/dmrgateway/) · [WPSD-Konfigurationsbeispiel](https://gist.github.com/sjdmd/93304aa113107fb2042398447d1a0774) · [Waypoint M-SMS](https://github.com/KN4OQW/waypoint/blob/6358a67a919f6b0f83c00219983bea6ea49a0c9c/docs/messages-api.md)

