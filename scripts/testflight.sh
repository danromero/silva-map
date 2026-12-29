#!/bin/bash
# Test, archive and upload a build for internal TestFlight testers, then commit its build number. The tests are skipped when
# these exact iOS sources already passed them (scripts/test_release.sh).
# Never pushes, adds external testers or submits for review. Any failure before the upload finishes
# puts the build number back.
#   --dry-run     everything except the upload, and also puts the build number back
#   --retest      run the tests even so
#   --skip-tests  no tests; only with --dry-run, to check the archive
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=ios/Silva.xcodeproj
PBXPROJ=$PROJECT/project.pbxproj
# property.toml's [ios].
IFS=$'\t' read -r RELEASE_ID APP_NAME PRIVATE_NAME <<<"$(.venv/bin/python -c 'import sys; sys.path.insert(0, "scripts"); import property_config; ios = property_config.load(".").ios; print(ios.bundle_id, ios.app_name, ios.private_name, sep="\t")')"
OUT=DerivedData.noindex/testflight
LOG=$OUT/testflight.log

usage() {
	echo "$1" >&2
	echo "Usage: scripts/testflight.sh [--dry-run] [--retest | --skip-tests]" >&2
	exit 2
}

DRY_RUN=0
RETEST=0
SKIP_TESTS=0
for flag in "$@"; do
	case "$flag" in
		--dry-run) DRY_RUN=1 ;;
		--retest) RETEST=1 ;;
		--skip-tests) SKIP_TESTS=1 ;;
		*) usage "Unknown option: $flag" ;;
	esac
done
if [ "$SKIP_TESTS" = 1 ] && [ "$DRY_RUN" = 0 ]; then usage "--skip-tests works only with --dry-run: an upload is always tested."; fi
if [ "$SKIP_TESTS" = 1 ] && [ "$RETEST" = 1 ]; then usage "--skip-tests and --retest can't go together."; fi

# 1. Each build has to match a commit.
if [ -n "$(git status --porcelain -- ios)" ]; then
	echo "ios/ has uncommitted changes, so this build wouldn't match a commit. Commit them first:" >&2
	git status --short -- ios >&2
	exit 1
fi

mkdir -p "$OUT"
: >"$LOG"
CURRENT=""
BUMPED=0
UPLOADED=0

set_build() {
	sed -i '' -E "s/\"CURRENT_PROJECT_VERSION\" = \"[0-9]+\";/\"CURRENT_PROJECT_VERSION\" = \"$1\";/g" "$PBXPROJ"
}

