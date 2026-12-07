#!/bin/bash
# Instala apenas o aplicativo local. Não prepara nem inicia um release.
set -euo pipefail
umask 077
[[ "$(uname -s)" == Darwin ]] || { echo "Execute no Mac."; exit 2; }
src="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
test -r "$src/a6_mac_deploy_button.py"
test -r "$src/a6-mac-deploy-ui.swift"
/usr/bin/xcrun --find swiftc >/dev/null
python=""
for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [[ -x "$candidate" ]] && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 9))' 2>/dev/null; then
    python="$candidate"
    break
  fi
done
[[ -n "$python" ]] || { echo "Python 3.9 ou mais recente é necessário."; exit 2; }
root="$HOME/Applications"
mkdir -p "$root"
test ! -L "$root"
dest="$root/Deploy Odisseu.app"
test ! -e "$dest" && test ! -L "$dest" || { echo "Já existe um app. Não sobrescrevi."; exit 2; }
work="$(mktemp -d "$root/.odisseu-install.XXXXXXXX")"
trap 'rm -r -- "$work"' EXIT
app="$work/Deploy Odisseu.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
install -m 600 "$src/a6_mac_deploy_button.py" "$app/Contents/Resources/deploy.py"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>com.caioclavico.odisseu.deploy</string>
<key>CFBundleName</key><string>Deploy Odisseu</string>
<key>CFBundleDisplayName</key><string>Deploy Odisseu</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleExecutable</key><string>deploy-odisseu</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
</dict></plist>
PLIST
printf '#!/bin/bash\nset -euo pipefail\nexec %q -B "$(dirname -- "$0")/../Resources/deploy.py" open\n' "$python" > "$app/Contents/MacOS/deploy-backend"
chmod 700 "$app/Contents/MacOS/deploy-backend"
/usr/bin/xcrun swiftc -swift-version 5 -framework AppKit -framework SwiftUI -o "$app/Contents/MacOS/deploy-odisseu" "$src/a6-mac-deploy-ui.swift"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
mv -n "$app" "$dest"
test ! -e "$app"
echo "App instalado: $dest"
