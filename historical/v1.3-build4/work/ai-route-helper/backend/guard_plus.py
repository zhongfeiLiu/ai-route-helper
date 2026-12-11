"""Claude IP 守卫：汇总 LuLu / Surge / IPv6 / WebRTC 状态，并按用户点击执行一键修复。

审计部分不发起任何外网请求，只读本机状态与 Surge 本地 IPC。
修复只在用户确认后执行；需要管理员权限的步骤合并成一次系统授权弹窗。
每次修复都会把可撤销的信息写入 guard-backups/<时间>/manifest.json。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid

import guard_status

CLI = guard_status.CLI
HOME = Path.home() / 'Library/Application Support/Surge/LocalTools/AI-Node-Tools/helper'
CONFIG = HOME / 'guard-config.json'
BACKUPS = HOME / 'guard-backups'
LULU_DMG = HOME / 'LuLu_4.5.5.dmg'
LULU_DMG_SHA256 = 'c84c94912405eb852753fc3b51d79ad816d94c6b3b5aec4db4daf2eb8f357597'
LULU_APP = Path('/Applications/LuLu.app')
LULU_DIR = Path('/Library/Objective-See/LuLu')
LULU_EXT = 'com.objective-see.lulu.extension'
LULU_TEAM = 'VBG97UB4TA'
CLAUDE_DOMAINS = ('claude.ai', 'anthropic.com', 'claude.com')
TOP = '总节点选择'
STUN_RULE = 'PROTOCOL,STUN,REJECT'
ROUTE_RULES = tuple('DOMAIN-SUFFIX,%s,%s' % (d, TOP) for d in CLAUDE_DOMAINS)
SKIP_SERVICES = ('surge', 'tailscale')
CLAUDE_MATCH = ('anthropic', '/applications/claude.app')
BLOCK = 0  # LuLu RULE_STATE_BLOCK


def run(argv, timeout=8):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False)


def safe(fn, default=None):
    try:
        return fn()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, plistlib.InvalidFileException):
        return default


def load_config():
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data):
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


# ---------- LuLu 规则归档（NSKeyedArchiver，只用 plistlib，不实例化 ObjC 类） ----------

def _decode(objects, value, depth=0):
    if depth > 32:
        raise ValueError('archive too deep')
    if isinstance(value, plistlib.UID):
        return None if value.data == 0 else _decode(objects, objects[value.data], depth + 1)
    if isinstance(value, dict):
        if 'NS.keys' in value:
            return {str(_decode(objects, k, depth + 1)): _decode(objects, v, depth + 1)
                    for k, v in zip(value['NS.keys'], value['NS.objects'])}
        if 'NS.objects' in value:
            return [_decode(objects, v, depth + 1) for v in value['NS.objects']]
        return {k: _decode(objects, v, depth + 1) for k, v in value.items() if k != '$class'}
    if isinstance(value, bytes):
        return None
    return value


def _root(archive):
    objects = archive['$objects']
    return objects, objects[archive['$top']['root'].data]


def is_claude_key(key):
    return any(m in str(key).casefold() for m in CLAUDE_MATCH)


def rule_entries(data: bytes):
    """{key: [rule, ...]} for Claude-related keys only."""
    archive = plistlib.loads(data)
    objects, root = _root(archive)
    result = {}
    for k, v in zip(root['NS.keys'], root['NS.objects']):
        key = _decode(objects, k)
        if not is_claude_key(key):
            continue
        item = _decode(objects, v) or {}
        rules = item.get('rules') if isinstance(item, dict) else None
        result[str(key)] = [r for r in (rules or []) if isinstance(r, dict)]
    return result


def effective_block(rules):
    """A key is protected only if it has an enabled block-all rule and no enabled allow rule."""
    enabled = [r for r in rules if not r.get('isDisabled')]
    allow = any(r.get('action') != BLOCK for r in enabled)
    block = any(r.get('action') == BLOCK and r.get('endpointAddr') == '*' and r.get('endpointPort') == '*' for r in enabled)
    return block and not allow


ANTHROPIC_TEAM = 'Q6L2SF6YDW'
CLAUDE_APP = Path('/Applications/Claude.app')
IDENTITY_CACHE = HOME / 'claude-identities.json'
CLASS_CHAINS = {
    'NSMutableDictionary': ['NSMutableDictionary', 'NSDictionary', 'NSObject'],
    'NSMutableArray': ['NSMutableArray', 'NSArray', 'NSObject'],
    'NSMutableSet': ['NSMutableSet', 'NSSet', 'NSObject'],
    'NSDate': ['NSDate', 'NSObject'],
    'Rule': ['Rule', 'NSObject'],
}


def _is_executable_macho(path: Path) -> bool:
    """MH_EXECUTE only (skip dylibs/frameworks); handles thin and fat arm64/x86_64 binaries."""
    try:
        with open(path, 'rb') as f:
            head = f.read(4096)
    except OSError:
        return False
    if len(head) < 16:
        return False
    magic = head[:4]
    if magic == b'\xcf\xfa\xed\xfe':
        return int.from_bytes(head[12:16], 'little') == 2
    if magic == b'\xca\xfe\xba\xbe':
        count = int.from_bytes(head[4:8], 'big')
        if 0 < count < 10 and len(head) >= 8 + 20:
            offset = int.from_bytes(head[16:20], 'big')
            try:
                with open(path, 'rb') as f:
                    f.seek(offset)
                    inner = f.read(16)
                return inner[:4] == b'\xcf\xfa\xed\xfe' and int.from_bytes(inner[12:16], 'little') == 2
            except OSError:
                return False
    return False


def claude_candidate_paths():
    paths = []
    if CLAUDE_APP.is_dir():
        for folder, dirs, files in os.walk(CLAUDE_APP):
            dirs[:] = [d for d in dirs if d not in ('Resources', '_CodeSignature', 'Headers', 'Modules') or folder.endswith('Squirrel.framework/Versions/A')]
            for name in files:
                full = Path(folder) / name
                if name.endswith('.dylib') or not os.access(full, os.X_OK) or full.is_symlink():
                    continue
                if _is_executable_macho(full):
                    paths.append(full)
        # 同一签名身份取最朴素的路径作示例（Claude Helper 而不是 Claude Helper (GPU)）。
        paths.sort(key=lambda p: ('(' in str(p), len(str(p)), str(p)))
    home = Path.home()
    extra = [Path('/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe'),
             Path('/usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe')]
    for link in (Path('/opt/homebrew/bin/claude'), Path('/usr/local/bin/claude'), home / '.local/bin/claude'):
        try:
            extra.append(link.resolve(strict=True))
        except OSError:
            pass
    bundled = home / 'Library/Application Support/Claude/claude-code'
    if bundled.is_dir():
        extra += sorted(bundled.glob('*/*/claude.app/Contents/MacOS/claude'))
    versions = home / '.local/share/claude/versions'
    if versions.is_dir():
        extra += sorted(p for p in versions.iterdir() if p.is_file())
    for path in extra:
        if path.is_file() and path not in paths and _is_executable_macho(path):
            paths.append(path)
    return paths


def code_identity(path: Path):
    res = run(['/usr/bin/codesign', '-dvvv', str(path)], timeout=10)
    text = res.stderr
    ident = re.search(r'^Identifier=(.+)$', text, re.M)
    team = re.search(r'^TeamIdentifier=(.+)$', text, re.M)
    authorities = re.findall(r'^Authority=(.+)$', text, re.M)
    if res.returncode != 0 or not ident or not team or not authorities or '(unavailable)' in authorities[0]:
        return None
    return {'identifier': ident.group(1).strip(), 'team': team.group(1).strip(), 'authorities': [a.strip() for a in authorities]}


def _display_name(path: Path):
    parts = path.parts
    if len(parts) >= 3 and parts[-2] == 'MacOS' and parts[-3] == 'Contents':
        info = safe(lambda: plistlib.loads((path.parent.parent / 'Info.plist').read_bytes()), {}) or {}
        return info.get('CFBundleName') or path.name
    return path.name


def discover_claude(identity=code_identity):
    """Anthropic-signed executables on this Mac → LuLu rule entries keyed by signing identity.

    codesign results are cached by (size, mtime) so the 45 s audit stays cheap."""
    cache = {}
    try:
        cache = json.loads(IDENTITY_CACHE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    fresh, entries, seen = {}, [], set()
    for path in claude_candidate_paths():
        try:
            st = path.stat()
        except OSError:
            continue
        stamp = '%d:%d' % (st.st_size, int(st.st_mtime))
        hit = cache.get(str(path))
        info = hit['info'] if isinstance(hit, dict) and hit.get('stamp') == stamp else identity(path)
        fresh[str(path)] = {'stamp': stamp, 'info': info}
        if not info or info.get('team') != ANTHROPIC_TEAM:
            continue
        key = info['identifier'] + ':' + info['authorities'][0]
        if key in seen:
            continue
        seen.add(key)
        entries.append({'key': key, 'path': str(path), 'name': _display_name(path), 'cs': info})
    if CLAUDE_APP.is_dir():
        # Directory rule: catches any Claude.app process even before its signature is known.
        entries.append({'key': str(CLAUDE_APP) + '/*', 'path': str(CLAUDE_APP) + '/*', 'name': '*', 'cs': None})
    if fresh != cache:
        safe(lambda: (HOME.mkdir(parents=True, exist_ok=True), IDENTITY_CACHE.write_text(json.dumps(fresh), encoding='utf-8')))
    return entries


def empty_archive() -> bytes:
    objects = ['$null', {'NS.keys': [], 'NS.objects': [], '$class': plistlib.UID(2)},
               {'$classname': 'NSMutableDictionary', '$classes': CLASS_CHAINS['NSMutableDictionary']}]
    return plistlib.dumps({'$version': 100000, '$archiver': 'NSKeyedArchiver', '$top': {'root': plistlib.UID(1)}, '$objects': objects},
                          fmt=plistlib.FMT_BINARY, sort_keys=False)


def add_block_entries(current: bytes, entries) -> bytes:
    """Write a block-all LuLu rule for each entry, replacing any same-key entry, in LuLu's own archive layout."""
    cur = plistlib.loads(current)
    objs, root = _root(cur)
    classes = {o['$classname']: i for i, o in enumerate(objs) if isinstance(o, dict) and '$classname' in o}
    nil = plistlib.UID(0)

    def add(value):
        objs.append(value)
        return plistlib.UID(len(objs) - 1)

    def cls(name):
        if name not in classes:
            classes[name] = add({'$classname': name, '$classes': CLASS_CHAINS[name]}).data
        return plistlib.UID(classes[name])

    def ns_dict(pairs):
        keys = [add(k) for k, _ in pairs]
        return add({'NS.keys': keys, 'NS.objects': [v for _, v in pairs], '$class': cls('NSMutableDictionary')})

    def cs_info(info):
        authorities = add({'NS.objects': [add(a) for a in info['authorities']], '$class': cls('NSMutableArray')})
        return ns_dict([('signatureIdentifier', add(info['identifier'])), ('signatureStatus', add(0)),
                        ('signatureSigner', add(3)), ('signatureAuthorities', authorities)])

    existing = [_decode(objs, k) for k in root['NS.keys']]
    for entry in entries:
        cs = entry.get('cs')
        rule = add({'uuid': add(str(uuid.uuid4()).upper()), 'isDisabled': nil, 'endpointAddr': add('*'),
                    'isEndpointAddrRegex': add(0), 'scope': nil, 'type': add(3), 'key': add(entry['key']),
                    'path': add(entry['path']), 'action': add(BLOCK),
                    'creation': add({'NS.time': time.time() - 978307200, '$class': cls('NSDate')}),
                    'endpointHost': nil, 'expiration': nil, 'csInfo': cs_info(cs) if cs else nil, 'pid': nil,
                    'endpointPort': add('*'), 'name': add(entry['name']), '$class': cls('Rule')})
        pairs = [('rules', add({'NS.objects': [rule], '$class': cls('NSMutableArray')}))]
        if cs:
            pairs.append(('signingInfo', cs_info(cs)))
        pairs.append(('paths', add({'NS.objects': [add(entry['path'])], '$class': cls('NSMutableSet')})))
        value = ns_dict(pairs)
        if entry['key'] in existing:
            root['NS.objects'][existing.index(entry['key'])] = value
        else:
            root['NS.keys'].append(add(entry['key']))
            root['NS.objects'].append(value)
            existing.append(entry['key'])
    return plistlib.dumps(cur, fmt=plistlib.FMT_BINARY, sort_keys=False)


