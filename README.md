# LightControl

Eine schlanke, komplett lokale Windows-Desktop-App zur direkten Steuerung von **Robobloq / QuikLight / DX Light USB-HID RGB-LED-Streifen (`VID 1A86 : PID FE07`)** – ganz ohne Hersteller-Software, ohne Cloud, ohne Telemetrie und ohne externe USB-Treiber.

## Warum LightControl?

Viele günstige Monitor-Ambilight-Streifen (z. B. Robobloq / SyncLight / QuikLight) verlangen eine undurchsichtige Hersteller-Software und melden sich zusätzlich zur LED-Schnittstelle als **USB-Tastatur (`MI_01`)** an, über die automatisch eine Download-URL eingetippt werden kann.

**LightControl** steuert den Controller stattdessen direkt über die native Windows-HID-API (`hid.dll` / `setupapi.dll`) an – 100 % lokal, transparent und quelloffen – und bietet einen 1-Klick-Schalter, um das eingebaute Auto-URL-Tastatur-Feature (`0x93 0x00`) dauerhaft im Controller zu deaktivieren.

---

## Features

- **Warmweiß (wenig Blaulicht) & Statische Farben**
  - Auf echte RGB-LED-Streifen kalibrierte Presets: *Kerzenlicht (1850 K)*, *Abendlicht (2200 K)*, *Warmweiß (2700 K)*, *Neutralweiß (4000 K)*
  - Stufenloser Kelvin-Regler (`1600 K – 6500 K`), RGB-Feinregler und Farbwähler
- **Regenbogen im Kreis**
  - Fließender Farbverlauf rund um alle drei Monitorseiten (links, oben, rechts)
  - Einstellbare Geschwindigkeit (`0.02 – 2.00 Umläufe/s`), Richtung (`↻` / `↺`), Wellenlänge und Sättigung
- **Ambilight (3-seitiges Screen-Sync)**
  - Reine Win32-GDI-`HALFTONE`-Flächenerfassung mit Multi-Monitor-Auswahl
  - Breite, überlappende Randbereiche + räumliche Weichzeichnung (*Bereichs-Größe*) statt punktueller Einzelpixel
  - Soft-Knee-Schwarzwert-Filter + RGB-LED-Weißabgleich (Schwarz bleibt schwarz, Weiß bleibt neutral)
  - Live-Monitor-Vorschau direkt in der App
- **Musik-Sync (PC-Audio über Windows WASAPI Loopback)**
  - Reagiert direkt auf dein Windows-Audio (Headset oder Lautsprecher) – **kein Mikrofon nötig**
  - 4 Modi (*Spektrum-Welle*, *Regenbogen-Beat*, *Symmetrisches VU-Meter*, *Warm-Beat*) inkl. Live-Equalizer
- **Geräte-Sync für PC und Zubehör** (optional, anfangs aus)
  - Unter **PC & Zubehör → Geräte-Sync** startet ein Klick auf einen Effekt die gemeinsame Beleuchtung für Frontlüfter, RAM, Tastatur, Maus und Mauspad. Der Schalter oben rechts beendet den Effekt oder startet die letzte Auswahl erneut.
  - **Feste Farbe** und **Pulsieren** verwenden deine Wunschfarbe. **Zwei Farben** blendet zur zweiten Farbe und zurück. Die eingestellte Dauer gilt für den gesamten Durchlauf. **Regenbogen** durchläuft alle Farben.
  - Bei **Musik in Farbe** und **Regenbogen mit Musik** folgt die Helligkeit dem PC-Ton. Die App speichert die Farbauswahl, den Effekt und die Regler unabhängig von den Monitorprofilen.
  - **Monitorlicht → Regenbogen** steuert den Farbverlauf am Monitor separat.
  - Für Lüfter und RAM benötigt LightControl iCUE mit SDK-Freigabe (Lighting Node CORE und Vengeance RGB Pro). Corsair-Headsets bleiben ausgenommen. G HUB steuert alle kompatiblen Logitech-RGB-Geräte gemeinsam, auch ein eventuell angeschlossenes Logitech-RGB-Headset. Dafür muss die Beleuchtungssteuerung durch Apps in G HUB aktiv sein (Windows x64, Standardinstallation).
  - **Monitorlicht mitschalten** gilt nur für die laufende Sitzung. Ein Wechsel des Monitorprofils oder -modus und das Abschalten des Geräte-Sync beenden die Kopplung. Beim Sperren, im Ruhezustand und beim Beenden gibt die App die PC-Beleuchtung an die Herstellerprogramme zurück.
- **Profile & automatisches Speichern**
  - Beliebig viele benannte Profile anlegen, umbenennen, aktualisieren, löschen und per 1 Klick (oder Tray-Rechtsklick) wechseln
  - Änderungen werden lokal in `settings.json` gespeichert. Bei Schreibfehlern bleiben sie in der Sitzung aktiv. Über **Erneut speichern** kannst du den aktuellen Stand sichern.
- **Native Windows-Integration**
  - Eigenständiges Windows-App-Fenster (`pywebview` / WebView2, kein Browserfenster) mit dunkler Titelleiste und eigenem Icon
  - Windows-Infobereich (System Tray) mit Profil-Schnellauswahl
  - Automatisches Ausschalten beim Herunterfahren, Neustarten, Energiesparen (`WM_QUERYENDSESSION` / `WM_ENDSESSION` / `WM_POWERBROADCAST`) und Sperren des PCs (`Win+L`) – beim normalen Schließen der App bleiben die LEDs standardmäßig an (optional umschaltbar)
  - 1-Klick-Erstellung für Desktop-Verknüpfung & Windows-Autostart
  - **Sicherheit:** 1-Klick-Deaktivierung der Auto-URL-Tastatur (`RB 0x93 [0x00]`) direkt im Controller

