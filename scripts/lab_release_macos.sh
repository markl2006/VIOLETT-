#!/bin/bash
# Only on fresh GitHub-hosted Mac runners. No code inside the app is run.
set -euo pipefail
umask 077
app="$RUNNER_TEMP/stage/VIOLETT Lab.app"
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "${APPLE_TEAM_ID:-}" =~ ^[A-Z0-9]{10}$ ]]
/usr/bin/lipo "$app/Contents/MacOS/violett-lab" -verify_arch arm64 x86_64

case "$1" in
  sign)
    certificate="${APPLE_CERTIFICATE:?}"
    password="${APPLE_CERTIFICATE_PASSWORD:?}"
    unset APPLE_CERTIFICATE APPLE_CERTIFICATE_PASSWORD
    private="$(mktemp -d "$RUNNER_TEMP/lab-secret.XXXXXXXX")"
    keychain="$private/signing.keychain-db"
    cleanup() {
      /usr/bin/security delete-keychain "$keychain" >/dev/null 2>&1 || true
      rm -rf -- "$private"
    }
    trap cleanup EXIT
    printf '%s' "$certificate" | /usr/bin/base64 -D > "$private/cert.p12"
    unset certificate
    unlock="$(/usr/bin/openssl rand -hex 32)"
    /usr/bin/security create-keychain -p "$unlock" "$keychain"
    /usr/bin/security unlock-keychain -p "$unlock" "$keychain"
    /usr/bin/security list-keychains -d user -s "$keychain"
    /usr/bin/security import "$private/cert.p12" -k "$keychain" -P "$password" -T /usr/bin/codesign
    unset password
    rm "$private/cert.p12"
    /usr/bin/security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$unlock" "$keychain" >/dev/null
    unset unlock
    identity="$(/usr/bin/security find-identity -v -p codesigning "$keychain" |
      awk -v team="($APPLE_TEAM_ID)" '/"Developer ID Application: / && index($0,team) { print $2 }')"
    [[ "$identity" =~ ^[A-F0-9]{40}$ ]]
    /usr/bin/codesign --force --keychain "$keychain" --options runtime --timestamp --sign "$identity" "$app"
    /usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
    ;;
  notarize)
    email="${APPLE_ID:?}"
    password="${APPLE_APP_SPECIFIC_PASSWORD:?}"
    unset APPLE_ID APPLE_APP_SPECIFIC_PASSWORD
    archive="$RUNNER_TEMP/lab-notarization.zip"
    /usr/bin/ditto -c -k --keepParent "$app" "$archive"
    /usr/bin/xcrun notarytool submit "$archive" --apple-id "$email" --password "$password" \
      --team-id "$APPLE_TEAM_ID" --wait --timeout 30m --output-format json > "$RUNNER_TEMP/notary.json"
    unset email password
    [[ "$(/usr/bin/plutil -extract status raw -o - "$RUNNER_TEMP/notary.json")" == Accepted ]]
    /usr/bin/xcrun stapler staple "$app"
    ;;
  verify)
    /usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
    /usr/bin/xcrun stapler validate "$app"
    /usr/sbin/spctl --assess --type execute --verbose=4 "$app"
    for arch in arm64 x86_64; do
      details="$(/usr/bin/codesign --display --architecture "$arch" --verbose=4 "$app" 2>&1)"
      grep -Fxq "TeamIdentifier=$APPLE_TEAM_ID" <<< "$details"
      grep -Eq '^Authority=Developer ID Application: ' <<< "$details"
      grep -Eq '^CodeDirectory .*flags=.*runtime' <<< "$details"
      grep -Eq '^Timestamp=.+' <<< "$details"
    done
    ;;
  *) exit 2 ;;
esac