# ---------- 状态读取 ----------

def lulu_status(discover=discover_claude):
    info = {'installed': LULU_APP.is_dir(), 'version': None, 'extension_active': None, 'app_running': None,
            'extension_running': None, 'disabled': None, 'passive': None, 'allow_localhost': None,
            'rules_required': 0, 'rules_ok': 0, 'rules_missing': [], 'rules_readable': False}
    info['version'] = safe(lambda: plistlib.loads((LULU_APP / 'Contents/Info.plist').read_bytes()).get('CFBundleShortVersionString'))
    out = safe(lambda: run(['/usr/bin/systemextensionsctl', 'list']).stdout, '')
    if out:
        line = next((l for l in out.splitlines() if LULU_EXT in l), '')
        info['extension_active'] = '[activated enabled]' in line
    info['app_running'] = safe(lambda: run(['/usr/bin/pgrep', '-x', 'LuLu']).returncode == 0)
    info['extension_running'] = safe(lambda: run(['/usr/bin/pgrep', '-f', LULU_EXT + '.systemextension']).returncode == 0)
    prefs = safe(lambda: plistlib.loads((LULU_DIR / 'preferences.plist').read_bytes()), {}) or {}
    for out_key, in_key in (('disabled', 'disabled'), ('passive', 'passiveMode'), ('allow_localhost', 'allowLocalHost')):
        if isinstance(prefs.get(in_key), bool):
            info[out_key] = prefs[in_key]
    current = safe(lambda: rule_entries((LULU_DIR / 'rules.plist').read_bytes()))
    required = [e['key'] for e in (discover() if discover else [])]
    info['rules_required'] = len(required)
    if current is not None:
        info['rules_readable'] = True
        info['rules_missing'] = [k for k in required if not effective_block(current.get(k, []))]
        info['rules_ok'] = len(required) - len(info['rules_missing'])
    return info


