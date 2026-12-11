"""节点延迟与下载速度检测（后台 worker）。

使用 Surge 自带的 test-policy / test-policy-bandwidth：对指定策略单独发起测试，
不修改任何分组选择。延迟测全部节点；带宽每个约 10 秒、约 10 MB 流量，
一键检测时只测排名前列的节点，也可以按需测单个节点。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

LATENCY_WORKERS = 6
BANDWIDTH_TOP = 8
WAIT_SCAN_LIMIT = 35 * 60


def alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def parse_latency(stdout):
    data = json.loads(stdout)
    if not isinstance(data, dict) or not data:
        return None
    value = next(iter(data.values()))
    if not isinstance(value, dict):
        return None
    available = value.get('available')
    if isinstance(available, (int, float)) and 0 < available < 60000:
        tcp = value.get('tcp')
        return {'latency_ms': round(available), 'tcp_ms': round(tcp) if isinstance(tcp, (int, float)) else None}
    return None


def parse_bandwidth(stdout):
    for line in stdout.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get('type') == 'result':
            median = item.get('median') or item.get('avg')
            if isinstance(median, (int, float)) and median >= 0:
                return round(median * 8 / 1e6, 1)
    return None


class SpeedWorker:
    def __init__(self, backend_module, home: Path):
        self.b = backend_module
        self.home = Path(home)
        self.job_path = self.home / 'speed-job.json'
        self.data_path = self.home / 'speed.json'
        self.cancel_path = self.home / 'speed-cancel'
        self.cli = str(backend_module.CLI)

    # -- persistence --
    def job(self):
        return self.b.load_json(self.job_path)

    def data(self):
        return self.b.load_json(self.data_path)

    def write_job(self, job):
        self.b.private_write(self.job_path, json.dumps(job, ensure_ascii=False))

    def write_data(self, data):
        self.b.private_write(self.data_path, json.dumps(data, ensure_ascii=False))

    def cancelled(self, job):
        try:
            return self.cancel_path.stat().st_mtime * 1000 >= job.get('requested_at', 0)
        except OSError:
            return False

    def status(self):
        job = self.job()
        running = alive(job.get('pid')) and job.get('stage') not in ('complete', 'cancelled', 'error')
        return {'running': running, 'stage': job.get('stage', 'idle') if job else 'idle',
                'completed': job.get('completed', 0), 'total': job.get('total', 0),
                'current': job.get('current') if running else None,
                'finished_at': job.get('finished_at'), 'message': job.get('message', '')}

    # -- launch --
    def start(self, ids=None, wait_scan=False, spawn=subprocess.Popen):
        if self.status()['running']:
            raise self.b.HelperError('SPEED_RUNNING', '测速正在进行，请稍后。')
        job = {'id': str(uuid.uuid4()), 'requested_at': self.b.now_ms(), 'ids': ids or [],
               'wait_scan': wait_scan, 'stage': 'waiting' if wait_scan else 'starting', 'completed': 0, 'total': 0}
        self.write_job(job)
        process = spawn([sys.executable, str(Path(self.b.__file__).resolve()), 'speed-worker'],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, start_new_session=True, cwd=str(Path(self.b.__file__).resolve().parent))
        job['pid'] = process.pid
        self.write_job(job)
        return job

    # -- tests --
    def latency(self, policy):
        try:
            res = subprocess.run([self.cli, '--raw', 'test-policy', policy], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=20)
            return parse_latency(res.stdout) if res.returncode == 0 else None
        except (subprocess.SubprocessError, ValueError, OSError):
            return None

    def bandwidth(self, policy):
        try:
            res = subprocess.run([self.cli, '--raw', 'test-policy-bandwidth', 'download', policy], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=30)
            return parse_bandwidth(res.stdout) if res.returncode == 0 else None
        except (subprocess.SubprocessError, OSError):
            return None

    def run(self):
        job = self.job()
        job['pid'] = os.getpid()
        surge = self.b.Surge(self.home)
        try:
            if job.get('wait_scan'):
                start = time.time()
                time.sleep(8)
                while time.time() - start < WAIT_SCAN_LIMIT:
                    if self.cancelled(job):
                        return self.finish(job, 'cancelled', '已停止测速。')
                    state = surge.read_state()
                    if not self.b.scan_status(state, self.b.load_json(self.home / 'scan-job.json'), self.b.now_ms())['running']:
                        break
                    time.sleep(5)
            state = surge.read_state()
            nodes = self.b.inventory(state)
            wanted = set(job.get('ids') or [])
            if wanted:
                nodes = [n for n in nodes if n['id'] in wanted]
            data = self.data()
            job.update(stage='latency', completed=0, total=len(nodes))
            self.write_job(job)
            now = self.b.now_ms()
            done = 0
            with ThreadPoolExecutor(LATENCY_WORKERS) as pool:
                for node, result in zip(nodes, pool.map(lambda n: self.latency(n['id']), nodes)):
                    entry = data.get(node['id'], {})
                    entry.update(name=node['name'], provider=node['provider'], latency_at=now,
                                 latency_ms=(result or {}).get('latency_ms'), tcp_ms=(result or {}).get('tcp_ms'))
                    data[node['id']] = entry
                    done += 1
                    if done % 6 == 0 or done == len(nodes):
                        job['completed'] = done
                        self.write_job(job)
                        self.write_data(data)
                    if self.cancelled(job):
                        self.write_data(data)
                        return self.finish(job, 'cancelled', '已停止测速；保留已完成结果。')
            self.write_data(data)
            if wanted:
                targets = [n for n in nodes if data.get(n['id'], {}).get('latency_ms') is not None]
            else:
                snap = self.b.make_snapshot(surge.read_state(), None, self.b.now_ms(), data)
                ranked = [r for r in snap['nodes'] if r['latency_ms'] is not None and (r['ai'] or 0) > 0]
                targets = ranked[:BANDWIDTH_TOP]
            job.update(stage='bandwidth', completed=0, total=len(targets))
            self.write_job(job)
            for index, node in enumerate(targets):
                if self.cancelled(job):
                    return self.finish(job, 'cancelled', '已停止测速；保留已完成结果。')
                job['current'] = node['id']
                self.write_job(job)
                mbps = self.bandwidth(node['id'])
                data = self.data()
                entry = data.get(node['id'], {})
                entry.update(mbps=mbps, speed_at=self.b.now_ms())
                data[node['id']] = entry
                self.write_data(data)
                job['completed'] = index + 1
                self.write_job(job)
            msg = '测速完成。' if targets else '没有可测速的节点（延迟测试均失败）。'
            return self.finish(job, 'complete', msg)
        except Exception:
            return self.finish(job, 'error', '测速未完成，请确认 Surge 正常运行。')

    def finish(self, job, stage, message):
        job.update(stage=stage, message=message, finished_at=self.b.now_ms(), current=None)
        self.write_job(job)
        return 0
