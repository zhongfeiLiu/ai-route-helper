#!/bin/zsh
set -euo pipefail
cd "${0:A:h}"
APP="$HOME/Applications/AI线路助手.app"
xcrun swiftc -sdk "$(xcrun --show-sdk-path)" -parse-as-library -swift-version 6 -target arm64-apple-macosx14.0 -O AIHelper.swift GuardUI.swift SetupUI.swift -o AIHelper
mkdir -p "$APP/Contents/MacOS"
cp AIHelper "$APP/Contents/MacOS/AIHelper"
mkdir -p "$APP/Contents/Resources"
cp icon/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
cp icon/MenuBarIcon.png icon/MenuBarIcon@2x.png icon/MenuBarAlert.png icon/MenuBarAlert@2x.png "$APP/Contents/Resources/"
/usr/bin/python3 - "$APP" <<'PY'
import plistlib,sys
from pathlib import Path
app=Path(sys.argv[1])
info={'CFBundleName':'AI线路助手','CFBundleDisplayName':'AI 线路助手','CFBundleIdentifier':'local.ai-route-helper','CFBundleExecutable':'AIHelper','CFBundlePackageType':'APPL','CFBundleShortVersionString':'1.3','CFBundleVersion':'4','LSMinimumSystemVersion':'14.0','NSHighResolutionCapable':True,'CFBundleDevelopmentRegion':'zh_CN','CFBundleLocalizations':['zh_CN'],'CFBundleIconFile':'AppIcon'}
with open(app/'Contents/Info.plist','wb') as f:plistlib.dump(info,f)
PY
# 后端、检测脚本、LuLu 官方安装包随 App 分发；App 启动时同步到 Surge LocalTools。
RES="$APP/Contents/Resources/helper"
rm -rf "$RES"; mkdir -p "$RES"
for f in backend.py guard_status.py guard_plus.py speed.py; do cp "backend/$f" "$RES/$f"; done
cp ../surge-ai-panel/ai-node-panel.js "$RES/ai-node-panel.js"
cp ../lulu-install/LuLu_4.5.5.dmg "$RES/LuLu_4.5.5.dmg"
[ "$(shasum -a 256 "$RES/LuLu_4.5.5.dmg" | cut -d' ' -f1)" = c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597 ]
codesign --force --deep --sign - "$APP"
echo "Built: $APP"
