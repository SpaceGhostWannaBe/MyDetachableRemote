# TV Commander

A web page, served from your PC, that finds the smart TVs on your home network and gives you one remote for all of them:
power, volume, D-pad, apps, inputs, typing, now playing, speaking a message out loud on the TV, and control of all TVs at once ("turn every TV off").
Everything runs locally, on your PC or on your Android phone. Nothing goes through a cloud service.

## Android app

Install TV Commander on an Android phone or tablet (Android 8 or newer) and it controls the TVs on your Wi-Fi by itself:
no PC, no account.

1. On the phone, open the [latest release](../../releases/latest) and download the `.apk` file.
2. Open the downloaded file. If Android asks, allow your browser or Files app to **install unknown apps**, then tap **Install**.
3. Open **TV Commander**. The phone must be on the same Wi-Fi as the TVs.

The app runs the same server as the PC version, inside the app, and shows the same page.
While it runs it shows a "TV Commander running" notification, so a Plex title or a spoken message keeps playing on the TV
when you lock the phone. It stops by itself after 30 quiet minutes with the app closed, or tap **Stop** on the notification.

- **Speak** uses the phone's own text-to-speech voice (Android Settings › Text-to-speech).
- Other devices on your Wi-Fi can't use the phone's remote. TVs can only fetch the clips and streams the phone sends them.
- To update, install a newer APK over the old one. Pairings stay.

Building it yourself: see [android/README.md](android/README.md).

## PC version

### Start it

Double-click **`TV Commander.cmd`**.

