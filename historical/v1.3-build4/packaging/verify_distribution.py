#!/usr/bin/env python3
"""Check the distributable in a clean home without launching its normal UI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, capture_output=True,
                          text=True, timeout=60, **kwargs)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('app',type=Path)
    parser.add_argument('--notarized',action='store_true')
    args=parser.parse_args()
    app=args.app.resolve(); res=app/'Contents/Resources'
    info=plistlib.loads((app/'Contents/Info.plist').read_bytes())
    assert (info['CFBundleShortVersionString'],info['CFBundleVersion'])==('1.3','4')
    assert info['LSMinimumSystemVersion']=='14.0' and info['LSArchitecturePriority']==['arm64']
    run(['codesign','--verify','--deep','--strict',app])
    signature=run(['codesign','-dv','--verbose=4',app]).stderr
    assert 'Developer ID Application:' in signature and 'runtime' in signature and 'Timestamp=' in signature
    allowed={'backend.py','guard_status.py','guard_plus.py','speed.py','ai-node-panel.js','LuLu_4.5.5.dmg'}
    assert {p.name for p in (res/'helper').iterdir()}==allowed
    for name in ('backend.py','guard_status.py','guard_plus.py','speed.py'):
        assert (res/'helper'/name).read_bytes()==(ROOT/'work/ai-route-helper/backend'/name).read_bytes()
    assert hashlib.sha256((res/'helper/LuLu_4.5.5.dmg').read_bytes()).hexdigest()=='c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597'
    assert (res/'licenses/LuLu-v4.5.5-source.tar.gz').is_file()
    assert (res/'licenses/LuLu-GPL-3.0.txt').stat().st_size>30000
    assert (res/'runtime/python/lib/python3.12/LICENSE.txt').is_file()
    forbidden={'connection.json','claude-exit.json','accounts.json','rules.plist','preferences.plist','__pycache__'}
    assert not any(p.name in forbidden or p.suffix=='.conf' for p in app.rglob('*'))
    with tempfile.TemporaryDirectory(prefix='ai-helper-package-check-') as d:
        env={'HOME':d,'PATH':'/nonexistent','PYTHONPATH':'/invalid','PYTHONHOME':'/invalid','LANG':'en_US.UTF-8'}
        result=run([app/'Contents/MacOS/AIHelper','--verify-package'],env=env,cwd=d)
        smoke=json.loads(result.stdout)
        assert smoke['ok'] and smoke['python'].startswith('3.12.')
        assert not (Path(d)/'Library/Application Support/Surge').exists()
    if args.notarized:
        run(['xcrun','stapler','validate',app])
        run(['spctl','--assess','--type','execute','--verbose=2',app])
    print(json.dumps({'version':'1.3','build':'4','architecture':'arm64','minimum_macos':'14.0',
          'signature_verified':True,'clean_home_smoke':True,'python':smoke['python'],
          'original_backend_verified':True,'personal_configs_absent':True,
          'notarized':args.notarized},indent=2))

if __name__=='__main__':main()