def surge_status():
    info = {'temp_rules': None, 'routes': {}, 'route_direct': [], 'route_unknown': []}
    out = safe(lambda: run([CLI, '--raw', 'rule', 'temp', 'list']))
    if out is not None and out.returncode == 0:
        info['temp_rules'] = safe(lambda: json.loads(out.stdout).get('rules'), None)
    for domain in CLAUDE_DOMAINS:
        res = safe(lambda: run([CLI, 'rule', 'match', domain]))
        policy = None
        if res is not None and res.returncode == 0:
            m = re.search(r'^Policy:\s*(.+?)\s*$', res.stdout, re.M)
            policy = m.group(1) if m else None
        info['routes'][domain] = policy
        if policy is None:
            info['route_unknown'].append(domain)
        elif policy.upper() == 'DIRECT':
            info['route_direct'].append(domain)
    return info


def network_services():
    out = safe(lambda: run(['/usr/sbin/networksetup', '-listallnetworkservices']).stdout, '') or ''
    services = []
    for line in out.splitlines()[1:]:
        name = line.lstrip('*').strip()
        if not name or line.startswith('*') or any(s in name.casefold() for s in SKIP_SERVICES):
            continue
        info = safe(lambda: run(['/usr/sbin/networksetup', '-getinfo', name]).stdout, '') or ''
        m = re.search(r'^IPv6:\s*(.+?)\s*$', info, re.M)
        services.append({'name': name, 'ipv6': m.group(1) if m else None})
    return services


