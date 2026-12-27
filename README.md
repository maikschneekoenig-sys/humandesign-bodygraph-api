# humandesign-bodygraph-api

Python-API zur Berechnung von Human-Design-Charts und zur Erstellung von
SVG-Bodygraphs. Der Quellcode steht unter **AGPL-3.0-or-later**
(siehe LICENSE). Eine Besucheroberfläche ist nicht enthalten.

## Installation und lokaler Betrieb

Python 3.12 oder neuer und Git werden benötigt.

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
export HD_API_TOKEN=$(python3.12 -c 'import secrets; print(secrets.token_hex(32))')
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8765 --no-access-log
```

Der Token wird selbst erzeugt und gehört nicht ins Repository. Den Dienst
nur lokal oder hinter einem geeigneten geschützten Server betreiben. Der
Rechendienst selbst enthält weder Besucheroberfläche noch Rate-Limiting.

## Endpunkte

- `GET /health`: Betriebszustand, ohne Token.
- `POST /chart`: Geburtsdatum (`birth_date`, YYYY-MM-DD), lokale Geburtszeit
  (`birth_time`, HH:MM), IANA-Zeitzone (`timezone`, z. B. Europe/Berlin).
- `POST /bodygraph`: definierte Zentren sowie je 13 bewusste und unbewusste
  Toraktivierungen (`defined_centers`, `personality`, `design`), Ausgabe SVG.

POST-Aufrufe benötigen `Authorization: Bearer <eigener Token>`. Der Adapter
akzeptiert keine Namen, Konten oder Geburtsorte und ruft keinen Geocoder auf.
Die Ortssuche und Zeitzonenbestimmung gehören zur aufrufenden Anwendung.
Mehrdeutige/nicht existente lokale Zeiten werden zurückgewiesen.

## Speicherung

Der Adapter legt keine Kundendatenbank an und implementiert keine Speicherung
von Eingaben oder Ergebnissen. Er verarbeitet die Anfrage im Arbeitsspeicher.
Betriebsumgebung, Proxy, Fehlerprotokollierung und aufrufende Anwendung sind
separat datensparsam zu konfigurieren. Der gezeigte Startbefehl deaktiviert
das Uvicorn-Zugriffsprotokoll. Zugangsdaten und private Konfiguration fehlen
bewusst in diesem Repository.

## Lokale Tests

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest test_app.py
```

Die Tests nutzen lokale TestClient-Aufrufe und synthetische Daten, keinen
produktiven Rechendienst. Sie ersetzen keine unabhängige fachliche Validierung.

## Abhängigkeiten und entsprechende Quellen

Der Adapter verwendet `dturkuler/humandesign_api` 4.0.3, festgelegt auf Commit
`b68b9c15d3bf4376225ab8b0afc979cd61a6c47f` in requirements.txt:
https://github.com/dturkuler/humandesign_api/tree/b68b9c15d3bf4376225ab8b0afc979cd61a6c47f

Dessen AGPL-Lizenzhinweise und die Lizenzbedingungen seiner Abhängigkeiten
bleiben erhalten. Die Swiss-Ephemeris-Pythonabhängigkeit ist pyswisseph 2.10.3.2.
Das vollständige Quellcodepaket im Release enthält Adapter, die festgelegten
Upstream-Quellen, pyswisseph-Quellen und die dort enthaltenen Lizenztexte.
Nicht jeder Drittanbieterbestand wird durch dieses Repository neu lizenziert.