The first run takes about a minute to set itself up. It needs Python 3.10+ ([python.org](https://www.python.org/downloads/)).
After that it opens the remote in your web browser and scans your network. Close the console window to stop it.

If Windows asks whether Python may use the network, click **Allow** (private networks).
Without that, TVs can't answer the scan.

| Option | What it does |
|---|---|
| `"TV Commander.cmd" --lan` | Also lets phones and tablets on your Wi-Fi use the remote. The console shows the address to open, for example `http://192.168.1.254:8765`. |

### Desktop hub (always on)

The desktop can host the page as an always-on background service, so any browser or phone on your network can use it.
Install it once from an elevated PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\install-hub.ps1
```

- The installer puts the hub in `%USERPROFILE%\TVCommander`: the code, its own Python and its data.
  On the first install the data starts as a copy of `%LOCALAPPDATA%\TVCommander`, so TVs stay paired.
  It stays out of AppData on purpose: packaged (Store) apps see a private copy of AppData, so files written there can be invisible to everything else.
- The **TV Commander hub** scheduled task starts the hub when you sign in, as you, with no window, and restarts it if it stops.
  With Windows auto sign-in (Autologon) that happens at every boot.
- The admin run opens port 8765 in Windows Firewall, on private networks only.
  If Windows' "allow Python?" prompt was ever cancelled, it also removes the Block rules that left behind:
  a Block beats every Allow, so phones couldn't reach the hub.
- Run it again after pulling changes to update. Add `-Uninstall` to remove the task and firewall rules (the folder stays).
- While the hub runs, **`TV Commander.cmd`** just opens the page.
- The remote and admin panel are at `http://<desktop>:8765/`, from a browser or a phone.

## Supported TVs

TV Commander talks to each TV in every way it understands. For each button it picks the protocol that works best.
For example, on an LG TV it uses webOS for the remote and apps, and Google Cast for now-playing details.

| TV / platform | How it connects | One-time setup |
|---|---|---|
| **LG** (webOS) | webOS remote API | Choose **Accept** on the TV when you pair |
| **Samsung** (Tizen, 2016+) | Samsung remote API | Choose **Allow** on the TV when you pair |
| **Sony Bravia** | Bravia IP control | On the TV: Settings › Network › Home network › IP control. Set **Authentication** to *Normal and Pre-Shared Key*, pick a key, and enter it in the app |
| **Vizio** SmartCast | SmartCast API | Type the 4-digit PIN the TV shows |
| **Roku** TVs and players (TCL, Hisense, Insignia, ...) | Roku ECP | None. If buttons don't work, set Roku Settings › System › Advanced › Control by mobile apps to *Default* |
| **Android TV / Google TV** (Sony, TCL, Hisense, Philips, Sharp, Chromecast with Google TV, Shield, ...) | Android TV Remote v2 | Type the code the TV shows |
| **Fire TV** and Android with ADB | ADB over network | Turn on Developer options › **ADB debugging**, then choose **Always allow** when you pair |
| Any **Google Cast** TV | Cast | None. Gives volume, playback controls and now-playing info |
| Most others (Panasonic, Philips, Hisense, ...) | DLNA / UPnP | None. Volume and mute only, when the TV allows it |

Not supported yet: Apple TV boxes, Hisense VIDAA, pre-2016 Samsung, Philips JointSPACE-only models.
Many of these still get volume control through DLNA, or through Cast if they have it.

## Using it

- **Pick a TV** in the list on the left (on a phone: the strip along the top). Each one shows whether it is on and what is on it.
  The **Off | On** switch next to a TV's name turns it off or on.
- **Pair once.** A new TV shows a "Pair now" banner. Click it and follow the prompt on the TV.
  Pairings are remembered.
- **Remote.** Click buttons, or hold them to repeat. On a phone or tablet the remote is the first tab.
  Keyboard shortcuts: arrows, Enter = OK, Backspace = Back, H = Home, M = Mute, Space = Play/Pause,
  + / − = volume, Page Up/Down = channel, and 0–9. The box under the keys types into the TV's search box.
- **Apps** opens an app or switches HDMI input. Apps you opened recently come first.
- **Plex** browses your Plex library (continue watching, recently added, each library, search; a library can be
  sorted and filtered by genre, age rating, decade, picture and unwatched) and plays a
  movie or episode on this TV, or resumes it. Sign in once with a code at plex.tv/link; the sign-in is kept in
  `plex.json` in the data folder. A TV whose own Plex app takes commands through the Plex server (Plex for LG)
  plays it there; any other TV with Google Cast gets a stream that the hub passes on from the Plex server,
  so the Plex token stays on the PC. Cast takes over whatever the TV was showing, and some TVs (Vizio) ask on
  screen before the first cast plays.
- **Announce** says your text out loud on the TV (**Speak**), or pops it up on screen on TVs that can (**Show on screen**).
  Speak needs Google Cast on the TV.
  The voice comes from [Lemonade Server](https://lemonade-server.ai) (kokoro) running on the same PC.
  It plays through Cast, so it replaces whatever the TV was showing, and some TVs (Vizio) ask on screen before the first one plays.
  Point it at another OpenAI-compatible speech server with `TVCOMMANDER_TTS_URL` and `TVCOMMANDER_TTS_MODEL`.
- **Screen** shows a picture of what the TV is showing, on TVs that can send one.
- **Settings** holds the TV's own quick settings, its name and MAC address, its connections (pair, re-pair, unpair) and **Remove**.
- **All TVs** (top of the list, once there are two TVs) controls several at once: tick the TVs, then turn them on or off,
  mute them, change their volume, or announce on all of them. A TV where the command failed says why on its own row.
- **Add a TV** (bottom of the list) looks for new TVs, or adds one by its IP address.
- **Turning a TV on.** TVs drop off the network when fully off. The app sends a Wake-on-LAN signal,
  using the MAC address it detects automatically (or one you enter under Settings).
  Wake-on-LAN must also be enabled on the TV:
  - LG: *Turn on via Wi-Fi*
  - Samsung: *Power On with Mobile*
  - Sony: *Remote start*
  - Android TV: *Network standby*
  - Roku: *Fast TV start*

## Admin panel

Click **Admin panel** at the bottom of the TV list (on a phone: at the end of the strip along the top). It has five tabs:

| Tab | What it shows |
|---|---|
| **Overview** | This PC's network addresses, the router and how fast it answers, a TV summary, the latest network scan, and app details. |
| **Network scan** | Every device on your network: address, hardware (MAC) address, name, what it looks like (router, TV, phone, printer, console, ...), open services and response time. Devices that are new or gone since the last scan are marked. Includes a **security check** (see below). TVs that aren't added yet get an **Add TV** button. The last 20 scans are kept. |
| **TV health** | For each TV: online or offline, how often it dropped off, every connection's status, and command counts, success rate, speed and last error since the app started. |
| **Tools** | Ping, traceroute, DNS lookup, port scan, service banner, TLS certificate check, Wake-on-LAN and an ARP table check. |
| **Log** | The app's log with level filter, search and live updates. |

**Save report** writes a readable `.txt` report plus a `.json` copy to
`%LOCALAPPDATA%\TVCommander\reports`. The report covers your TVs, the latest scan and the security
check, plus recent errors. It never includes pairing keys.

How the network scan works: it makes the PC look up every address on your network (ARP), then
checks common ports with plain connection attempts, and reads the names devices announce (SSDP and
mDNS). It takes about 5-15 seconds and sends nothing that changes a device.

The security check flags:
- **High:** Telnet, open Android debugging (ADB), and possible ARP spoofing (another device
  claiming the router's address).
- **Medium:** FTP, VNC, Remote Desktop on other computers, MQTT, and UPnP turned on in the router.

The tools are for your own network. Port scans, banners and certificate checks only accept local
addresses (like 192.168.x.x). None of the tools try passwords or send attack traffic.

## Troubleshooting

- **A TV isn't found.** Make sure it's on, on the same network as the PC, and not on a guest Wi-Fi.
  If you know its IP address, use **Add a TV**, then **Add by IP address**.
- **Pairing never appears on the TV.** Turn the TV fully on (not just the screen off) and try again.
  On Samsung, check Settings › General › External Device Manager › Device Connection Manager.
- **Logs** are kept in `%LOCALAPPDATA%\TVCommander\tvcommander.log` (older entries roll over into `.log.1` and `.log.2`).
  The log records each start, scans, connections coming and going, pairing, and every command that fails.
  For more detail, start with `"TV Commander.cmd" --debug`.
  Pairings are stored in `devices.json` in the same folder; delete it to start fresh.

## For developers

```
tvcommander/
  discovery.py     SSDP + mDNS + port fingerprinting, merged per IP
  manager.py       TV objects, per-capability protocol routing, polling, events
  server.py        aiohttp REST + WebSocket API for the web page (localhost-only by default)
  tts.py           text to speech for "Speak" (Lemonade Server)
  admin.py         admin panel back end: overview, scan state, log tail, reports
  netscan.py       network scanner, device labels, security check, scan history
  nettools.py      ping, traceroute, DNS, port scan, banner, TLS, Wake-on-LAN, ARP check
  drivers/         roku, webos, samsung, sony, vizio, androidtv, adb, cast, dlna
  web/             the page (plain HTML/CSS/JS, no build step; admin.js is the admin panel)
tests/test_drivers.py   every driver against a simulated TV
tests/test_admin.py     scanner, tools, TV health, report and admin API
tests/demo.py           the real page on simulated TVs, for working on it without touching a TV
DESIGN.md               how the page looks and reads: colours, sizes, components, wording, rules
```

Run the tests: `python -m unittest discover -s tests -v`

Try the page without any TV: `python tests/demo.py --port 8799`, then open `http://127.0.0.1:8799/`.
It serves six simulated TVs (on, standby, off, needs pairing, a console) and keeps its data in a temporary folder.

To add a brand, subclass `drivers.base.Driver`, declare `caps` and a `KEYMAP`, register it in
`drivers/__init__.py`, and teach `discovery.py` how to recognise it.
