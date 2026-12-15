#!/bin/sh
# Build Skywan.app and FixtureApp.app into app/build/.
#
#   scripts/bundle.sh                  release build, ad-hoc signature
#   SKYWAN_CONFIG=debug scripts/bundle.sh debug build (faster, smaller disk use)
#   SKYWAN_SIGN_ID="Developer ID Application: Name (TEAMID)" scripts/bundle.sh
#                                      Developer ID signature with hardened runtime
#                                      and a secure timestamp (ready to notarize)
#
# Notarization is a separate, manual step (xcrun notarytool); this script never
# uploads anything.
set -eu
cd "$(dirname "$0")/.."

CONFIG="${SKYWAN_CONFIG:-release}"
SIGN_ID="${SKYWAN_SIGN_ID:-}"
OUT="build"

echo "==> swift build -c $CONFIG (SkywanApp, FixtureApp, skywan-client)"
swift build -c "$CONFIG" --product SkywanApp
swift build -c "$CONFIG" --product FixtureApp
swift build -c "$CONFIG" --product skywan-client
BIN="$(swift build -c "$CONFIG" --show-bin-path)"

make_app() {
  name="$1"; exe="$2"; plist="$3"; ents="$4"; icon="${5:-}"
  app="$OUT/$name.app"
  rm -rf "$app"
  mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
  cp "$BIN/$exe" "$app/Contents/MacOS/$name"
  cp "$plist" "$app/Contents/Info.plist"
  if [ -n "$icon" ]; then
    cp "$icon" "$app/Contents/Resources/$(basename "$icon")"
  fi
  printf 'APPL????' > "$app/Contents/PkgInfo"
  if [ -n "$SIGN_ID" ]; then
    codesign --force --options runtime --timestamp --entitlements "$ents" --sign "$SIGN_ID" "$app"
  else
    codesign --force --options runtime --entitlements "$ents" --sign - "$app"
  fi
  codesign --verify --strict "$app"
  echo "    built $app ($(codesign -dv "$app" 2>&1 | grep -E '^(Identifier|Signature)' | tr '\n' ' '))"
}

mkdir -p "$OUT"
make_app "Skywan" SkywanApp Resources/Skywan-Info.plist Resources/Skywan.entitlements Resources/AppIcon.icns
make_app "FixtureApp" FixtureApp Resources/FixtureApp-Info.plist Resources/FixtureApp.entitlements
# Headless client next to the apps, same signature.
cp "$BIN/skywan-client" "$OUT/skywan-client"
if [ -n "$SIGN_ID" ]; then
  codesign --force --options runtime --timestamp --sign "$SIGN_ID" "$OUT/skywan-client"
else
  codesign --force --options runtime --sign - "$OUT/skywan-client"
fi

plutil -lint "$OUT/Skywan.app/Contents/Info.plist" "$OUT/FixtureApp.app/Contents/Info.plist" >/dev/null
echo "==> done: $OUT/Skywan.app $OUT/FixtureApp.app $OUT/skywan-client"
if [ -z "$SIGN_ID" ]; then
  echo "    ad-hoc signed; set SKYWAN_SIGN_ID to sign with a Developer ID (then notarize with xcrun notarytool)"
fi
