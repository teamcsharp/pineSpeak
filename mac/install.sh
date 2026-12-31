#!/bin/bash
# Installs PineNote on this Mac and keeps it running as a service of whoever is logged in:   curl pine.local/install | bash
# With a code from PineNote on the computer it is let in at once:                             curl pine.local/install | bash -s 123456
# To take it off again:                                                                       curl pine.local/install | bash -s remove
# What happened goes back to Spark, so that a problem can be seen and put right there.
SPARK="@SPARK@"
LABEL="local.pinespeak.pinenote"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
HOLD="$HOME/Library/Application Support/PineNote"
OUT="$HOME/Library/Logs/PineNote.log"
STEP="start"; OK=0; WORK=""; LOG=""

say() { echo "$1"; echo "$(date +%H:%M:%S) $1" >> "$LOG"; }
run() { echo "\$ $*" >> "$LOG"; "$@" >> "$LOG" 2>&1; }
fail() { say "PROBLEM: $1"; exit 1; }
finish() {
  if [ "$OK" != 1 ] && [ -f "$OUT" ]; then echo "--- PineNote's own log" >> "$LOG"; tail -n 60 "$OUT" >> "$LOG"; fi
  if [ "$OK" != 1 ]; then for f in $(ls -t "$HOME/Library/Logs/DiagnosticReports/"PineNote*.ips 2>/dev/null | head -1 | tr ' ' '?'); do echo "--- $f" >> "$LOG"; head -c 6000 "$f" >> "$LOG"; done; fi
  # Folders are named after the person; Spark does not need to know that name.
  sed "s#$HOME#~#g" "$LOG" | tail -c 60000 > "$LOG.send"
  if curl -fsS -m 15 -o /dev/null -H "Content-Type: text/plain" --data-binary "@$LOG.send" "$SPARK/install/report?ok=$OK&step=$STEP&name=$(hostname -s | tr -cd 'A-Za-z0-9-')" 2>/dev/null; then
    [ "$OK" = 1 ] || echo "Spark has the details."
  fi
  rm -rf "$WORK"
}
main() {
  [ "$(uname -s)" = Darwin ] || { echo "This is for a Mac."; exit 1; }
  WORK="$(mktemp -d /tmp/pinenote.XXXXXX)" || exit 1
  LOG="$WORK/log.txt"; : > "$LOG"; trap finish EXIT
  [ "$(id -u)" != 0 ] || fail "Run this without sudo"
  mkdir -p "$HOLD" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  if [ "$1" = remove ]; then
    STEP="remove"; run launchctl bootout "gui/$(id -u)/$LABEL"; run pkill -x PineNote; rm -f "$AGENT"
    for at in /Applications "$HOME/Applications"; do [ -f "$at/PineNote.app/Contents/Resources/app/pine.json" ] && grep -q '"net"' "$at/PineNote.app/Contents/Resources/app/pine.json" && rm -rf "$at/PineNote.app"; done
    OK=1; say "PineNote is off this Mac. Your entries are on Spark, as before."; exit 0
  fi
  STEP="check"
  say "Installing PineNote from $SPARK"
  run sw_vers; run uname -a
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || fail "This PineNote is for Macs with Apple silicon (M1 or newer)"
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 12 ] || fail "PineNote needs macOS 12 or newer"
  STEP="download"
  local tries=0 code=""
  while :; do
    code="$(curl -sS -m 900 -o "$WORK/app.zip" -w '%{http_code}' "$SPARK/install/mac.zip" 2>> "$LOG")"
    [ "$code" = 200 ] && break
    tries=$((tries + 1))
    [ "$code" = 503 ] && [ $tries -lt 60 ] || { head -c 400 "$WORK/app.zip" >> "$LOG" 2>/dev/null; fail "The download did not work (Spark answered $code)"; }
    [ $tries = 1 ] && say "Spark is making it. This takes about a minute."
    sleep 4
  done
  [ "$(curl -fsS -m 20 "$SPARK/install/mac.sha256")" = "$(shasum -a 256 "$WORK/app.zip" | cut -d' ' -f1)" ] || fail "The download arrived damaged. Try again"
  STEP="unpack"
  run ditto -xk "$WORK/app.zip" "$WORK/new" || fail "It could not be unpacked"
  if ! run codesign --verify --deep --strict --verbose=2 "$WORK/new/PineNote.app"; then  # the Mac can sign it itself
    run codesign --force --deep --sign - "$WORK/new/PineNote.app"
    run codesign --verify --deep --strict --verbose=2 "$WORK/new/PineNote.app" || fail "macOS does not accept its signature"
  fi
  STEP="place"
  local to=/Applications
  [ -w "$to" ] || { to="$HOME/Applications"; mkdir -p "$to"; }
  if [ -e "$to/PineNote.app" ] && ! grep -q '"net"' "$to/PineNote.app/Contents/Resources/app/pine.json" 2>/dev/null; then fail "Another PineNote is in $to already. Rename it first"; fi
  run launchctl bootout "gui/$(id -u)/$LABEL"; run pkill -x PineNote; sleep 2
  rm -rf "$to/PineNote.app"
  run mv "$WORK/new/PineNote.app" "$to/PineNote.app" || fail "It could not be put into $to"
  case "$1" in [0-9][0-9][0-9][0-9][0-9][0-9]) (umask 077; printf %s "$1" > "$HOLD/join") ;; esac
  STEP="service"
  cat > "$AGENT" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$to/PineNote.app/Contents/MacOS/PineNote</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
<key>ThrottleInterval</key><integer>15</integer>
<key>ProcessType</key><string>Interactive</string>
<key>LimitLoadToSessionType</key><string>Aqua</string>
<key>StandardOutPath</key><string>$OUT</string>
<key>StandardErrorPath</key><string>$OUT</string>
</dict></plist>
PLIST
  run plutil -lint "$AGENT" || fail "The service could not be described"
  : > "$OUT"; rm -f "$HOLD/status.json"
  run launchctl bootstrap "gui/$(id -u)" "$AGENT" || run launchctl load -w "$AGENT" || fail "The service could not be started. Is somebody logged in at the screen?"
  STEP="run"
  say "Starting. macOS may ask whether PineNote may find devices on your network: choose Allow."
  local n=0
  while [ $n -lt 45 ]; do grep -q '"reached": *true' "$HOLD/status.json" 2>/dev/null && break; sleep 2; n=$((n + 1)); done
  cat "$HOLD/status.json" >> "$LOG" 2>/dev/null; run launchctl print "gui/$(id -u)/$LABEL"
  pgrep -x PineNote > /dev/null || fail "PineNote ended by itself"
  grep -q '"reached": *true' "$HOLD/status.json" 2>/dev/null || fail "PineNote runs, but cannot reach Spark. Open System Settings, Privacy & Security, Local Network, and switch on PineNote"
  OK=1; STEP="done"
  say "PineNote runs, and starts by itself when you log in."
  say "To let it type for you: System Settings, Privacy & Security, Accessibility, PineNote on."
}
main "$@"
