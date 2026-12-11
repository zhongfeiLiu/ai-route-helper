# Historical installer packaging

The `work/` source snapshot is unchanged. The distribution builder compiles staged copies with two runtime adaptations: prefer the bundled Python, and isolate it from user Python environment variables/site packages. A `--verify-package` mode imports the bundled backend offline before any helper installation or proxy operation.

The app is named `AI线路助手 1.3.app` (bundle version 1.3/build 4, original bundle ID `local.ai-route-helper`). It does not replace the current app when dragged into Applications. Quit other versions before running this historical version; it retains the original Surge LocalTools backend storage.

Pinned dependencies:

- Python: [python-build-standalone 3.12.16 / 20261026 arm64](https://github.com/astral-sh/python-build-standalone/releases/download/20261026/cpython-3.12.16%2B20261026-aarch64-apple-darwin-install_only_stripped.tar.gz), SHA-256 `353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e`.
- LuLu: [4.5.5 installer](https://github.com/objective-see/LuLu/releases/download/v4.5.5/LuLu_4.5.5.dmg), SHA-256 `c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597`.
- LuLu: [matching source](https://api.github.com/repos/objective-see/LuLu/tarball/v4.5.5), included with GPL-3.0 license in the application bundle.

```sh
python3 packaging/build_distribution.py \
  --stage /absolute/path/to/new-staging-directory \
  --python-archive /absolute/path/to/python.tar.gz \
  --lulu-dmg /absolute/path/to/LuLu_4.5.5.dmg \
  --lulu-source /absolute/path/to/LuLu-v4.5.5-source.tar.gz \
  --identity 'Developer ID Application: Your Name (TEAMID)'
```

The staging directory must not exist. Nested Mach-O files and the app are signed with hardened runtime and timestamp. This command does not install, launch the normal UI, alter proxy configuration, or submit notarization.

After building, run the app executable with `--verify-package`, submit a ZIP of the app through `notarytool`, staple the accepted ticket, and create a DMG with the app and an Applications shortcut. Sign and notarize the DMG before publication. Verify both signatures, stapled tickets, and Gatekeeper assessment, and publish SHA-256 checksums alongside the installer.