# ---------- 汇总 ----------

def full_audit():
    base = guard_status.snapshot_guard()
    lulu, surge, config = lulu_status(), surge_status(), load_config()
    reapplied = maintain(surge, config)
    if reapplied:
        surge = surge_status()
    services = network_services()
    v6_auto = [s['name'] for s in services if s['ipv6'] and s['ipv6'].lower() == 'automatic']
    findings = []

    def add(id_, title, detail, severity, fix=None, admin=False, fix_label=None):
        findings.append({'id': id_, 'title': title, 'detail': detail, 'severity': severity,
                         'fix': fix, 'admin': admin, 'fix_label': fix_label})

    lulu_ok = False
    if not lulu['installed']:
        add('lulu_missing', 'LuLu 防火墙未安装', 'Claude 的出站流量没有系统级拦截。', 'critical', 'lulu_install', True, '安装 LuLu（随后需在系统设置中允许扩展）')
    else:
        if lulu['extension_active'] is False:
            add('lulu_ext_inactive', 'LuLu 网络扩展未启用', '扩展未激活时规则不生效。需要在系统设置中允许 LuLu 的网络扩展。', 'critical', 'lulu_open', False, '打开 LuLu 并按提示允许')
        elif lulu['extension_running'] is False:
            add('lulu_ext_stopped', 'LuLu 过滤进程未运行', '过滤进程退出后规则不生效。', 'critical', 'lulu_open', False, '打开 LuLu 重新拉起')
        if lulu['disabled'] is True:
            add('lulu_disabled', 'LuLu 已被关闭', '防火墙处于关闭状态，规则不生效。', 'critical', 'lulu_enable', True, '重新开启 LuLu')
        if not lulu['rules_readable']:
            add('lulu_rules_unknown', '无法读取 LuLu 规则', '规则文件不可读，无法确认 Claude 是否被限制。', 'warning')
        elif lulu['rules_missing']:
            add('lulu_rules_missing', 'Claude 拦截规则缺失 %d 条' % len(lulu['rules_missing']),
                '缺少规则的 Claude 组件可以绕过 Surge 直连，暴露真实 IP。', 'critical', 'lulu_rules', True, '恢复已验证的 Claude 拦截规则')
        if lulu['app_running'] is False and lulu['extension_running']:
            add('lulu_app_closed', 'LuLu 界面未运行', '规则仍生效；但新程序联网时不会弹出提示。', 'info', 'lulu_open', False, '打开 LuLu')
        lulu_ok = bool(lulu['extension_active'] and lulu['extension_running'] is not False and lulu['disabled'] is False
                       and lulu['rules_readable'] and not lulu['rules_missing'] and lulu['rules_required'] > 0)

    s = base['surge']
    if s['running'] is False:
        add('surge_not_running', 'Surge 未运行', 'Claude 只能经本机代理出网；Surge 不在时 Claude 将无法联网（不会泄露）。', 'critical', 'surge_open', False, '打开 Surge')
    else:
        if s['outbound_mode'] == 'direct':
            add('surge_direct', 'Surge 处于直连模式', '所有流量直接走本地网络，Claude 访问会暴露真实 IP。', 'critical', 'rule_mode', False, '切回规则模式')
        if base['proxy']['matches_expected'] is False:
            add('proxy_mismatch', '系统代理未指向 Surge', 'HTTP/HTTPS 系统代理没有指向 127.0.0.1:6152。', 'critical', 'system_proxy', False, '开启 Surge 系统代理')
        if s['enhanced_mode_enabled'] is False:
            add('enhanced_off', 'Surge 增强模式未开启', '不读系统代理的程序和 UDP（含 WebRTC）会绕过 Surge 直连。', 'warning', 'enhanced_mode', False, '开启增强模式')
        if surge['route_direct']:
            add('claude_route_direct', 'Claude 域名被分流到直连', '、'.join(surge['route_direct']) + ' 当前匹配 DIRECT。', 'critical', 'claude_route', False, '强制 Claude 域名走总节点选择')
        elif surge['route_unknown'] and s['running']:
            add('claude_route_unknown', '无法确认 Claude 域名分流', '未能读取 Surge 规则匹配结果。', 'warning')
        temp = surge['temp_rules']
        if temp is not None and STUN_RULE not in temp:
            add('webrtc_open', 'WebRTC 可能暴露真实 IP', '浏览器里使用 claude.ai 时，WebRTC 的 STUN 请求可探测本机地址。拦截后网页视频通话可能改走中继或失败。',
                'warning', 'stun_block', False, '在 Surge 中拦截 STUN')
    if base['ipv6']['global_unicast_present'] and v6_auto:
        add('ipv6_available', '本机有公网 IPv6 地址', '运营商 IPv6 可能绕过代理直接暴露真实地址。将改为仅本地链路（不影响 IPv4 与局域网）：' + '、'.join(v6_auto),
            'critical', 'ipv6_off', True, '关闭公网 IPv6')
    legacy = base['legacy']
    if legacy['launchd_loaded'] and legacy['known_legacy_version']:
        if lulu_ok:
            add('legacy_active', '旧出口哨兵仍在运行', '旧版存在误解冻缺陷，且会冻结 ChatGPT/Codex。LuLu 已接管防护，可安全停用。', 'warning', 'legacy_retire', False, '停用旧哨兵（保留备份可撤销）')
        else:
            add('legacy_active', '旧出口哨兵存在缺陷', '旧版存在误解冻缺陷；需先完成 LuLu 防护再停用它。', 'warning')
    if legacy['frozen_marker_exists']:
        add('legacy_frozen', '有进程被旧哨兵冻结', '被冻结的 Claude/ChatGPT 进程会一直无响应。', 'warning', 'legacy_retire' if lulu_ok else None, False, '解冻并停用旧哨兵')

    limits = [
        {'id': 'localhost_exempt', 'title': 'Claude 只允许连本机代理', 'detail': 'LuLu 拦截 Claude 的一切外连，只放行 127.0.0.1 上的 Surge，这是有意设计。'},
        {'id': 'dns', 'title': 'DNS 由系统解析', 'detail': '域名查询经系统解析器发出，只暴露“查询了哪个域名”给 DNS 服务器，不会把真实 IP 交给 Anthropic。'},
        {'id': 'browser', 'title': '浏览器网页版不受 LuLu 规则约束', 'detail': '浏览器流量依赖 Surge 增强模式与 STUN 拦截；最稳妥是使用 Claude 桌面版或 CLI。'},
    ]
    critical = sum(f['severity'] == 'critical' for f in findings)
    warning = sum(f['severity'] == 'warning' for f in findings)
    level = 'risk' if critical else ('partial' if warning else 'protected')
    title = {'risk': '存在泄露风险', 'partial': '基本防护 · 有可改进项', 'protected': '已防护'}[level]
    fixable = [f for f in findings if f['fix'] and f['severity'] != 'info']
    return {**base, 'schema': 2, 'level': level, 'title': title, 'summary': title,
            'strict_verified': False, 'findings': findings, 'limits': limits,
            'fixable_count': len(fixable), 'needs_admin': any(f['admin'] for f in fixable),
            'lulu': lulu, 'routes': surge['routes'], 'stun_blocked': surge['temp_rules'] is not None and STUN_RULE in (surge['temp_rules'] or []),
            'ipv6_services': services, 'reapplied': reapplied, 'undo_available': latest_manifest() is not None}


