# ntfy · Veröffentlichungen, Sicherungen und Downloadverlauf

Die Prüfungen lesen Metadaten. Books & Audio erstellt Meldungen im zentralen ntfy-Versand. Der Versandmodus, die Kategorie und der Rhythmus werden dort eingestellt. Es erfolgt kein automatisches Update, kein Neustart und keine Änderung an den überwachten Anwendungen.

## Veröffentlichungen einrichten

| Quelle | Ziel | Tag | Wirkung |
| --- | --- | --- | --- |
| GitHub-Releases | `owner/repo` | `v2.*` | Veröffentlichte Releases der zweiten Reihe. Vorabversionen sind optional. |
| Git-Tags | `owner/repo` | `prod-*` | Neue passende Tags oder geänderte Commit-Zuordnungen. Git-Tags besitzen kein Release-Kennzeichen für Vorabversionen. |
| Docker Hub | `alpine` | `latest` | Manifeständerungen für `docker.io/library/alpine:latest`. |
| Container Registry von GitHub | `ghcr.io/owner/image` | `beta` | Manifeständerungen des öffentlichen Beta-Tags. |

Bei GitHub bedeutet ein leeres Muster `*`. Der Vergleich beachtet Groß- und Kleinschreibung. `?` steht für ein Zeichen, `[1-3]` für eine Ziffer aus diesem Bereich. Ein GitHub-Token ist optional. Bei Zugriff auf private Repositories kann der Repository-Name zusammen mit dem Tag in der gewählten ntfy-Kategorie erscheinen. Dafür nur passende geschützte Empfänger verwenden.

Beim ersten Abruf speichert der Release-Monitor den Ausgangsstand. Ein leeres Repository gilt als gültiger Ausgangsstand. Bei mehreren Änderungen gibt es höchstens fünf Einzelmeldungen und eine Zusammenfassung. Pro Prüfung werden bis zu zwei Seiten mit jeweils 100 Einträgen in der vom Anbieter gelieferten Reihenfolge berücksichtigt. Filter gelten innerhalb dieses Fensters. Bei weiteren Seiten weist die Zusammenfassung auf die Begrenzung hin. Einträge außerhalb des Fensters können unentdeckt bleiben. Bis zu 400 bereits beobachtete Treffer werden wiedererkannt.

Der Abruf verwendet für jede GitHub-Seite getrennt den ETag. HTTP 304 verwendet nur den zugehörigen gespeicherten Stand. Entwürfe werden ignoriert. Ändert sich eine Vorabversion zur stabilen Veröffentlichung, wird sie beim Filter für stabile Releases erstmals sichtbar. Das Modul berücksichtigt `Retry-After`, `X-RateLimit-Reset` bei ausgeschöpftem Kontingent sowie `X-Poll-Interval`. Bei einem fehlgeschlagenen Abruf bleibt der bisherige Stand bestehen. Eine verschobene Quelle muss in der Konfiguration korrigiert werden. Der Monitor folgt keinen Umleitungen.

Die Funktion `poll("image", …)` prüft per HTTP HEAD den Digest eines konkreten Tags. Der Standard-Tag ist `latest`. Eine Änderung kann auch nur eine andere Plattform betreffen. Beim Vergleich mit freigegebenem lokalem Inventar liest `compare_image` bis zu zwei Manifest-JSONs und prüft deren SHA-256-Digests. Der Abgleich berücksichtigt Betriebssystem, Architektur sowie bei Bedarf die Plattformvariante. Bei unbekannter oder mehrdeutiger Plattform schlägt die Prüfung kontrolliert fehl. Eine installierte Image-ID wird mit der Konfigurations-ID verglichen. Ohne installierte ID gelten bekannte Repository- oder Plattform-Digests. Ein einzelnes Manifest ohne Plattformindex liefert selbst keine nachprüfbare Architektur. Der Monitor lädt weder Konfigurationsblobs noch Image-Layer. GitHub-API-Tokens gehen nur an `api.github.com`. Bei Bedarf fragt der Monitor ein anonymes, auf den gewählten Repository-Pfad beschränktes Lesetoken direkt bei `auth.docker.io` oder `ghcr.io` an. Angaben über andere Anmeldeziele in Serverantworten werden ignoriert.

### Feste Docker-Versionen überwachen

