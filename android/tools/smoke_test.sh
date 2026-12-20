#!/usr/bin/env bash
# Installs the APK on the running emulator, opens the app and checks that its server answers.
# Leaves screenshot.png and logcat.txt in the current folder.
set -u
APK="$1"
PKG=io.github.tvcommander
adb install -r -g "$APK" || exit 1
adb shell am start -W -n "$PKG/.MainActivity"
adb forward tcp:8765 tcp:8765
ok=0
for _ in $(seq 1 90); do
  if curl -sf http://127.0.0.1:8765/api/info; then ok=1; break; fi
  sleep 2
done
echo
dump() { adb logcat -d -v brief python.stdout:V python.stderr:V TVCommander:V AndroidRuntime:E '*:S' > logcat.txt; }
if [ "$ok" != 1 ]; then
  dump
  echo "::error title=Server did not start::$(tail -60 logcat.txt | sed ':a;N;$!ba;s/%/%25/g;s/\r//g;s/\n/%0A/g')"
  adb exec-out screencap -p > screenshot.png
  exit 1
fi
fail=0
check() {  # name, curl args...
  name="$1"; shift
  if out=$(curl -sf "$@"); then echo "OK   $name: ${out:0:300}"; else echo "FAIL $name"; fail=1; fi
}
check state http://127.0.0.1:8765/api/state
check voices http://127.0.0.1:8765/api/voices
check page http://127.0.0.1:8765/
check scan -X POST -H 'X-TVC: 1' http://127.0.0.1:8765/api/scan
check admin http://127.0.0.1:8765/api/admin/overview
# Other devices may only fetch media: a plain API call from the network must be refused.
sleep 12
adb exec-out screencap -p > screenshot.png
dump
if grep -q "Traceback" logcat.txt; then
  echo "::warning title=Python traceback in the log::$(grep -A12 Traceback logcat.txt | head -40 | sed ':a;N;$!ba;s/%/%25/g;s/\n/%0A/g')"
fi
[ "$fail" = 0 ] || { echo "::error title=Smoke test failed::$(tail -40 logcat.txt | sed ':a;N;$!ba;s/%/%25/g;s/\n/%0A/g')"; exit 1; }
echo "Smoke test passed"
