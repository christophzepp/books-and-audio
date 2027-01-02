# Books & Audio 0.1.0-beta.73

## Änderungen

Die Nummern verweisen auf die 31 Befunde aus der Prüfung von Beta 72.

1. **Musikimport (1–5)**. Der automatische Import prüft die Freigabe auch bei Einzeldateien. Für Archivimporte gelten die Filter am tatsächlichen Ziel. Ein bestätigter Folgeauftrag kann eine veraltete Sperre nach Prüfung der Aufnahme und des Index ablösen. Eine erneute Bestätigung derselben Datei erhält den ursprünglichen Zeitbeleg. Geprüfte WAV-Arbeitskopien können in den Papierkorb. Die Upload-Vorschau zeigt erkannte Lidarr-Ziele zur Auswahl.
2. **Benachrichtigungen (6–10)**. Jedes Thema bekommt einen eigenen Versandstatus. Ein Timeout lässt die übrigen Ziele weiterlaufen. Geänderte Prioritäten oder Tags verwerfen keine offenen Meldungen. Fortlaufende Nummern, normalisierte Ziele und Bestätigungen bleiben auch beim Kürzen des Verlaufs wirksam.
3. **Nachtlauf und Überwachung (11–13)**. Der Nachweis des NeutArr-Nachlaufs gehört zu seinem ursprünglichen Lauf. Die zentrale Prüfung wertet weitere Befunde des Wächters aus. HTTP 503 gilt weiter als Störung.
4. **Katalog und Hörspiele (14–17)**. Widersprüchliche Ausgaben bleiben auch bei gleicher ASIN getrennt. Eine neue Referenz oder die bloße Erreichbarkeit eines Dienstes schließt keine ungeklärten Titel. Der Organizer erkennt doppelte Zielpfade.
5. **Podcasts (18–20)**. MinusPod prüft die Bindung an die Quelle erneut. PinePods berücksichtigt den Kontowechsel. Bestätigte Zustellungen an Floppy können die zugehörige Warnung aufheben.
6. **Dienstprüfungen (21–23)**. Entwarnungen bei der Buch- und Musiksuche erfordern einen erfolgreichen Abruf. DAV unterscheidet Anzahl und Inhalt. LiveTV prüft die Auflösung auch beim Abruf einer Wiedergabeliste.
7. **KI und Einstellungen (24–28)**. Blockierte Diagnosen reagieren auf Preis- und Budgetänderungen. Die KI erhält eine Unterscheidung der betroffenen Vorgänge. Die Podcast-Vorschau zählt Podcast-Sperren. Der Einstellungsvergleich erfasst KI-Freigabe und Importintervall und unterscheidet sie vom laufenden Scan.
8. **Zentrale Fallliste (29–31)**. Bei voller Liste bekommen weitere Fälle der Reihe nach einen Warteplatz. Bestätigte Entwarnungen erreichen auch den Rückstau. Beim Wechsel auf ein leeres Konto bleiben frühere Buchkonflikte als historisch erkennbar.

## Update

- Vor dem Wechsel den Stack, seine Datenbanken, Schlüssel und Zustandsverzeichnisse sichern. Bestehende Volumes und Zugänge beibehalten. Hinweise zum Update stehen in [Dockge](DOCKGE.md).
- Wer die geschützte Hostprüfung separat betreibt, sollte auch `host_probe22.py` aus diesem Stand übernehmen. Der neue Beleg `tail73` ordnet den NeutArr-Nachlauf über Mittag hinweg dem richtigen Lauf zu. Ein Container-Update ersetzt keine separat installierte Hostdatei. Zeitfenster und Ausführungsrechte bleiben unverändert.
- Eine unklare Versandantwort vor einem erneuten Senden am betroffenen Ziel prüfen. Das schützt vor doppelten Meldungen.

## Nachprüfung

Die Regressionstests in `test_music73.py`, `test_ops73.py`, `test_sync73.py`, `test_services73.py` und `test_central73.py` verwenden isolierte Testdaten und simulierte Gegenstellen. Sie erfordern keine produktiven Zugänge.