cleanup() {
	local status=$?
	trap - EXIT
	if [ "$BUMPED" = 1 ] && [ "$UPLOADED" = 0 ]; then
		set_build "$CURRENT"
		echo "Build number put back to $CURRENT."
	fi
	exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

die() {
	echo "$1" >&2
	exit 1
}

# Runs a step with its output in the log. On failure, prints only the errors and the log's path.
step() {
	local label=$1
	shift
	"$@" >>"$LOG" 2>&1 && return 0
	echo "$label failed." >&2
	grep -E ': error:|^error:|xcodebuild: error|\*\* [A-Z ]+ FAILED|ERROR ITMS|Error Domain' "$LOG" | sort -u | tail -30 >&2 || true
	echo "Full log: $LOG" >&2
	exit 1
}

# Sign and upload with the Admin key in ~/.appstoreconnect/upload, since macOS hides Xcode's Apple
# account while the screen is locked. Without one, Xcode's account is used.
sign_in=()
upload_keys=()
for key in "$HOME"/.appstoreconnect/upload/AuthKey_*.p8; do
	if [ -r "$key" ]; then upload_keys+=("$key"); fi
done
if [ "${#upload_keys[@]}" -gt 1 ]; then
	die "Expected one AuthKey_*.p8 in ~/.appstoreconnect/upload, found ${#upload_keys[@]}."
elif [ "${#upload_keys[@]}" = 1 ]; then
	key_id=$(basename "${upload_keys[0]}" .p8)
	key_id=${key_id#AuthKey_}
	# Which App Store Connect team the key belongs to: ASC_ISSUER_ID, or release.json, which Shipyard reads too and is never exported.
	issuer=${ASC_ISSUER_ID:-$(.venv/bin/python -c 'import json; print(json.load(open("release.json"))["asc"]["issuerId"])' 2>/dev/null || true)}
	[ -n "$issuer" ] || die "Set ASC_ISSUER_ID to the issuer ID shown above your keys in App Store Connect, under Users and Access, Integrations."
	sign_in=(-authenticationKeyPath "${upload_keys[0]}" -authenticationKeyID "$key_id"
		-authenticationKeyIssuerID "$issuer")
	echo "Signing in to Apple with key $key_id."
else
	echo "No upload key in ~/.appstoreconnect/upload, so the upload fails if the screen locks." >&2
fi

# 2. All tests, light and dark, unless these sources have passed them. test_release.sh borrows the simulators and gives them back.
# tee -i, so Ctrl-C can't cut off its output before it has.
run_tests() {
	scripts/test_release.sh "$@" 2>&1 | tee -ai "$LOG" || die "Tests didn't pass. Full log: $LOG"
}

if [ "$SKIP_TESTS" = 1 ]; then
	echo "Dry run: skipping tests."
elif [ "$RETEST" = 1 ]; then
	run_tests --retest
else
	run_tests
fi

# 3. The next build number.
CURRENT=$(grep -oE '"CURRENT_PROJECT_VERSION" = "[0-9]+"' "$PBXPROJ" | grep -oE '[0-9]+' | sort -un)
[ "$(printf '%s\n' "$CURRENT" | wc -l | tr -d ' ')" = 1 ] || die "The project has more than one build number: $CURRENT"
BUILD=$((CURRENT + 1))
BUMPED=1
set_build "$BUILD"

# 4. Archive Release.
ARCHIVE=$OUT/Silva-$BUILD.xcarchive
rm -rf "$ARCHIVE"
echo "Archiving build $BUILD..."
step "Archive" xcodebuild -project "$PROJECT" -scheme Silva -configuration Release \
	-destination 'generic/platform=iOS' -derivedDataPath "$OUT/archive" -archivePath "$ARCHIVE" \
	-allowProvisioningUpdates ${sign_in[@]+"${sign_in[@]}"} archive

# 5. Check what was actually built.
APP=$ARCHIVE/Products/Applications/Silva.app
plist() { /usr/libexec/PlistBuddy -c "Print :$1" "$APP/Info.plist"; }
[ "$(plist CFBundleIdentifier)" = "$RELEASE_ID" ] || die "Archive has bundle ID $(plist CFBundleIdentifier), expected $RELEASE_ID."
[ "$(plist CFBundleVersion)" = "$BUILD" ] || die "Archive has build $(plist CFBundleVersion), expected $BUILD."
[ "$(plist ITSAppUsesNonExemptEncryption)" = "false" ] || die "Archive doesn't set ITSAppUsesNonExemptEncryption to false."
[ "$(plist CFBundleDisplayName)" = "$APP_NAME" ] || die "Archive is named $(plist CFBundleDisplayName), expected $APP_NAME."
if xcrun assetutil --info "$APP/Assets.car" | grep -q AppIconDev; then die "Archive contains the dev icon."; fi
# A TestFlight build must never contain the map of the home.
[ ! -e "$APP/HomeMap" ] && [ ! -e "$APP/Map" ] || die "Archive contains the home map."
if [ -n "$PRIVATE_NAME" ] && grep -rqaF "$PRIVATE_NAME" "$APP"; then die "Archive contains a home place name."; fi
echo "Archive verified: $RELEASE_ID, build $BUILD, encryption exempt, no home map."

if [ "$DRY_RUN" = 1 ]; then
	echo "Dry run: stopping before the upload."
	exit 0
fi

# 6. Upload.
echo "Uploading build $BUILD..."
step "Upload" xcodebuild -exportArchive -archivePath "$ARCHIVE" -exportOptionsPlist scripts/ExportOptions.plist \
	-exportPath "$OUT/export" -allowProvisioningUpdates ${sign_in[@]+"${sign_in[@]}"}
UPLOADED=1

# 7. Apple has this number now, so it stays even if the commit fails.
if ! git commit -q -m "Upload TestFlight build $BUILD" -- "$PBXPROJ"; then
	die "Build $BUILD uploaded, but the commit failed. Commit $PBXPROJ yourself; don't put the number back, since Apple has used it."
fi
echo "Uploaded build $BUILD and committed $(git rev-parse --short HEAD). Nothing was pushed."