def maintain(surge, config):
    """Surge 临时规则在 Surge 重启后会丢失；用户开启过的保护项自动补回。"""
    temp = surge.get('temp_rules')
    if temp is None:
        return []
    wanted = ([STUN_RULE] if config.get('stun_block') else []) + (list(ROUTE_RULES) if config.get('claude_route') else [])
    added = []
    for rule in wanted:
        if rule not in temp:
            res = safe(lambda: run([CLI, '--raw', 'rule', 'temp', 'add', rule]))
            if res is not None and res.returncode == 0:
                added.append(rule)
    return added


# ---------- 修复 ----------

class FixError(Exception):
    pass


def latest_manifest():
    if not BACKUPS.is_dir():
        return None
    def undoable(p):
        try:
            return bool(json.loads((p / 'manifest.json').read_text(encoding='utf-8')).get('undo'))
        except (OSError, ValueError):
            return False
    items = sorted(p for p in BACKUPS.iterdir() if (p / 'manifest.json').is_file() and not (p / 'undone').exists() and undoable(p))
    return items[-1] if items else None


def applescript_string(text: str) -> str:
    # AppleScript 字符串只认 \\ 和 \" 两种转义；中文必须原样保留（不能用 json.dumps 的 \\uXXXX）。
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def admin_applescript(command: str, reason: str) -> str:
    return 'do shell script %s with administrator privileges with prompt %s' % (applescript_string(command), applescript_string(reason))