---

## Unterstützte Hardware

| Eigenschaft | Wert |
|---|---|
| USB VID : PID | `1A86 : FE07` (QinHeng / WCH) |
| Hersteller-String | `ROBOBLOQ` (`USBHID`) |
| HID-Schnittstelle | Vendor Usage Page `0xFF00`, Usage `0x0001` (`MI_00`), 64-Byte Reports |
| Getestete Firmware | `1.9.4` (66 LEDs, 27") |
| Protokoll | `RB`-Kommandos & `SC`-Per-LED-Streaming mit optimaler Segment-Kompression (`≤ 32` Segmente) |

---

## Installation & Start (Windows 10 / 11)

Beide Varianten benötigen Windows 10 oder 11 mit Microsoft WebView2 Runtime.

### Portable ZIP ohne Python-Installation

1. `LightControl-portable.zip` vollständig in einen beschreibbaren Ordner entpacken.
2. Den Ordner `_internal` neben `LightControl.exe` belassen und die EXE doppelklicken.
3. Für ein Update die laufende App im Tray vollständig beenden. Die bisherige `settings.json` vor dem ersten Start neben die neue EXE kopieren. Nach einem Ordnerwechsel Desktop-Verknüpfung und Autostart neu einrichten.

### Aus dem Quellcode mit Python 3.10+
```powershell
git clone https://github.com/DanielEckert-hsrt/LightControl.git
cd LightControl
python -m pip install -r requirements.txt
python main.py
```

Alternativ startet **`Start_LightControl.vbs`** ohne Konsolenfenster, wenn `pythonw.exe` im Suchpfad zur gleichen Python-Installation gehört.

### Erste Schritte
- Optional direkt im Tab **Setup & Sicherheit**:
  1. **Kalibrier-Test starten** (Links = Rot, Oben = Grün, Rechts = Blau, LED #1 = blinkend Weiß) und ggf. USB-Startecke (`Unten Links` / `Unten Rechts`) sowie LED-Aufteilung (Links / Oben / Rechts) anpassen.
  2. **Auto-URL-Tastatur im Controller deaktivieren** anklicken.
  3. **Desktop-Symbol erstellen** und bei Bedarf **Autostart** aktivieren.

### Portable ZIP selbst bauen

Im Projektordner unter Windows mit Python 3.12 ausführen. PyInstaller wird nur zum Bauen benötigt.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.22.3
.\.venv\Scripts\python.exe build_portable.py
```

Die Datei `dist/LightControl-portable.zip` enthält die App und ihre Laufzeitumgebung. Einstellungen und WebView-Cache sind nicht enthalten.

---

## Architektur & Projektstruktur

Das App-Fenster nutzt `pywebview`. Die Monitorsteuerung, Bildschirmerfassung und Audioanalyse verwenden native Windows-DLLs über `ctypes`. Für den optionalen Geräte-Sync lädt die App `cuesdk` und die mit G HUB installierte Logitech-LED-Bibliothek.

```text
LightControl/
├── main.py             # Lokaler Loopback-Server (127.0.0.1:47821), pywebview-Fenster, Single-Instance & Shortcuts
├── hid_controller.py   # Nativer Win32-HID-Treiber (1A86:FE07), RB/SC-Frames & optimale <=32-Segment-Kompression
├── effects_engine.py   # 30-FPS-Engine (Warmweiß/Kelvin, Kreis-Regenbogen, Ambilight, Musik-Sync, Kalibrierung)
├── pc_sync.py          # Gemeinsamer Farbwechsel über iCUE und G HUB
├── screen_capture.py   # Win32-GDI-HALFTONE-Screen-Capture mit Flächen-Sampling, Blur & LED-Weißabgleich
├── audio_capture.py    # Win32-WASAPI-Loopback-Audio-Analyzer (Bass, Mitten, Höhen, Beat)
├── tray_icon.py        # Win32-System-Tray-Icon, dynamisches Profil-Menü & Win+L-Sperrerkennung
├── config.py           # Persistente JSON-Einstellungen & Profil-Verwaltung
├── icon_gen.py         # Multi-DPI-.ico- und PNG-Generator (ohne Pillow)
├── ui/
│   ├── index.html      # Moderne dunkle Oberfläche mit Live-3-Seiten-Monitorvorschau
│   └── icon.png        # App-Icon
├── lightcontrol.ico    # Multi-Resolution-Windows-Icon (16..256 px)
├── Start_LightControl.vbs
├── Start_LightControl.bat
├── requirements.txt
└── LICENSE
```

### Hinweis zum Protokoll (`1A86:FE07`)
Der Robobloq-HID-Controller verwendet 64-Byte-Output-Reports (`Report ID 0x00`), wobei längere `SC`-Frames ohne zusätzlichen Header auf aufeinanderfolgende Reports aufgeteilt werden. Da der Mikrocontroller eine interne Segmentgrenze (~34 Farbsegmente pro `SC`-Frame) besitzt, fasst `hid_controller.py` bei Bedarf benachbarte LEDs mit dem geringsten quadratischen Farbfehler zusammen (`MAX_SC_RANGES = 32`), sodass alle 66+ LEDs flüssig und ohne verworfene Frames angesteuert werden.

Protokoll-Referenzen: [OpenDX](https://github.com/ayhamo/OpenDX) & [HyperHDR (`DriverHidSyncLight`)](https://github.com/awawa-dev/HyperHDR).

---

## Lizenz

Veröffentlicht unter der [MIT-Lizenz](LICENSE).
