# Books & Audio 0.1.0-beta.24

## Floppy-Lesebelege bei geänderter Audio-Adresse

Wenn Floppy nach der Zustellung eine andere Audio-Adresse gespeichert hat, konnte eine bereits gehörte Folge in Books & Audio weiter als offen erscheinen. Für den Lesebeleg kann Books & Audio die Folge jetzt anhand ihrer eindeutigen Kennung (GUID) im selben Podcast-Feed zuordnen. Konto, Importposition, Hörzeitpunkt und Hörstand in Sekunden werden gesondert geprüft.

Bei mehrdeutigen Kennungen bleibt die Prüfung offen. Der Lesebeleg gibt keine Adressänderung frei und verändert den Hörverlauf nicht.

Ändert ein Feed nachträglich die Laufzeit, prüft Books & Audio einen bereits bestätigten Abschluss anhand der damals gesendeten Sekunden. Dafür müssen Folge, Hörposition, Zeitpunkt und Empfangsbestätigung weiterhin übereinstimmen.

## Update von Beta 23

Aktualisiere den bestehenden Stack über [Dockge](DOCKGE.md) auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.24` oder über den Tag `beta`. Behalte die bestehenden Pfade, Schlüssel und Importpositionen bei.

Bisherige [Floppy-Lesebelege](TRACKING.md#floppy-lesebeleg) bleiben lesbar. Für den Abgleich über die Folgenkennung führe den vorhandenen Host-Helfer `floppy_snapshot_host.py` erneut aus oder warte auf den nächsten geplanten Export. Er liest die Floppy-Datenbank schreibgeschützt aus. Ein erneuter Import ist dafür nicht erforderlich.