def run_admin(script: str, reason: str, timeout=300):
    """把 root 步骤写入私有临时目录，并通过系统授权弹窗执行一次。"""
    workdir = Path(tempfile.mkdtemp(prefix='guard-root-', dir=HOME))
    try:
        path = workdir / 'fix.sh'
        path.write_text('#!/bin/sh\nset -eu\n' + script, encoding='utf-8')
        os.chmod(path, 0o700)
        command = '/bin/sh ' + shlex.quote(str(path))
        apple = admin_applescript(command, reason)
        res = run(['/usr/bin/osascript', '-e', apple], timeout=timeout)
        if res.returncode != 0:
            if '-128' in res.stderr:
                raise FixError('已取消管理员授权，未做修改。')
            raise FixError('管理员步骤执行失败：' + res.stderr.strip()[-160:])
        return res.stdout
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def surge(*args, error='Surge 未接受此操作。'):
    res = run([CLI, '--raw', *args], timeout=20)
    if res.returncode != 0:
        raise FixError(error)
    return res.stdout


def apply_fixes(ids, audit=None):
    audit = audit or full_audit()
    available = {f['fix'] for f in audit['findings'] if f['fix']}
    ids = [i for i in dict.fromkeys(ids) if i in available] if ids else [f['fix'] for f in audit['findings'] if f['fix'] and f['severity'] != 'info']
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {'results': [], 'message': '没有需要修复的项目。'}
    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup = BACKUPS / stamp
    backup.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = {'created_at': stamp, 'undo': []}
    results = []
    config = load_config()

    def done(i, ok, msg):
        results.append({'id': i, 'ok': ok, 'message': msg})

    # 1) 不需要管理员的 Surge 修复
    simple = {
        'surge_open': lambda: run(['/usr/bin/open', '-a', 'Surge']),
        'rule_mode': lambda: surge('mode', 'set', 'rule'),
        'system_proxy': lambda: surge('feature', 'set', 'system-proxy', 'on'),
        'enhanced_mode': lambda: surge('feature', 'set', 'enhanced-mode', 'on'),
    }
    for i in ids:
        if i in simple:
            try:
                simple[i]()
                done(i, True, '已完成')
            except (FixError, OSError, subprocess.SubprocessError) as e:
                done(i, False, str(e))
    if 'stun_block' in ids:
        try:
            surge('rule', 'temp', 'add', STUN_RULE)
            config['stun_block'] = True
            manifest['undo'].append({'kind': 'temp_rules', 'rules': [STUN_RULE], 'config': 'stun_block'})
            done('stun_block', True, '已拦截 STUN；Surge 重启后助手会自动补回')
        except FixError as e:
            done('stun_block', False, str(e))
    if 'claude_route' in ids:
        try:
            for rule in ROUTE_RULES:
                surge('rule', 'temp', 'add', rule)
            config['claude_route'] = True
            manifest['undo'].append({'kind': 'temp_rules', 'rules': list(ROUTE_RULES), 'config': 'claude_route'})
            done('claude_route', True, 'Claude 域名已强制走总节点选择')
        except FixError as e:
            done('claude_route', False, str(e))
    save_config(config)

    # 2) 需要管理员的步骤合并为一次授权
    root, admin_ids, restart_lulu = [], [], False
    if 'ipv6_off' in ids:
        services = [s for s in audit['ipv6_services'] if s['ipv6'] and s['ipv6'].lower() == 'automatic']
        for s in services:
            root.append('/usr/sbin/networksetup -setv6linklocal %s' % shlex.quote(s['name']))
        manifest['undo'].append({'kind': 'ipv6', 'services': [s['name'] for s in services]})
        admin_ids.append('ipv6_off')
    if 'lulu_rules' in ids:
        rules_path = LULU_DIR / 'rules.plist'
        current = rules_path.read_bytes() if rules_path.is_file() else empty_archive()
        (backup / 'lulu-rules-before.plist').write_bytes(current)
        missing = set(audit['lulu']['rules_missing'])
        merged = add_block_entries(current, [e for e in discover_claude() if e['key'] in missing])
        staged = backup / 'lulu-rules-new.plist'
        staged.write_bytes(merged)
        check = rule_entries(merged)
        if any(not effective_block(check.get(k, [])) for k in audit['lulu']['rules_missing']):
            raise FixError('生成的 LuLu 规则未通过自检，已中止。')
        root.append('/usr/bin/install -o root -g wheel -m 644 %s %s' % (shlex.quote(str(staged)), shlex.quote(str(LULU_DIR / 'rules.plist'))))
        restart_lulu = True
        admin_ids.append('lulu_rules')
    if 'lulu_enable' in ids:
        root.append('/usr/libexec/PlistBuddy -c "Set :disabled false" %s' % shlex.quote(str(LULU_DIR / 'preferences.plist')))
        restart_lulu = True
        admin_ids.append('lulu_enable')
    if 'lulu_install' in ids:
        digest = hashlib.sha256(LULU_DMG.read_bytes()).hexdigest() if LULU_DMG.is_file() else None
        if digest != LULU_DMG_SHA256:
            done('lulu_install', False, '本地 LuLu 安装包缺失或校验失败。')
        else:
            mnt = '/tmp/ai-helper-lulu-mnt'
            root.append('/bin/mkdir -p %s; /usr/bin/hdiutil attach -nobrowse -readonly -mountpoint %s %s >/dev/null' % (mnt, mnt, shlex.quote(str(LULU_DMG))))
            root.append('/usr/bin/codesign --verify --deep --strict %s/LuLu.app' % mnt)
            root.append('/usr/bin/codesign -dv %s/LuLu.app 2>&1 | /usr/bin/grep -q "TeamIdentifier=%s"' % (mnt, LULU_TEAM))
            root.append('/usr/bin/ditto %s/LuLu.app /Applications/LuLu.app; /usr/bin/hdiutil detach %s >/dev/null || true' % (mnt, mnt))
            admin_ids.append('lulu_install')
    if restart_lulu:
        # 扩展只在启动时读规则；结束进程后系统会自动拉起并重新加载。
        root.append('/usr/bin/killall -9 %s >/dev/null 2>&1 || true' % LULU_EXT)
    if root:
        try:
            run_admin('\n'.join(root) + '\n', 'AI 线路助手需要管理员权限来修复 Claude 防护项。')
            for i in admin_ids:
                done(i, True, '已完成')
        except (FixError, subprocess.SubprocessError) as e:
            manifest['undo'] = [u for u in manifest['undo'] if u['kind'] != 'ipv6']
            for i in admin_ids:
                done(i, False, str(e))
    if restart_lulu and any(r['id'] in ('lulu_rules', 'lulu_enable') and r['ok'] for r in results):
        for _ in range(20):
            time.sleep(0.5)
            if safe(lambda: run(['/usr/bin/pgrep', '-f', LULU_EXT + '.systemextension']).returncode == 0):
                break
        else:
            run(['/usr/bin/open', '-a', 'LuLu'])

    # 3) 打开 LuLu（激活扩展需要用户在系统设置中确认）
    if 'lulu_open' in ids or any(r['id'] == 'lulu_install' and r['ok'] for r in results):
        res = safe(lambda: run(['/usr/bin/open', '-a', 'LuLu']))
        done('lulu_open', bool(res and res.returncode == 0), '已打开 LuLu；如系统提示，请允许其网络扩展')

    # 4) 停用旧哨兵：仅在 LuLu 防护完整时
    if 'legacy_retire' in ids:
        after = lulu_status()
        if after['rules_missing'] or not after['extension_active'] or after['disabled']:
            done('legacy_retire', False, 'LuLu 防护尚未完整，暂不停用旧哨兵。')
        else:
            try:
                manifest['undo'].append(retire_legacy(backup))
                done('legacy_retire', True, '旧哨兵已停用，备份可撤销')
            except (FixError, OSError) as e:
                done('legacy_retire', False, str(e))

    (backup / 'manifest.json').write_text(json.dumps({**manifest, 'results': results}, ensure_ascii=False, indent=1), encoding='utf-8')
    ok = sum(r['ok'] for r in results)
    return {'results': results, 'message': '已修复 %d / %d 项。' % (ok, len(results))}