Bei Docker Hub und GHCR lässt sich neben dem Manifest eines festen Tags auch die Versionsreihe überwachen. Ausgehend von `v3.7.1-alpine` berücksichtigt Books & Audio beispielsweise `v3.10-alpine` und `v4.0.0.1-alpine`. Tags ohne das führende `v`, mit anderem Suffix oder mit `alpha`, `beta`, `rc`, `dev` oder `nightly` bleiben in diesem Beispiel außen vor. Präfix und Suffix müssen einschließlich Groß- und Kleinschreibung genau übereinstimmen. Zulässig sind zwei bis vier Zahlenfelder mit Punkten dazwischen, optionalem kleinem `v` und optionalem Bindestrich-Suffix, das mit einem Buchstaben beginnt. Der Vergleich wertet fehlende Zahlenfelder als Null. `3.7` und `3.7.0` sind damit gleichwertig. Auch höhere Hauptversionen werden gemeldet. Eine einzelne Tag-Liste trifft keine Aussage darüber, ob für die neuere Version ein Image für die lokale Prozessorarchitektur vorliegt.

Die erste vollständige Prüfung zeigt die höchste verfügbare Version der Variante und speichert sie als Ausgangsstand. Später gibt es je Prüfung höchstens eine Meldung, wenn die höchste Version sowohl den eingestellten Tag als auch den bisherigen Höchststand übersteigt. Verschwindet ein bereits gemeldeter Tag und wird erneut veröffentlicht, bleibt die Meldung aus. Nach einem Wechsel des Ziels oder Tags beginnt der Vergleich mit einem neuen Ausgangsstand.

