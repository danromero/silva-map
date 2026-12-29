#!/bin/bash
# Put the Debug app, Silva Dev, on the paired iPhone or iPad. It's a separate app, so the TestFlight copy isn't touched.
# Set SILVA_PHONE_UDID to choose a device. It restarts the app, so it refuses while a hike is recording;
# set SILVA_PHONE_INTERRUPT_HIKE=1 to install anyway, which leaves that hike paused.
set -uo pipefail
[ $# = 0 ] || { echo "Usage: scripts/phone.sh, with no arguments. Nothing was installed." >&2; exit 2; }
cd "$(dirname "$0")/.."
# One install at a time across worktrees: they share the phone and DerivedData.noindex/phone.
if [[ ",${SILVA_NATIVE_LOCK_HELD:-}," != *",phone,"* ]]; then
	exec /usr/bin/python3 scripts/native_lock.py phone -- scripts/phone.sh "$@"
fi

# property.toml's [ios]: the dev app's ID, and the folder its libraries are in.
IFS=$'\t' read -r BUNDLE_ID DATA_FOLDER <<<"$(.venv/bin/python -c 'import sys; sys.path.insert(0, "scripts"); import property_config; ios = property_config.load(".").ios; print(ios.bundle_id + ".dev", ios.data_folder, sep="\t")')"
[ -n "$DATA_FOLDER" ] || { echo "Couldn't read property.toml's [ios]." >&2; exit 1; }
OUT=DerivedData.noindex/phone
LOG=$OUT/phone.log
mkdir -p "$OUT"
: >"$LOG"

explain() {
	if grep -qiE 'developer mode' "$LOG"; then
		echo "Turn on Developer Mode: on the $KIND, open Settings > Privacy & Security > Developer Mode. Then run this again."
	elif grep -qiE 'not been explicitly trusted|untrusted|invalid code signature|unable to launch.*(trust|verif)|profile.*(trust|verif)' "$LOG"; then
		echo "The $KIND doesn't trust this developer yet. On the $KIND, open Settings > General > VPN & Device Management, tap the Apple Development entry under Developer App, then tap Trust. Then run this again."
	elif grep -qiE '(device|phone).*locked|passcode' "$LOG"; then
		echo "The $KIND is locked. Unlock it, keep it unlocked, and run this again."
	fi
}

fail() {
	echo "$1 failed." >&2
	grep -E ': error:|^error:|xcodebuild: error|\*\* BUILD FAILED|ERROR:' "$LOG" | sort -u | head -30 >&2
	explain >&2
	echo "Full log: $LOG" >&2
	exit 1
}

find_phone() {
	local devices
	devices=$(mktemp)
	xcrun devicectl list devices --quiet --json-output "$devices" >/dev/null 2>&1
	/usr/bin/python3 - "$devices" <<'PY'
import json, sys
phones = [d for d in json.load(open(sys.argv[1]))['result']['devices']
          if d['hardwareProperties'].get('reality') == 'physical'
          and d['hardwareProperties'].get('deviceType') in ('iPhone', 'iPad')
          and d['connectionProperties'].get('pairingState') == 'paired']
# A connected device first, and the iPhone before an iPad; SILVA_PHONE_UDID picks the iPad when both are there.
phones.sort(key=lambda d: (d['connectionProperties'].get('tunnelState') != 'connected', d['hardwareProperties'].get('deviceType') != 'iPhone'))
if phones:
    print(phones[0]['hardwareProperties']['udid'])
PY
	rm -f "$devices"
}

SUPPORT="Library/Application Support/$DATA_FOLDER"
# Reading the phone's files is logged apart, so a missing library's copy error isn't shown as the reason a build failed.
PROBE_LOG=$OUT/hike-check.log
: >"$PROBE_LOG"

copy_from_phone() {
	xcrun devicectl device copy from --device "$UDID" --domain-type appDataContainer --domain-identifier "$BUNDLE_ID" \
		--source "$1" --destination "$2" </dev/null >>"$PROBE_LOG" 2>&1
}

# Every library on the phone, as folders under $SUPPORT, one a line: the root one ("."), the spare one used signed out
# ("accounts/none"), the open account's, and every other account's under accounts/, such as the test worker's.
library_folders() {
	local folder=$1
	xcrun devicectl device info files --device "$UDID" --domain-type appDataContainer --domain-identifier "$BUNDLE_ID" \
		--subdirectory "$SUPPORT/accounts" --no-recurse --quiet --json-output "$folder/accounts-folder.json" >>"$PROBE_LOG" 2>&1
	copy_from_phone "$SUPPORT/accounts.json" "$folder/accounts.json"
	/usr/bin/python3 - "$folder/accounts-folder.json" "$folder/accounts.json" 2>>"$PROBE_LOG" <<'PY'
import json, re, sys

def read(path):
    try:
        with open(path) as file:
            return json.load(file)
    except (OSError, ValueError):
        return None

# An account's folder is named by 32 hex digits (Accounts.key), or "none" when signed out. Whatever shape the listing takes,
# any name or path in it that ends in such a folder counts.
KEY = re.compile(r'(?:^|/)([0-9a-f]{32}|none)/?$')
found = set()
def walk(value):
    if isinstance(value, dict):
        for item in value.values():
            walk(item)
    elif isinstance(value, list):
        for item in value:
            walk(item)
    elif isinstance(value, str) and (match := KEY.search(value)):
        found.add(match.group(1))
walk(read(sys.argv[1]))
# The open account's folder, from accounts.json, even if the listing failed.
record = read(sys.argv[2])
if isinstance(record, dict) and isinstance(record.get('current'), str) and record.get('current') != record.get('rootOwner'):
    found.add(record['current'])
found.add('none')
print('.')
for name in sorted(found):
    if re.fullmatch(r'[0-9a-f]{32}|none', name):
        print(f'accounts/{name}')
PY
}

# True if any library has a hike recording. Copies only accounts.json and each library's index, a file at a time: the folders
# beside them can hold a waiting token.
hike_recording() {
	local folder library source n=0 status=1
	folder=$(mktemp -d)
	while IFS= read -r library; do
		n=$((n + 1))
		[ "$library" = . ] && source="$SUPPORT/hikes-and-waypoints.json" || source="$SUPPORT/$library/hikes-and-waypoints.json"
		copy_from_phone "$source" "$folder/library-$n.json" || continue
		if /usr/bin/python3 - "$folder/library-$n.json" 2>>"$PROBE_LOG" <<'PY'
import json, sys
active = json.load(open(sys.argv[1])).get('active') or {}
sys.exit(0 if active.get('runningSince') else 1)
PY
		then
			echo "Recording: $source" >>"$PROBE_LOG"
			status=0
			break
		fi
	done < <(library_folders "$folder")
	rm -rf "$folder"
	return $status
}

# "iPhone" or "iPad", for the messages; "iPhone" if the device isn't listed.
device_kind() {
	local devices
	devices=$(mktemp)
	xcrun devicectl list devices --quiet --json-output "$devices" >/dev/null 2>&1
	/usr/bin/python3 - "$devices" "$UDID" <<'PY2'
import json, sys
try:
    devices = json.load(open(sys.argv[1]))['result']['devices']
except (OSError, ValueError, KeyError):
    devices = []
kinds = [d['hardwareProperties'].get('deviceType') for d in devices if d['hardwareProperties'].get('udid') == sys.argv[2]]
print(kinds[0] if kinds and kinds[0] in ('iPhone', 'iPad') else 'iPhone')
PY2
	rm -f "$devices"
}

KIND=iPhone
UDID=${SILVA_PHONE_UDID:-$(find_phone)}
if [ -z "$UDID" ]; then
	echo "No paired iPhone or iPad found. Connect it by cable, unlock it, tap Trust if asked, and run this again." >&2
	exit 1
fi
KIND=$(device_kind)

echo "Building Silva Dev for the $KIND ($UDID)..."
xcodebuild -project ios/Silva.xcodeproj -scheme Silva -configuration Debug \
	-destination "id=$UDID" -derivedDataPath "$OUT" \
	-allowProvisioningUpdates -allowProvisioningDeviceRegistration build >>"$LOG" 2>&1 || fail "Build"

# Checked after the build, the last moment before the app restarts.
if [ -z "${SILVA_PHONE_INTERRUPT_HIKE:-}" ] && hike_recording; then
	echo "A hike is recording on Silva Dev on the $KIND, and installing would restart the app and pause it. Nothing was installed. Finish or pause the hike, then run this again." >&2
	exit 1
fi

echo "Installing..."
xcrun devicectl device install app --device "$UDID" "$OUT/Build/Products/Debug-iphoneos/Silva.app" >>"$LOG" 2>&1 || fail "Install"
# Silva runs from a different folder, so this tells the two apps apart.
INSTALLED=$(grep -oE 'Bundle/Application/[0-9A-Fa-f-]+/Silva\.app' "$LOG" | tail -1)

echo "Launching..."
xcrun devicectl device process launch --timeout 60 --terminate-existing --device "$UDID" "$BUNDLE_ID" >>"$LOG" 2>&1 || fail "Launch"

# A test run can pass on an app that can't launch, so confirm this one stays up.
sleep 5
# Read in full first: grep -q stops at its first match, and pipefail would report the broken pipe as a failure.
PROCESSES=$(xcrun devicectl device info processes --device "$UDID" 2>>"$LOG")
if ! grep -qF "${INSTALLED:-Silva.app}/Silva" <<<"$PROCESSES"; then
	echo "Silva Dev launched but isn't running 5 seconds later. Check the $KIND. Full log: $LOG" >&2
	exit 1
fi
echo "Silva Dev is running on the $KIND."
