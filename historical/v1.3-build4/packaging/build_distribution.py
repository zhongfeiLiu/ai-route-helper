#!/usr/bin/env python3
"""Build the archived app with a private bundled Python, without installing it."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'work/ai-route-helper'
PYTHON_SHA = '353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e'
LULU_SHA = 'c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597'

def run(*args):
    subprocess.run([str(a) for a in args], check=True)

def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit('Dependency hash mismatch: ' + path.name)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--python-archive', required=True, type=Path)
    parser.add_argument('--lulu-dmg', required=True, type=Path)
    parser.add_argument('--lulu-source', required=True, type=Path)
    parser.add_argument('--identity', required=True)
    args = parser.parse_args()
    stage = args.stage.resolve()
    stage.mkdir(parents=True, exist_ok=False)
    verify(args.python_archive, PYTHON_SHA)
    verify(args.lulu_dmg, LULU_SHA)
    app = stage/'AI线路助手 1.3.app'
    res = app/'Contents/Resources'
    for path in [app/'Contents/MacOS', res/'helper', res/'runtime', res/'licenses', stage/'sources']:
        path.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.python_archive) as archive:
        archive.extractall(res/'runtime', filter='data')
    python = res/'runtime/python/bin/python3'
    for cache in (res/'runtime').rglob('__pycache__'):
        shutil.rmtree(cache)
    for name in ['backend.py','guard_status.py','guard_plus.py','speed.py']:
        shutil.copy2(SOURCE/'backend'/name, res/'helper'/name)
    shutil.copy2(ROOT/'work/surge-ai-panel/ai-node-panel.js', res/'helper')
    shutil.copy2(args.lulu_dmg, res/'helper/LuLu_4.5.5.dmg')
    shutil.copy2(args.lulu_source, res/'licenses/LuLu-v4.5.5-source.tar.gz')
    with tarfile.open(args.lulu_source) as archive:
        licenses = [m for m in archive.getmembers() if m.isfile() and m.name.count('/') == 1 and Path(m.name).name.lower() in ('license', 'license.txt', 'license.md')]
        if len(licenses) != 1:
            raise SystemExit('Could not identify upstream LuLu license')
        (res/'licenses/LuLu-GPL-3.0.txt').write_bytes(archive.extractfile(licenses[0]).read())
    (res/'licenses/THIRD_PARTY_NOTICES.txt').write_text(
        'Python 3.12.16, python-build-standalone (20261026), PSF and bundled library licenses.\n'
        'Upstream: https://github.com/astral-sh/python-build-standalone\n'
        'Licenses are preserved under Resources/runtime/python.\n'
        'LuLu 4.5.5, Objective-See, GPL-3.0.\n'
        'Official unmodified installer: Resources/helper/LuLu_4.5.5.dmg\n'
        'Corresponding upstream source: LuLu-v4.5.5-source.tar.gz\n'
        'License: LuLu-GPL-3.0.txt\n'
        'Upstream: https://github.com/objective-see/LuLu/tree/v4.5.5\n')
    (res/'runtime-source.json').write_text(json.dumps({'version':'3.12.16','archive':args.python_archive.name,'sha256':PYTHON_SHA,'upstream':'https://github.com/astral-sh/python-build-standalone/releases/tag/20261026'}, indent=2)+'\n')
    for icon in (SOURCE/'icon').iterdir():
        if icon.is_file() and icon.suffix in ('.png','.icns'):
            shutil.copy2(icon,res/icon.name)
    # Keep the historical source immutable. Apply only distribution/runtime glue
    # to staged copies, so the archived original remains independently verifiable.
    main_source=(SOURCE/'AIHelper.swift').read_text()
    anchor='        let fm = FileManager.default\n'
    assert main_source.count(anchor)==1
    main_source=main_source.replace(anchor,anchor+'        if let bundled = Bundle.main.resourceURL?.appendingPathComponent("runtime/python/bin/python3").path, fm.isExecutableFile(atPath: bundled) { return bundled }\n')
    main_source=main_source.replace('process.arguments = [script] + args','process.arguments = ["-E", "-s", "-B", script] + args')
    anchor='    init() { HelperInstaller.sync() }'
    assert main_source.count(anchor)==1
    main_source=main_source.replace(anchor,'    init() { PackageSmokeCheck.runIfRequested(); HelperInstaller.sync() }')
    (stage/'sources/AIHelper.swift').write_text(main_source)
    for name in ['GuardUI.swift','SetupUI.swift']:
        shutil.copy2(SOURCE/name,stage/'sources'/name)
    shutil.copy2(Path(__file__).with_name('PackageSmokeCheck.swift'),stage/'sources')
    sdk=subprocess.check_output(['xcrun','--show-sdk-path'],text=True).strip()
    run('xcrun','swiftc','-sdk',sdk,'-parse-as-library','-swift-version','6','-target','arm64-apple-macosx14.0','-O',
        *sorted((stage/'sources').glob('*.swift')),'-o',app/'Contents/MacOS/AIHelper')
    info={'CFBundleName':'AI线路助手 1.3','CFBundleDisplayName':'AI线路助手 1.3',
          'CFBundleIdentifier':'local.ai-route-helper','CFBundleExecutable':'AIHelper','CFBundlePackageType':'APPL',
          'CFBundleShortVersionString':'1.3','CFBundleVersion':'4','LSMinimumSystemVersion':'14.0',
          'LSArchitecturePriority':['arm64'],'NSHighResolutionCapable':True,'CFBundleDevelopmentRegion':'zh_CN',
          'CFBundleLocalizations':['zh_CN'],'CFBundleIconFile':'AppIcon'}
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    magic={b'\xcf\xfa\xed\xfe',b'\xca\xfe\xba\xbe',b'\xfe\xed\xfa\xcf',b'\xce\xfa\xed\xfe'}
    binaries=[]
    for p in (res/'runtime').rglob('*'):
        if p.is_file() and not p.is_symlink():
            with p.open('rb') as stream:
                if stream.read(4) in magic:binaries.append(p)
    for p in sorted(binaries,key=lambda p:(p.suffix not in ('.so','.dylib'),str(p))):
        run('codesign','--force','--sign',args.identity,'--options','runtime','--timestamp',p)
    run('codesign','--force','--sign',args.identity,'--options','runtime','--timestamp',app)
    run('codesign','--verify','--deep','--strict',app)
    print(json.dumps({'app':str(app),'signed_runtime_binaries':len(binaries),'version':'1.3','build':'4'}),flush=True)

if __name__=='__main__':main()