`stable` liest über [OCI tags/list](https://github.com/opencontainers/distribution-spec/blob/main/spec.md#listing-tags) ausschließlich öffentliche Tag-Namen. Seitenwechsel sind an die angefragte Registry, das Repository und den letzten geprüften Tag gebunden. Ohne Verweis auf die Folgeseite prüft der Monitor bei einer vollen Seite selbst die nächste Seite. Das Limit liegt bei 40 Seiten mit jeweils höchstens 500 Einträgen, insgesamt 10.000 Tags und einem Zeitbudget von 24 Sekunden pro Versionsprüfung. Bei nicht auflösbaren Seitenwechseln, wiederholten Einträgen, fehlenden Leserechten oder Überschreitung der Limits erscheint ein Prüfproblem. Der letzte vollständige Versionsstand bleibt erhalten. Der Vergleich verändert keine Compose-Dateien.

## Kopia und SABnzbd auf dem Host freigeben

Beide Abfragen erfordern den eingerichteten Hostdienst mit `ntfy_host35.py` und `ntfy_apps35.py`. Die folgenden Beispielwerte in die vorhandene Hostkonfiguration einfügen. Bestehende Einträge in `enabled` und weitere Abschnitte beibehalten. Pfade gelten auf dem Host. Die GUI kann Freigaben, Dateipfade oder Containerbefehle nicht setzen.

```json
{
  "ntfy35": {
    "enabled": ["kopia", "sabnzbd"],
    "kopia": {
      "container": "kopia",
      "sources": {"/source/example": "Daten"},
      "retired": []
    },
    "sabnzbd": {
      "url": "http://127.0.0.1:8080/api",
      "api_key_file": "/etc/books-audio/sabnzbd.key",
      "include_names": false
    }
  }
}
```

**Kopia.** Der Host nutzt `kopia snapshot list` im benannten Container. Die Zuordnung `sources` erlaubt lesbare Bezeichnungen und begrenzt die überwachten Quellen. Bei gleichnamigen Pfaden auf verschiedenen Rechnern die Form `benutzer@rechner:/pfad` mit jeweils eigener Bezeichnung wählen. Ohne Zuordnung erscheinen pseudonyme Namen. Pfade und Benutzernamen bleiben auf dem Host. Als Filter für die GUI dienen die angezeigten Bezeichnungen.

Der Standardwert für das höchste zulässige Alter beträgt 48 Stunden. Der Bereich reicht von 1 bis 720 Stunden. Nur vollständige Sicherungen ohne Fehler, ignorierte Fehler oder fehlgeschlagene Dateien erneuern den Stand. Reine Zwischenstände mit der Kennzeichnung `checkpoint` zählen weder als Erfolg noch als Fehler. Die erste Prüfung versendet keine alten Einzelereignisse. Fehlende oder überalterte Sicherungen lösen bereits zu Beginn einen einmaligen Alarm aus. Die nächste erfolgreiche Sicherung führt zur einmaligen Entwarnung. Die Altersermittlung nutzt den eingelesenen Bestand. Für einzelne Meldungen werden die 500 jüngsten Sicherungen betrachtet.

Stillgelegte Quellen lassen sich im Array `retired` oder einer über `retired_file` angegebenen JSON-Liste hinterlegen. Akzeptiert werden bekannte Pfade, vollständige Quellkennungen und Bezeichnungen. Für bereits verschwundene, automatisch erkannte Quellen deren angezeigte Bezeichnung verwenden. Bei einer bestehenden zentralen Sicherungsmeldung können folgende optionale Hostfelder doppelte Erfolge vermeiden.

| Feld | Inhalt |
| --- | --- |
| `receipt_file` | JSON-Objekt mit der exakten Snapshot-ID als Schlüssel und `enqueued_at` als Unix-Zeit im jeweiligen Unterobjekt. Eine Bestätigung gilt sieben Tage. |
| `running_file` | JSON mit `started` als Zeitstempel inklusive Zeitzone, `owner_pid` und `invocation_id`. |
| `unit` | Bestätigender systemd-Dienst, standardmäßig `stacks-backup.service`. |
| `summary_sources` | Liste der Pfade oder vollständigen Quellkennungen, für die der übergeordnete Lauf die Erfolgsmeldung übernimmt. |

Nur ein passender aktiver systemd-Lauf mit identischer Prozess- und Aufrufkennung stellt einen Erfolg bis zu sechs Stunden zurück. Ohne Einzelbestätigung wird der Erfolg danach gemeldet. Fehler werden sofort berücksichtigt.

**SABnzbd.** Der Betreiber stellt den vollständigen API-Schlüssel in einer eigenen regulären Datei mit Modus `0600` oder `0400` bereit. Eigentümer muss der Hostdienst oder root sein. Symbolische Links und mehrfach verknüpfte Dateien werden abgelehnt. Die Datei enthält ausschließlich den eigenen Schlüssel. Keine bestehenden Konfigurationsdateien oder Zugangsdaten anderer Programme eintragen.

Die URL muss auf den lokalen Rechner zeigen und auf `/api` enden. Bei direkter Docker-Anbindung `url` weglassen und `container` sowie `port` angeben. Die Standardwerte sind `sabnzbd` und `8080`. Bei mehreren Netzwerken mit `network` das zugehörige private Docker-Netz auswählen. Der Host liest den Betriebszustand und die Netzwerkadresse des Containers. Er sendet den Schlüssel im POST-Inhalt an das konfigurierte Ziel und folgt keinen Weiterleitungen.

Die Abfrage liest höchstens die letzten 200 Aufträge. Sie meldet neue Abschlüsse und Fehlschläge sowie einen später erfolgreichen Abschluss eines zuvor fehlgeschlagenen Auftrags. Kategorie-Namen dienen als Filter. Die erste Abfrage speichert nur den Ausgangsstand. Ohne `include_names` enthalten Meldungen eine pseudonyme Kennung. Mit dieser Option können einfache Auftragsnamen in der Meldung und beim Empfänger sichtbar werden. Detaillierte Fehlermeldungen, Zugangsdaten und Pfade werden nicht übernommen.

## Lokale Prüfung und Quellen

`test_releases35.py` und `test_ntfy_apps35.py` ersetzen Anbieter, Hostabfragen und HTTP-Verbindungen durch kontrollierte Testdaten. Die Hostprüfungen folgen den früheren Abläufen in `notify-apps.py`, insbesondere Plattformvergleich, Sicherungsalter, Einzelbestätigungen und Statuswechsel.

Die GitHub-Prüfungen folgen den offiziellen Beschreibungen für [Releases](https://docs.github.com/en/rest/releases/releases#list-releases), [Git-Tags](https://docs.github.com/en/rest/repos/repos#list-repository-tags) und [bedingte Abrufe sowie Abfragelimits](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api). Für Images gelten die [Docker Registry API](https://docs.docker.com/reference/api/registry/latest/), die [Registry-Anmeldung](https://docs.docker.com/reference/api/registry/auth/), die [GHCR-Dokumentation](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) und die [OCI Distribution Specification](https://github.com/opencontainers/distribution-spec/blob/main/spec.md#checking-if-content-exists-in-the-registry). Die Hostabfragen verwenden die dokumentierten Funktionen von [Kopia](https://kopia.io/docs/reference/command-line/common/snapshot-list/) und [SABnzbd](https://sabnzbd.org/wiki/advanced/api).