def retire_legacy(backup: Path):
    uid = os.getuid()
    label = guard_status.LABEL
    plist = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
    base = Path.home() / 'Library/Application Support/egress-sentinel'
    run(['/bin/launchctl', 'bootout', 'gui/%d/%s' % (uid, label)])
    frozen = base / '.frozen'
    if frozen.is_file():
        lines = frozen.read_text(encoding='utf-8', errors='replace').splitlines()
        for pid in (lines[1].split() if len(lines) > 1 else []):
            if pid.isdecimal():
                comm = safe(lambda: run(['/bin/ps', '-o', 'comm=', '-p', pid]).stdout.strip(), '') or ''
                if 'Claude' in comm or 'ChatGPT' in comm or comm.endswith('claude'):
                    safe(lambda: os.kill(int(pid), 18))  # SIGCONT
        shutil.move(str(frozen), str(backup / 'sentinel.frozen'))
    moved = backup / (label + '.plist')
    if plist.is_file():
        shutil.move(str(plist), str(moved))
    return {'kind': 'legacy', 'plist': str(plist), 'backup': str(moved)}


def undo_last():
    folder = latest_manifest()
    if folder is None:
        return {'message': '没有可撤销的修复。'}
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    config, notes, root = load_config(), [], []
    for item in reversed(manifest.get('undo', [])):
        if item['kind'] == 'temp_rules':
            for rule in item['rules']:
                safe(lambda: run([CLI, '--raw', 'rule', 'temp', 'remove', rule]))
            config[item['config']] = False
            notes.append('已移除临时规则')
        elif item['kind'] == 'ipv6':
            root += ['/usr/sbin/networksetup -setv6automatic %s' % shlex.quote(s) for s in item['services']]
        elif item['kind'] == 'legacy':
            if Path(item['backup']).is_file():
                shutil.move(item['backup'], item['plist'])
                run(['/bin/launchctl', 'bootstrap', 'gui/%d' % os.getuid(), item['plist']])
                notes.append('已恢复旧哨兵')
    save_config(config)
    if root:
        run_admin('\n'.join(root) + '\n', 'AI 线路助手需要管理员权限来恢复 IPv6 设置。')
        notes.append('已恢复 IPv6')
    (folder / 'undone').write_text(time.strftime('%F %T'), encoding='utf-8')
    return {'message': '已撤销上次修复：' + ('、'.join(dict.fromkeys(notes)) or '无需操作') + '。LuLu 规则不撤销。'}
