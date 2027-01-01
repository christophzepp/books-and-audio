# Books & Audio 0.1.0-beta.61

## Automatische Bereinigung der Überwachung

Unter **ntfy → Prüfungen** lässt sich die Bereinigung für Docker, Systemdienste und Kopia getrennt ein- und ausschalten. Sie ist standardmäßig aktiv. Die aufklappbare Liste zeigt für jeden zurückgestellten Eintrag den Zeitpunkt und den Grund. Die Funktion verändert ausschließlich die Überwachung. Alle Container, Sicherungen und Zeitpläne bleiben erhalten.

* **Docker** prüft entfernte Testinstanzen anhand von Projekt, Dienst und Containername. Für entfernte reguläre Dienste und nie gestartete Instanzen ist ein geprüfter Bestandsnachweis für die konkrete Container-ID erforderlich. Nie gestartete Container bleiben im Docker-Inventar sichtbar.
* Die Prüfung für **Systemdienste** erkennt abgeschlossene temporäre Nachhol- und Prüfaufträge. Ein fehlgeschlagener Dienst bleibt bis zu seiner Rückkehr auffällig. Bei Docker und Systemdiensten müssen zwei getrennte, vollständige Beobachtungen übereinstimmen.
* **Kopia** trennt historische Einzelquellen von laufenden Sicherungen. Für einen Testexport braucht die Prüfung einen passenden Hauptbestand oder einen geprüften Einzelbeleg. Der Export muss mindestens 14 Tage alt und außerhalb der eingestellten Altersgrenze sein. Fest konfigurierte Quellen, wiederkehrende Sicherungen und fehlgeschlagene Versuche bleiben geschützt.

Eine erneute Aktivität hebt die Zurückstellung auf. Die Bereinigung versendet keine künstliche Entwarnung. Der Schalter verändert weder die Versandfreigabe noch die gespeicherten Zugangsdaten.

## Bestehende Installationen

Ältere Hostbeobachter übermitteln teilweise nur anonymisierte Quellkennungen. Unklare Zuordnungen bleiben sichtbar. Für eine geprüfte Bestandsübernahme kann die lokale Administration über `retirement61.record_inventory` einmalig die Kennung und den letzten Sicherungsstand oder die Container-ID und den Compose-Dienst bestätigen. Die folgenden regulären Prüfungen gleichen diese Angaben erneut ab. Zusätzliche Testexporte können mit einem aktualisierten Hostbeobachter auch anhand der nachgewiesenen Herkunft erkannt werden.

[ntfy-Verwaltung](NTFY35.md) · [Hostbeobachter](HOST-NTFY35.md)
