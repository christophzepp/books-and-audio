# Import aus einer Meldung bestätigen

Unter **Wartung → Meldungen → Importe aus Benachrichtigungen prüfen** bleiben die normalen Vorschau-Links sieben Tage gültig. Du meldest dich in Books & Audio an und bestätigst die angezeigte Zuordnung. Ohne Kanal erfolgt kein Versand. Die zusätzlichen Direktentscheidungen sind zunächst deaktiviert.

## Direktentscheidungen einschalten

1. Richte eine HTTPS-Adresse mit gültigem Zertifikat, passendem `ADMIN_ALLOWED_HOSTS` und `ADMIN_COOKIE_SECURE=1` ein. Die externe Adresse muss exakt zum Hostnamen und gegebenenfalls Port im Host-Header passen. Ein administrativer Zugriff aus dem Internet ist für die beiden Rückmeldewege nicht nötig. Gib nur die benötigte POST-Route über den Proxy frei. Schließe dabei die Aktionsheader, Nachrichteninhalte und Zugangsdaten von Protokollen aus.
2. Speichere einen eigenen Meldekanal und wähle ihn zusätzlich für Importmeldungen aus. Der Zielhost muss in `BA22_NOTIFY_HOSTS` enthalten sein. Ein Versandtest ist über den gespeicherten Kanal möglich.
3. Trage unter **Direkt in ntfy oder Discord entscheiden** die internen Kanalnamen aus Books & Audio ein. Prüfe den Empfängerkreis. Die Meldungen enthalten Titel, Zuordnung und bei erfolgreicher Vorschau Dateianzahl und Ziele. Bestätige die Datenweitergabe und die Erlaubnis zur Entscheidung. Speichere die Berichte. Nach Änderungen an den Kanälen musst du die Einwilligung erneut auswählen.
4. Zum Abschalten die Liste der Direktkanäle leeren und speichern. Beim Speichern oder Wiederherstellen der Meldeeinstellungen werden ausstehende Direktfreigaben ungültig. Eine bereits übermittelte Kopie lässt sich dadurch nicht zurückholen.

### ntfy

Nutze pro Kanal ein privates, gegen fremde Leser geschütztes Thema mit HTTPS und Token- oder Passwortanmeldung. Die veröffentlichten [HTTP-Schaltflächen von ntfy](https://docs.ntfy.sh/publish/#send-http-request) enthalten eine einmalige Berechtigung. **Alle Leser des Themas und Personen mit Zugriff auf die vollständige Nachricht könnten damit fünf Minuten lang entscheiden.** Auch der Betreiber des Benachrichtigungsservers kann die Nachricht einsehen. Die Anmeldung beim Senden belegt keine Lesesperre. Prüfe die Leserechte deshalb am ntfy-Server. Falls das Thema geteilt wird, verwende nur die normalen Vorschau-Links.

Das Empfangsgerät benötigt Zugriff auf `/api/import-decision/ntfy`. Der Client muss POST mit leerem Inhalt und dem Header `X-BA-Decision` unterstützen. Die zusätzliche Schaltfläche „Ansehen“ öffnet weiterhin die Vorschau. Bei rein lokalem Betrieb kann das Gerät dafür beispielsweise im Heimnetz sein.

### Discord

Richte einen [Webhook einer eigenen Discord-Anwendung](https://docs.discord.com/developers/resources/webhook#execute-webhook) auf einem privaten Kanal ein. Normale Webhooks unterstützen die Direktentscheidung nicht. Trage die Anwendungs-ID, die numerische Kanal-ID, die Benutzer-ID der berechtigten Person und den öffentlichen Prüfschlüssel der Anwendung ein. Verwende die Webhook-Adresse ohne Zusatzparameter. Books & Audio prüft vor dem Versand, ob der Webhook zur eingetragenen Anwendung und zum Kanal gehört.

Speichere in der Discord-Anwendung die HTTPS-Adresse mit dem Pfad `/api/import-decision/discord` als Interaktionsendpunkt. Discord muss diesen Pfad erreichen können. Books & Audio prüft die [Signatur der unveränderten Anfrage und den Zeitstempel](https://docs.discord.com/developers/interactions/overview#setting-up-an-endpoint). Für eine Entscheidung müssen außerdem Benutzer, Kanal, Anwendung, Webhook und Aktion übereinstimmen. Bots können keine Entscheidung abgeben.

## Was nach der Auswahl geschieht

„Importieren“ erscheint bei einer vollständigen, kurzen Vorschau im freigegebenen Medienfenster. Große oder mehrdeutige Pakete überprüfst du in der Oberfläche. Die Direktentscheidung gilt höchstens fünf Minuten. Der erste eingereihte Auftrag legt die Auswahl für diesen Vorschlag kanalübergreifend fest. Ein Klick reserviert die Entscheidung. Der tatsächliche Import ist erst nach der Rückmeldung des Zielsystems belegt.

Der Worker prüft Vorschlag, Konto, Dateien, Ziele, Zeitfenster und Freigabe erneut. Geänderte Zuordnungen oder eine abgelaufene Berechtigung stoppen die Übergabe. Für Sonarr, Radarr und Readarr werden ausschließlich geprüfte Kopierimporte ohne Überschreiben übermittelt. Bei Lidarr muss ein geprüfter Musikauftrag mit derselben Ausgabe vorliegen. Die regulären Voraussetzungen einschließlich Testimport gelten weiter. „Ablehnen“ setzt den lokalen Prüfstatus. Keiner der beiden Knöpfe löst eine Löschung aus.

Die Tests in `test_direct25.py` verwenden lokal erzeugte Signaturen, Testnachrichten und einen simulierten Medienserver. Bei der Entwicklung wurden keine Nachrichten an private Kanäle versandt.
