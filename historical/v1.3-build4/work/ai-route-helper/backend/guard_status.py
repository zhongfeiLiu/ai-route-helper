"""Offline-only audit of the existing egress sentinel; never enables protection.

No HTTP, DNS, socket probes, shell execution, process signals, rule writes, or
legacy sentinel execution. Interface addresses are parsed in memory and only
aggregate IPv6 presence/count leave this module. Loaded launchd state is not a
protection guarantee. A strict safety verdict is intentionally never issued.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from typing import Callable

LABEL = 'com.dsh.egress-sentinel'
CLI = '/Applications/Surge.app/Contents/Applications/surge-cli'
KNOWN_LEGACY_SHA256 = '914d7cc5214a4cc77838b9100b70ebb73a3572147fb8074168ff3c4e7f301cc7'
MAX_OUTPUT = 512 * 1024
GLOBAL_UNICAST = ipaddress.IPv6Network('2000::/3')


def _run(argv: list[str], *, timeout: int = 5) -> subprocess.CompletedProcess:
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, encoding='utf-8',
                          errors='replace', timeout=timeout, check=False, shell=False)


def _regular_stat(path: Path):
    try:
        result = path.lstat()
        return result if stat.S_ISREG(result.st_mode) else None
    except OSError:
        return None


def _known_script(path: Path) -> bool:
    metadata = _regular_stat(path)
    if metadata is None or metadata.st_size > 128 * 1024:
        return False
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == KNOWN_LEGACY_SHA256
    except OSError:
        return False


def _scalar(output: str, key: str) -> str | None:
    match = re.search(r'^\s*' + re.escape(key) + r'\s*:\s*([^\r\n]+?)\s*$', output, re.M)
    return match.group(1) if match else None


def _port(value: str | None) -> int | None:
    if value is None or not value.isdecimal():
        return None
    port = int(value)
    return port if 0 < port < 65536 else None


def _loopback(value: str | None) -> bool | None:
    if value is None:
        return None
    try:
        return ipaddress.ip_address(value.strip('[]')).is_loopback
    except ValueError:
        # Do not resolve hostnames, even localhost. There are no network lookups.
        return False


def _proxy(output: str) -> dict:
    h_on = _scalar(output, 'HTTPEnable')
    s_on = _scalar(output, 'HTTPSEnable')
    h_host = _scalar(output, 'HTTPProxy')
    s_host = _scalar(output, 'HTTPSProxy')
    h_port = _port(_scalar(output, 'HTTPPort'))
    s_port = _port(_scalar(output, 'HTTPSPort'))
    # An absent enable key in a valid scutil dictionary means no configured proxy.
    http_enabled = h_on == '1' if h_on in (None, '0', '1') else None
    https_enabled = s_on == '1' if s_on in (None, '0', '1') else None
    match = (http_enabled is True and https_enabled is True and
             h_host == '127.0.0.1' and s_host == '127.0.0.1' and
             h_port == 6152 and s_port == 6152)
    return {'http_enabled': http_enabled, 'https_enabled': https_enabled,
            'http_host_loopback': _loopback(h_host), 'https_host_loopback': _loopback(s_host),
            'http_port': h_port, 'https_port': s_port,
            'matches_expected': match if http_enabled is not None and https_enabled is not None else None}


def _ipv6_count(output: str) -> int:
    addresses = set()
    for match in re.finditer(r'^\s+inet6\s+(\S+)', output, re.M):
        try:
            address = ipaddress.IPv6Address(match.group(1).split('%', 1)[0])
        except ValueError:
            continue
        if address in GLOBAL_UNICAST and address.is_global and not address.is_multicast:
            addresses.add(address)
    return len(addresses)


def snapshot_guard(*, runner: Callable = _run, home: Path | None = None,
                   uid: int | None = None, now_ms: int | None = None) -> dict:
    """Return a conservative fixed-shape audit; injection hooks are for offline tests."""
    home = Path.home() if home is None else Path(home)
    uid = os.getuid() if uid is None else uid
    timestamp = int(time.time() * 1000) if now_ms is None else now_ms
    base = home / 'Library/Application Support/egress-sentinel'
    script = base / 'sentinel.sh'
    launch_agent = home / 'Library/LaunchAgents' / (LABEL + '.plist')
    tick = _regular_stat(base / '.tick')
    frozen = _regular_stat(base / '.frozen')
    errors: list[str] = []
    unknown_proxy = {key: None for key in ('http_enabled', 'https_enabled', 'http_host_loopback',
                                          'https_host_loopback', 'http_port', 'https_port', 'matches_expected')}
    result = {
        'schema': 1, 'audited_at': timestamp, 'audit_mode': 'offline_only',
        'status': 'incomplete', 'strict_verified': False, 'title': '严格防护未验证',
        'summary': '仅本地审计；没有验证所有出站流量均被阻断。',
        'legacy': {
            'installed': _regular_stat(script) is not None and _regular_stat(launch_agent) is not None,
            'known_legacy_version': _known_script(script), 'launchd_loaded': None,
            'launchd_state': 'unknown', 'interval_seconds': None, 'last_exit_code': None,
            # This file is only touched after a successful local-layer check. It is
            # NOT a scheduler heartbeat and not an egress-probe success timestamp.
            'local_pass_trace_at': int(tick.st_mtime * 1000) if tick else None,
            'frozen_marker_exists': frozen is not None, 'frozen_processes_verified': False,
        },
        'proxy': unknown_proxy,
        'surge': {'running': None, 'system_proxy_enabled': None,
                  'enhanced_mode_enabled': None, 'outbound_mode': 'unknown'},
        'ipv6': {'global_unicast_present': None, 'global_unicast_count': None, 'blocked_verified': False},
        'webrtc': {'status': 'not_verified', 'network_test_performed': False},
        'enforcement': {'kernel_block_verified': False, 'fail_closed_verified': False},
        'findings': [], 'errors': errors,
    }

    def call(argv: list[str], error: str):
        try:
            completed = runner(argv, timeout=5)
            if not isinstance(completed.stdout, str) or len(completed.stdout) > MAX_OUTPUT:
                errors.append(error)
                return None
            return completed
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
            errors.append(error)
            return None

    def finding(identifier: str, title: str, detail: str, severity: str = 'warning'):
        result['findings'].append({'id': identifier, 'title': title, 'detail': detail, 'severity': severity})

    target = 'gui/%d/%s' % (uid, LABEL)
    launchd = call(['/bin/launchctl', 'print', target], '无法读取旧守卫的调度状态。')
    if launchd is not None:
        if launchd.returncode == 0 and re.match(re.escape(target) + r'\s*=\s*\{', launchd.stdout):
            result['legacy']['launchd_loaded'] = True
            state = re.search(r'^\tstate = ([^\r\n]+)', launchd.stdout, re.M)
            if state:
                raw_state = state.group(1).strip()
                result['legacy']['launchd_state'] = raw_state if raw_state in ('running', 'not running', 'waiting', 'exited') else 'unknown'
            interval = re.search(r'^\trun interval = (\d+) seconds\s*$', launchd.stdout, re.M)
            if interval:
                result['legacy']['interval_seconds'] = int(interval.group(1))
            last_exit = re.search(r'^\tlast exit code = (-?\d+)\s*$', launchd.stdout, re.M)
            if last_exit:
                result['legacy']['last_exit_code'] = int(last_exit.group(1))
        elif launchd.returncode != 0 and isinstance(launchd.stderr, str) and re.search(r'Could not find (?:specified )?service|service not found', launchd.stderr, re.I):
            result['legacy']['launchd_loaded'] = False
            result['legacy']['launchd_state'] = 'unloaded'
        else:
            errors.append('无法确认旧守卫是否已加载。')

    proxy = call(['/usr/sbin/scutil', '--proxy'], '无法读取系统代理配置。')
    if proxy is not None:
        if proxy.returncode == 0 and '<dictionary>' in proxy.stdout:
            result['proxy'] = _proxy(proxy.stdout)
        else:
            errors.append('系统代理配置不可用。')

    process = call(['/usr/bin/pgrep', '-x', 'Surge'], '无法读取 Surge 进程状态。')
    if process is not None and process.returncode in (0, 1):
        result['surge']['running'] = process.returncode == 0
    elif process is not None:
        errors.append('无法确认 Surge 是否正在运行。')

    # CLI status reads local Surge IPC. It does not run a script, request an
    # endpoint, or change rules/mode. Extract only three non-sensitive fields.
    status = call([CLI, '--raw', 'status'], '无法读取 Surge 本地状态。')
    if status is not None:
        try:
            parsed = json.loads(status.stdout)
            if status.returncode != 0 or not isinstance(parsed, dict):
                raise ValueError('bad status')
            features = parsed.get('features', {})
            if not isinstance(features, dict):
                raise ValueError('bad features')
            for output_key, input_key in [('system_proxy_enabled', 'system-proxy'), ('enhanced_mode_enabled', 'enhanced-mode')]:
                value = features.get(input_key)
                result['surge'][output_key] = value if isinstance(value, bool) else None
            mode = parsed.get('mode')
            if mode in ('rule', 'direct', 'global'):
                result['surge']['outbound_mode'] = mode
        except (ValueError, TypeError):
            errors.append('Surge 返回的本地状态无法识别。')

    interface = call(['/sbin/ifconfig'], '无法读取本机 IPv6 配置。')
    if interface is not None:
        if interface.returncode == 0 and re.search(r'^\S+: flags=', interface.stdout, re.M):
            count = _ipv6_count(interface.stdout)
            result['ipv6']['global_unicast_count'] = count
            result['ipv6']['global_unicast_present'] = count > 0
        else:
            errors.append('本机 IPv6 配置不可用。')

    finding('strict_unverified', '严格防护未验证',
            '本次只读取本地状态；没有建立或验证覆盖 IPv4、IPv6、UDP 与 WebRTC 的网络级阻断。', 'critical')
    if result['legacy']['known_legacy_version']:
        finding('legacy_fail_open', '旧守卫存在误解冻缺陷',
                '旧版只在出口探测轮次记录故障，下一轮可能在未重新验证出口时恢复进程。', 'critical')
        finding('legacy_lookup_unproxied', '旧版查询未强制代理',
                '旧版 IP 归属查询没有显式指定代理，未知国家结果也可能放行。', 'critical')
        finding('legacy_proxy_host_unchecked', '旧版未核对代理地址',
                '旧版只检查启用状态和端口；本次本地审计另行检查回环地址及固定端口。')
    else:
        finding('legacy_implementation_unverified', '旧守卫实现未确认',
                '未识别到已审计的旧版实现，不能沿用旧版本的保护结论。')
    if result['legacy']['launchd_loaded'] is True:
        result['summary'] = '旧守卫已加载，但保护不完整；不等于已阻断泄漏。'
        finding('scheduled_not_protected', '已加载仅表示定时调度',
                '周期进程暂时不运行是正常现象；退出码 0、最近本地检查痕迹均不是网络防泄漏保证。', 'info')
    elif result['legacy']['launchd_loaded'] is False:
        result['summary'] = '旧守卫未加载；严格防护尚未建立。'
        finding('legacy_unloaded', '旧守卫未加载', '当前用户的定时守卫任务未加载。', 'critical')
    if result['proxy']['matches_expected'] is False:
        finding('proxy_mismatch', '系统代理与预期不符',
                'HTTP 和 HTTPS 代理没有同时启用并严格指向 127.0.0.1:6152。', 'critical')
    if result['legacy']['frozen_marker_exists']:
        finding('frozen_unverified', '检测到旧冻结标记',
                '未核验所记录进程的启动身份与停止状态，不能据此认定全部 Claude 流量已阻断，也不会自动解冻。', 'critical')
    if result['ipv6']['global_unicast_present'] is True:
        finding('ipv6_available', '本机存在全局 IPv6 地址',
                '仅确认本地配置中存在此类地址；未测试外网连通，也未验证 IPv6 出站阻断。', 'critical')
    elif result['ipv6']['global_unicast_present'] is False:
        finding('ipv6_not_observed', '当前未发现全局 IPv6 地址',
                '只反映本次本地配置快照，不证明后续不会获得 IPv6 地址或已实施阻断。', 'info')
    finding('webrtc_unverified', 'WebRTC / UDP 未验证',
            '没有启动浏览器、STUN 或其他联网探测；旧守卫不能保证覆盖这些出站路径。')
    finding('polling_gap', '进程轮询存在空窗',
            '周期性暂停进程不是内核防火墙；新进程、既有连接及轮询间隔不能由加载状态证明安全。')
    # Deduplicate diagnostic messages and never include raw command output.
    result['errors'] = list(dict.fromkeys(errors))
    return result
