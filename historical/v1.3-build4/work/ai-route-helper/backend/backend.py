#!/usr/bin/env python3
"""Local-only Surge helper. Network probes exist solely in the installed scanner.

Only `select`, invoked by a visible user action, may write policy selections.
The transport is Surge's bundled CLI; no HTTP listener, shell, or subscriptions.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

CLI = Path('/Applications/Surge.app/Contents/Applications/surge-cli')
TOOLS = Path.home() / 'Library/Application Support/Surge/LocalTools/AI-Node-Tools'
HOME = TOOLS / 'helper'
SCANNER = TOOLS / 'ai-node-panel.js'
TOP = '总节点选择'
CACHE_KEY = 'local-ai-node-ranking-v1'
LOCK_KEY = 'local-ai-node-ranking-lock-v1'
PROGRESS_KEY = 'local-ai-node-ranking-progress-v1'
CANCEL_KEY = 'local-ai-node-ranking-cancel-v1'
LOCK_TTL = 1800000
START_WINDOW = 20000
MARKER = 'AI_HELPER_JSON '

READ_SCRIPT = r'''
function read(key) { try { return JSON.parse($persistentStore.read(key) || 'null'); } catch (_) { return null; } }
function api(path) { return new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Surge 状态读取超时')),7000);$httpAPI('GET',path,{},data=>{clearTimeout(timer);resolve(data || {});});}); }
Promise.all([api('/v1/policy_groups'),api('/v1/outbound')]).then(([groups,outbound])=>{
 const details=$surge.selectGroupDetails();
 console.log('AI_HELPER_JSON '+JSON.stringify({groups,decisions:details.decisions||{},outbound,cache:read('local-ai-node-ranking-v1'),lock:read('local-ai-node-ranking-lock-v1'),progress:read('local-ai-node-ranking-progress-v1'),cancel:read('local-ai-node-ranking-cancel-v1')}));
 $done({});
}).catch(error=>{console.log('AI_HELPER_JSON '+JSON.stringify({error:String(error)}));$done({});});
'''


class HelperError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def now_ms():
    return int(time.time() * 1000)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def score(value):
    return value if finite(value) and 0 <= value <= 100 else None


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise HelperError('UNSAFE_PATH', '本地助手目录不能是符号链接。')
    path.chmod(0o700)


def private_write(path, text):
    private_dir(path.parent)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_json(path):
    try:
        result = json.loads(path.read_text(encoding='utf-8'))
        return result if isinstance(result, dict) else {}
    except (ValueError, OSError):
        return {}


@contextlib.contextmanager
def operation_lock(home=HOME):
    private_dir(home)
    path = home / 'operation.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    os.fchmod(fd, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HelperError('BUSY', '另一项操作正在进行，请稍后重试。')
        yield
    finally:
        os.close(fd)


class Surge:
    def __init__(self, home=HOME, cli=CLI):
        self.home = Path(home)
        self.cli = Path(cli)

    def command(self, *args, timeout=20):
        try:
            completed = subprocess.run([str(self.cli), '--raw', *args], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, encoding='utf-8', timeout=timeout, check=False)
        except FileNotFoundError:
            raise HelperError('SURGE_MISSING', '未找到 Surge，请先安装并打开 Surge。')
        except subprocess.TimeoutExpired:
            raise HelperError('SURGE_TIMEOUT', 'Surge 响应超时，请稍后重试。')
        if completed.returncode != 0:
            # Avoid exposing arbitrary CLI output, which might contain profile data.
            raise HelperError('SURGE_UNAVAILABLE', 'Surge 未响应此操作，请确认 Surge 正在运行。')
        try:
            return json.loads(completed.stdout)
        except ValueError:
            raise HelperError('BAD_RESPONSE', '无法识别 Surge 返回的状态。')

    def evaluate(self, source):
        private_dir(self.home)
        fd, name = tempfile.mkstemp(prefix='read-state-', suffix='.js', dir=self.home)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(source)
            os.chmod(name, 0o600)
            result = self.command('script', 'evaluate', name, 'generic', '15')
            lines = str(result.get('output', '')).splitlines()
            for line in reversed(lines):
                if MARKER in line:
                    try:
                        data = json.loads(line.split(MARKER, 1)[1])
                    except ValueError:
                        break
                    if not isinstance(data, dict) or data.get('error'):
                        raise HelperError('STATE_UNAVAILABLE', '无法读取 Surge 的实时状态。')
                    return data
            raise HelperError('BAD_RESPONSE', 'Surge 未返回有效的助手状态。')
        finally:
            os.unlink(name)

    def read_state(self):
        # Bracket the JS read to avoid mixing two different active profiles.
        before = self.command('profile', 'current').get('profile')
        data = self.evaluate(READ_SCRIPT)
        after = self.command('profile', 'current').get('profile')
        if not before or before != after:
            raise HelperError('PROFILE_CHANGED', 'Surge 配置刚刚变化，请刷新后重试。')
        data['profile'] = before
        data['mode'] = data.get('outbound', {}).get('mode', 'unknown')
        return data

    def group(self, name):
        data = self.command('policy-group', 'get', name).get('group')
        if not isinstance(data, dict):
            raise HelperError('GROUP_MISSING', '所需节点分组已不存在，请刷新。')
        return data

    def set_group(self, group, name):
        return self.command('policy-group', 'set', group, name)

    def cancel(self, timestamp):
        source = "const ok=$persistentStore.write(String(%d),%s); console.log(%s+JSON.stringify({written:ok!==false}));$done({});" % (timestamp, json.dumps(CANCEL_KEY), json.dumps(MARKER))
        result = self.evaluate(source)
        if not result.get('written'):
            raise HelperError('CANCEL_FAILED', '无法提交停止请求，请稍后重试。')


def provider_names(state):
    return [o['name'] for o in state.get('groups', {}).get(TOP, [])
            if isinstance(o, dict) and o.get('isGroup') and o.get('enabled') is not False and isinstance(o.get('name'), str)]


def inventory(state):
    result, seen = [], set()
    for provider in provider_names(state):
        options = state.get('groups', {}).get(provider, [])
        if not isinstance(options, list):
            continue
        for option in options:
            if not isinstance(option, dict) or option.get('isGroup') or option.get('enabled') is False:
                continue
            identifier, name = option.get('lineHash'), option.get('name')
            if not isinstance(identifier, str) or not identifier.startswith('POLICY::') or not isinstance(name, str):
                continue
            if name.upper() in ('DIRECT', 'REJECT', 'REJECT-DROP'):
                continue
            if identifier in seen:
                continue
            seen.add(identifier)
            result.append({'provider': provider, 'name': name, 'id': identifier})
    return result


def controls(state):
    groups = state.get('groups', {})
    # selectGroupDetails contains inactive-profile remnants: ignore missing groups.
    decisions = {k: v for k, v in state.get('decisions', {}).items() if k in groups}
    definitions = {}
    for name in decisions:
        values = groups.get(name, [])
        definitions[name] = sorted([[v.get('name'), v.get('lineHash'), v.get('enabled') is not False,
                                     bool(v.get('isGroup')), v.get('typeDescription', '')]
                                    for v in values if isinstance(v, dict)], key=lambda x: str(x))
    return {'profile': state.get('profile'), 'mode': state.get('mode'),
            'decisions': decisions, 'definitions': definitions}


def control_token(control):
    encoded = json.dumps(control, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def route_token(state):
    return control_token(controls(state))


def compact(name):
    name = name.split('::', 1)[-1]
    name = re.sub('[\U0001f1e6-\U0001f1ff]', '', name).lstrip('| ')
    return name.replace('专线2.5x-', '专线 ').replace('高速隧道1x-', '隧道 ').replace('新加坡', 'SG').replace('[实验性] ', '')


def scan_status(state, job=None, now=None):
    now = now if now is not None else now_ms()
    job = job or {}
    lock = state.get('lock') or {}
    progress = state.get('progress') or {}
    cache = state.get('cache') or {}
    started = progress.get('startedAt')
    lock_time = lock.get('time')
    running = finite(lock_time) and 0 <= now - lock_time < LOCK_TTL
    request_time = job.get('requested_at')
    startup = finite(request_time) and 0 <= now - request_time < START_WINDOW and (not finite(started) or started < request_time - 2000)
    if startup and not running:
        return {'running': True, 'stage': 'starting', 'completed': 0, 'total': 0,
                'started_at': request_time, 'finished_at': None, 'message': '正在开始检测；当前线路保持不变。'}
    if running:
        matches = finite(started) and abs(started - lock_time) < 5000
        stage = progress.get('stage', 'endpoints') if matches else 'starting'
        cancel_time = state.get('cancel')
        cancelled = finite(cancel_time) and cancel_time >= (request_time if finite(request_time) and request_time <= lock_time and lock_time-request_time < START_WINDOW else lock_time)
        return {'running': True, 'stage': 'cancelling' if cancelled else stage,
                'completed': progress.get('completedJobs', 0) if matches else 0,
                'total': progress.get('totalJobs', 0) if matches else 0,
                'started_at': started if matches else lock_time, 'finished_at': None,
                'message': '正在停止，保留上次结果。' if cancelled else ('正在查询 IP 风险…' if stage == 'risk' else '正在检测 GPT 连通…')}
    stage = progress.get('stage', 'idle')
    if stage not in ('complete', 'cancelled', 'error', 'idle', 'timeout', 'partial'):
        stage = 'interrupted'
    if finite(request_time) and (not finite(started) or started < request_time - 2000):
        stage = 'launch_failed'
        started = request_time
    message = {'complete': '检测完成。', 'cancelled': '已停止；保留上次结果。',
               'error': '检测未完成；保留上次结果。', 'timeout': '检测达到时间上限。',
               'partial': '检测达到时间上限；未完成项显示未知。',
               'interrupted': '检测已中断，保留现有结果；可以重新检测。',
               'launch_failed': '检测未能启动，请确认 Surge 正常运行后重试。'}.get(stage, '点击一键检测；不会自动切换线路。')
    return {'running': False, 'stage': stage, 'completed': progress.get('completedJobs', 0),
            'total': progress.get('totalJobs', 0), 'started_at': started if finite(started) else None,
            'finished_at': progress.get('finishedAt') or cache.get('finishedAt'), 'message': message}


def gpt_score(row, schema):
    if schema == 2:
        return score(row.get('aiScore'))
    counts = row.get('counts', {})
    keys = ('chatgpt', 'codex', 'openai_api')
    if row.get('coreRequests') == 8 and all(finite(counts.get(k)) and 0 <= counts[k] <= 2 for k in keys):
        return sum(counts[k] for k in keys) / 6 * 100
    return None


def speed_fields(entry, item):
    # Same hash plus provider/name, as with scores; stale entries are not reattached.
    if not isinstance(entry, dict) or entry.get('provider') != item['provider'] or entry.get('name') != item['name']:
        entry = {}
    latency = entry.get('latency_ms')
    mbps = entry.get('mbps')
    return {'latency_ms': latency if finite(latency) and latency > 0 else None,
            'mbps': mbps if finite(mbps) and mbps >= 0 else None,
            'latency_at': entry.get('latency_at'), 'speed_at': entry.get('speed_at')}


def risk_tier(risk):
    """低 <20、中 <60、未知、高；按档比较，避免 0 与 3 这种差值压过巨大的速度差。"""
    if risk is None:
        return 2
    return 0 if risk < 20 else 1 if risk < 60 else 3


def best_key(r):
    """最优路线：GPT 可用 → 风险档低 → 速度快 → 延迟低 → 风险值低（与 App 的 RouteNode.best 一致）。"""
    return (-(r['ai'] if r['ai'] is not None else -1), risk_tier(r['risk']),
            -(r['mbps'] if r['mbps'] is not None else -1), r['latency_ms'] if r['latency_ms'] is not None else math.inf,
            r['risk'] if r['risk'] is not None else math.inf, r['provider'], r['name'])


def make_snapshot(state, job=None, now=None, speed=None):
    cache = state.get('cache') or {}
    speed = speed if isinstance(speed, dict) else {}
    if cache.get('schema') not in (1, 2):
        cache = {}
    cached = {r.get('policy'): r for r in cache.get('rows', []) if isinstance(r, dict)}
    rows = []
    for item in inventory(state):
        row = cached.get(item['id'], {})
        # Same hash plus provider/name; never attach old scores to a different entry.
        if row.get('provider') != item['provider'] or row.get('name') != item['name']:
            row = {}
        risk_times = [r.get('queriedAt') for r in row.get('riskData', []) if isinstance(r, dict) and finite(r.get('queriedAt'))]
        rows.append({**item, 'short_name': compact(item['name']), 'ai': gpt_score(row, cache.get('schema')),
                     'risk': score(row.get('risk')), 'ip': ' / '.join(str(ip) for ip in row.get('ips', [])),
                     'gpt': row.get('gpt', '未检测'), 'claude_api': '联网已锁定',
                     'claude_web': '联网已锁定', 'failures': row.get('failures', []) if cache.get('schema') == 2 else [],
                     'measured_at': cache.get('finishedAt') if row else None,
                     'risk_queried_at': min(risk_times) if risk_times else None, **speed_fields(speed.get(item['id']), item)})
    rows.sort(key=best_key)
    decisions = state.get('decisions', {})
    provider = decisions.get(TOP, '')
    path, cursor, seen = [TOP], TOP, set()
    while cursor in decisions and cursor not in seen:
        seen.add(cursor)
        cursor = decisions[cursor]
        path.append(cursor)
    selected = next((r for r in rows if r['provider'] == provider and r['name'] == cursor), None)
    return {'ok': True, 'nodes': rows,
            'current': {'group': provider, 'node': cursor, 'policy_id': selected['id'] if selected else None,
                        'label': ' → '.join(path), 'mode': state.get('mode', 'unknown')},
            'route_token': route_token(state), 'scan': scan_status(state, job, now),
            'updated_at': cache.get('finishedAt'), 'partial': bool(cache.get('partial', False)),
            'speed': {'running': False, 'stage': 'idle', 'completed': 0, 'total': 0, 'current': None, 'finished_at': None, 'message': ''},
            'protocol_version': 2, 'claude_locked': True, 'score_kind': 'gpt', 'inventory_synced_at': now if now is not None else now_ms(),
            'providers': [{'name': name, 'count': sum(r['provider'] == name for r in rows)} for name in provider_names(state)]}


class Backend:
    def __init__(self, surge=None, home=HOME, scanner=SCANNER, clock=now_ms, spawn=subprocess.Popen):
        self.home, self.scanner = Path(home), Path(scanner)
        self.surge = surge or Surge(self.home)
        self.clock, self.spawn = clock, spawn

    def job(self):
        return load_json(self.home / 'scan-job.json')

    def speed(self):
        from speed import SpeedWorker
        return SpeedWorker(sys.modules[__name__], self.home)

    def snapshot(self):
        worker = self.speed()
        snap = make_snapshot(self.surge.read_state(), self.job(), self.clock(), worker.data())
        snap['speed'] = worker.status()
        return snap

    def start_speed(self, ids):
        state = self.surge.read_state()
        if scan_status(state, self.job(), self.clock())['running']:
            raise HelperError('SCAN_RUNNING', '检测进行中，完成后会自动测速。')
        known = {n['id'] for n in inventory(state)}
        ids = [i for i in ids if i in known]
        if not ids:
            raise HelperError('NODE_MISSING', '节点已失效，请刷新。')
        self.speed().start(ids)
        return {'ok': True, 'message': '正在测速（约 10 秒/节点）；不会切换线路。'}

    def start_scan(self):
        state, timestamp = self.surge.read_state(), self.clock()
        snap = make_snapshot(state, self.job(), timestamp)
        if snap['scan']['running']:
            raise HelperError('SCAN_RUNNING', '已有检测正在进行，请稍后查看结果。')
        finished = snap.get('updated_at')
        if finite(finished) and 0 <= timestamp - finished < 60000:
            remain = math.ceil((60000 - timestamp + finished) / 1000)
            raise HelperError('COOLDOWN', '刚完成检测，请在 %d 秒后重测。' % remain)
        if not snap['nodes']:
            raise HelperError('NO_NODES', '当前配置没有本次范围内的节点。')
        try:
            source = self.scanner.read_text(encoding='utf-8')
        except OSError:
            raise HelperError('SCANNER_MISSING', '检测组件不存在，请重新安装助手。')
        if 'const CLAUDE_NETWORK_LOCK = true;' not in source or re.search(r'https?://[^\s\"\']*(?:claude|anthropic)', source, re.I):
            raise HelperError('PRIVACY_LOCK', '检测组件未满足 Claude 联网禁用要求，已拒绝执行。')
        script_path = self.home / 'scan-request.js'
        private_write(script_path, "globalThis.$argument='refresh'; globalThis.__aiHelperRequestedAt=%d;\n" % timestamp + source)
        job = {'id': str(uuid.uuid4()), 'requested_at': timestamp}
        private_write(self.home / 'scan-job.json', json.dumps(job))
        log_path = self.home / 'scan-cli.log'
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.fchmod(fd, 0o600)
        try:
            with os.fdopen(fd, 'wb') as stream:
                process = self.spawn([str(self.surge.cli), '--raw', 'script', 'evaluate', str(script_path), 'generic', '1800'],
                                     stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                     close_fds=True, start_new_session=True)
            job['pid'] = process.pid
            private_write(self.home / 'scan-job.json', json.dumps(job))
        except OSError:
            job['requested_at'] = 0
            private_write(self.home / 'scan-job.json', json.dumps(job))
            raise HelperError('LAUNCH_FAILED', '未能启动检测，请确认 Surge 正在运行。')
        try:
            self.speed().start(wait_scan=True, spawn=self.spawn)
        except HelperError:
            pass  # 已有测速在跑：保留它，不影响检测
        return {'ok': True, 'message': '检测已开始；完成后自动测速，当前线路保持不变。', 'scan': scan_status(state, job, timestamp)}

    def cancel_scan(self):
        state = self.surge.read_state()
        current = scan_status(state, self.job(), self.clock())
        worker = self.speed()
        speed_running = worker.status()['running']
        if speed_running:
            private_write(worker.cancel_path, str(self.clock()))
        if not current['running']:
            if speed_running:
                return {'ok': True, 'message': '已请求停止测速；保留已完成结果。', 'scan': current}
            return {'ok': True, 'message': '当前没有正在运行的检测。', 'scan': current}
        self.surge.cancel(self.clock())
        return {'ok': True, 'message': '已请求停止；保留上次结果，当前线路不变。'}

    def select(self, identifier, expected_token):
        baseline = self.surge.read_state()
        if route_token(baseline) != expected_token:
            raise HelperError('ROUTE_CHANGED', '线路或配置已在其他地方改变，请刷新后再选择。')
        if baseline.get('mode') != 'rule':
            raise HelperError('NOT_RULE_MODE', '当前不是规则模式；请先在 Surge 中手动切回规则模式。')
        if scan_status(baseline, self.job(), self.clock())['running']:
            raise HelperError('SCAN_RUNNING', '请等待检测完成或先停止检测，再切换线路。')
        candidates = [n for n in inventory(baseline) if n['id'] == identifier]
        if len(candidates) != 1:
            raise HelperError('NODE_MISSING', '该节点已失效或不在检测范围，请刷新。')
        node = candidates[0]
        provider, name = node['provider'], node['name']
        options = baseline.get('groups', {}).get(provider, [])
        if len([o for o in options if o.get('name') == name]) != 1:
            raise HelperError('AMBIGUOUS_NODE', '节点名称重复，无法安全选择。')
        parent_options = [o for o in baseline.get('groups', {}).get(TOP, []) if o.get('name') == provider and o.get('isGroup') and o.get('enabled') is not False]
        if len(parent_options) != 1:
            raise HelperError('PROVIDER_MISSING', '总节点选择中没有此机场分组，请刷新配置。')
        # Type confirmation uses the documented CLI, without changing any selection.
        for group_name in (TOP, provider):
            group = self.surge.group(group_name)
            if group.get('type') != 'Manual Selection Group':
                raise HelperError('NOT_MANUAL_GROUP', '此分组不是手动选择组，助手不会修改自动策略。')
            if group.get('selected') != baseline.get('decisions', {}).get(group_name):
                raise HelperError('ROUTE_CHANGED', '线路刚刚变化，请刷新后重试。')
        if baseline['decisions'].get(TOP) == provider and baseline['decisions'].get(provider) == name:
            return {'ok': True, 'message': '已在使用此线路，无需切换。', 'unchanged': True,
                    'current': make_snapshot(baseline)['current'], 'route_token': route_token(baseline)}
        original = controls(baseline)
        wanted = json.loads(json.dumps(original))
        changes = []
        pending = None
        state = baseline
        try:
            for group_name, selection in ((provider, name), (TOP, provider)):
                if wanted['decisions'].get(group_name) == selection:
                    continue
                fresh = self.surge.read_state()
                if controls(fresh) != wanted:
                    raise HelperError('CONCURRENT_CHANGE', '检测到手动改选或配置变化，已停止操作，未覆盖您的新选择。')
                if scan_status(fresh, self.job(), self.clock())['running']:
                    raise HelperError('SCAN_RUNNING', '检测已开始，已停止线路切换。')
                previous = wanted['decisions'].get(group_name)
                changed = json.loads(json.dumps(wanted))
                changed['decisions'][group_name] = selection
                write_error = None
                pending = (group_name, previous, selection, changed)
                try:
                    self.surge.set_group(group_name, selection)
                except HelperError as error:
                    write_error = error
                # A timed-out acknowledgement can still mean the write succeeded.
                state = self.surge.read_state()
                if controls(state) == changed:
                    changes.append((group_name, previous, selection))
                    wanted = changed
                    pending = None
                    continue
                pending = None
                if controls(state) != wanted:
                    raise HelperError('CONCURRENT_CHANGE', '检测到手动改选或配置变化，已停止操作；请核对当前线路。')
                raise write_error or HelperError('SELECT_FAILED', 'Surge 未确认线路切换，未继续修改总节点选择。')
            final = self.surge.read_state()
            if controls(final) != wanted:
                raise HelperError('CONCURRENT_CHANGE', '线路在验证时又发生变化，请核对当前选择。')
            return {'ok': True, 'message': '已使用所选线路。', 'unchanged': False,
                    'current': make_snapshot(final)['current'], 'route_token': route_token(final)}
        except HelperError as error:
            # Conservative compare-before-restore. Any observed manual edit prevents
            # rollback; do not overwrite the user's newer choice, even an unrelated one.
            restored = False
            if pending and error.code != 'CONCURRENT_CHANGE':
                try:
                    current = self.surge.read_state()
                    if controls(current) == pending[3]:
                        changes.append(pending[:3])
                        wanted = pending[3]
                except HelperError:
                    pass
            if changes and error.code != 'CONCURRENT_CHANGE':
                try:
                    current = self.surge.read_state()
                    if controls(current) == wanted:
                        for group_name, previous, selection in reversed(changes):
                            if not previous:
                                break
                            fresh = self.surge.read_state()
                            if controls(fresh) != wanted:
                                break
                            if not any(o.get('name') == previous and o.get('enabled') is not False for o in fresh.get('groups', {}).get(group_name, [])):
                                break
                            self.surge.set_group(group_name, previous)
                            wanted['decisions'][group_name] = previous
                            after = self.surge.read_state()
                            if controls(after) != wanted:
                                break
                        restored = wanted == original and controls(self.surge.read_state()) == original
                except HelperError:
                    pass
            suffix = ' 已恢复本次操作修改的选择。' if restored else (' 请核对当前线路；未强制覆盖任何后续选择。' if changes else '')
            raise HelperError(error.code, str(error) + suffix)


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('command', choices=['snapshot', 'guard-status', 'guard-fix', 'guard-undo', 'start-scan',
                                            'cancel-scan', 'select', 'start-speed', 'speed-worker'])
    parser.add_argument('--id')
    parser.add_argument('--ids', default='')
    parser.add_argument('--items', default='')
    parser.add_argument('--expected')
    try:
        args = parser.parse_args(argv)
        backend = Backend()
        if args.command == 'snapshot':
            result = backend.snapshot()
        elif args.command == 'speed-worker':
            return backend.speed().run()
        elif args.command == 'guard-status':
            from guard_plus import full_audit
            result = {'ok': True, 'guard': full_audit()}
        elif args.command in ('guard-fix', 'guard-undo'):
            import guard_plus
            with operation_lock(backend.home):
                try:
                    if args.command == 'guard-fix':
                        outcome = guard_plus.apply_fixes([i for i in args.items.split(',') if i])
                    else:
                        outcome = guard_plus.undo_last()
                except guard_plus.FixError as error:
                    raise HelperError('FIX_FAILED', str(error))
            result = {'ok': True, **outcome, 'guard': guard_plus.full_audit()}
        else:
            with operation_lock(backend.home):
                if args.command == 'select':
                    if not args.id or not args.expected:
                        raise HelperError('INVALID_ARGUMENT', '请选择节点并刷新当前线路状态。')
                    result = backend.select(args.id, args.expected)
                elif args.command == 'start-scan':
                    result = backend.start_scan()
                elif args.command == 'start-speed':
                    result = backend.start_speed([i for i in args.ids.split(',') if i])
                else:
                    result = backend.cancel_scan()
    except SystemExit:
        result = {'ok': False, 'code': 'INVALID_ARGUMENT', 'error': '无效的助手命令。'}
    except HelperError as error:
        result = {'ok': False, 'code': error.code, 'error': str(error)}
    except Exception:
        result = {'ok': False, 'code': 'INTERNAL_ERROR', 'error': '本地助手发生错误，请刷新后重试。'}
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
