# TV Commander for Android

The app is a WebView that shows the TV Commander page, served by the same Python server the PC
version runs (`../tvcommander`), embedded with [Chaquopy](https://chaquo.com/chaquopy/).

| Part | What it does |
|---|---|
| `MainActivity` | Full-screen page at `http://127.0.0.1:<port>/`; links out of the app open in the browser; downloads go to Downloads |
| `ServerService` | Foreground service: starts Python, holds the Wi-Fi multicast lock (TV discovery), stops after 30 quiet minutes with the app closed |
| `Speech` | "Speak on the TV" with the phone's text-to-speech: makes a WAV clip the TV plays through Google Cast |
| `src/main/python/tvc_android.py` | Starts the server with `media_only`: other devices may fetch only spoken clips and Plex streams |

## Build

Needs JDK 17, the Android SDK (API 36) and Python 3.13 on the build machine (Chaquopy uses it for pip).

```sh
cd android
./gradlew assembleRelease        # app/build/outputs/apk/release/app-release.apk
```

Without a signing key the release APK is signed with your debug key. GitHub Actions
(`.github/workflows/android.yml`) builds every push and runs the app on an emulator. To publish a
release, change `android/VERSION` (for example to `1.0.1`) and push to main: the workflow tags
`v1.0.1` and attaches the APK. Pushing a `v*` tag does the same. It signs with the keystore in the
`TVC_KEYSTORE_B64` secret (base64 of a `.jks` whose store and key password are `tvcommander`,
alias `tvcommander`). Keep that keystore: Android only installs an update signed with the same key.

## Python libraries

`app/requirements.txt` pins the libraries. Android has no compiler, so libraries with C extensions
run as pure Python (aiohttp, yarl, multidict and friends publish pure wheels), and cryptography
comes from Chaquopy's own index. zeroconf publishes no pure wheel and adb-shell only a source
package, so `app/wheels/` holds pure wheels built from their source:

```sh
python android/tools/pure_wheel.py zeroconf==0.154.1 android/app/wheels
python android/tools/pure_wheel.py adb-shell==0.4.4 android/app/wheels
```
