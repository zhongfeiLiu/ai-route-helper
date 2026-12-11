import copy
import json
from pathlib import Path
import tempfile
import unittest

from backend import Backend, HelperError, TOP, make_snapshot, route_token, scan_status, private_write, operation_lock

NOW = 1800000000000


def option(name, identifier, group=False, enabled=True):
    return {'name': name, 'lineHash': 'POLICY::' + identifier, 'isGroup': group, 'enabled': enabled,
            'typeDescription': 'Manual Selection Group' if group else 'EXTERNAL'}


def fixture():
    a = option('悠兔::专线2.5x-新加坡1', 'a')
    b = option('悠兔::专线2.5x-新加坡2', 'b')
    c = option('SakuraCat::🇸🇬|新加坡-IEPL 01', 'c')
    d = option('SakuraCat::🇸🇬|新加坡-IEPL 02', 'd')
    e = option('EEox::[实验性] 台湾 01A7', 'e')
    s = {'profile': '总配置', 'mode': 'rule', 'groups': {
        TOP: [option('悠兔', 'g1', True), option('SakuraCat', 'g2', True), option('EEox', 'g3', True)],
        '悠兔': [a, b], 'SakuraCat': [c, d], 'EEox': [e]},
        'decisions': {TOP: '悠兔', '悠兔': a['name'], 'SakuraCat': c['name'], 'EEox': e['name'], 'old-unused-group': 'old-choice'},
        'cache': {'schema': 2, 'startedAt': NOW - 130000, 'finishedAt': NOW - 90000, 'partial': False, 'rows': []},
        'progress': {'stage': 'complete', 'startedAt': NOW - 130000, 'finishedAt': NOW - 90000,
                     'completedJobs': 55, 'totalJobs': 55}, 'lock': None, 'cancel': None}
    values = [(100, 0), (100, None), (25, 30), (0, None), (None, 0)]
    for n, (ai, risk) in zip([a, b, c, d, e], values):
        provider = n['name'].split('::')[0]
        s['cache']['rows'].append({'provider': provider, 'name': n['name'], 'policy': n['lineHash'],
            'aiScore': ai, 'risk': risk, 'ips': ['1.1.1.1'], 'gpt': '通过', 'claudeApi': '可达',
            'claudeWeb': '需浏览器验证', 'riskData': [{'queriedAt': NOW - 100000}], 'failures': []})
    return s


class FakeSurge:
    cli = Path('/mock/surge-cli')
    def __init__(self):
        self.state = fixture()
        self.writes = []
        self.reads = 0
        self.on_read = None
        self.on_set = None
        self.fail_groups = set()
        self.bad_types = set()
        self.cancelled = []

    def read_state(self):
        self.reads += 1
        if self.on_read:
            self.on_read(self, self.reads)
        return copy.deepcopy(self.state)

    def group(self, name):
        return {'type': 'Smart Group' if name in self.bad_types else 'Manual Selection Group',
                'selected': self.state['decisions'][name]}

    def set_group(self, group, name):
        self.writes.append((group, name))
        if self.on_set:
            self.on_set(self, group, name)
        if group in self.fail_groups:
            raise HelperError('SELECT_FAILED', '模拟失败')
        self.state['decisions'][group] = name
        return {}

    def cancel(self, timestamp):
        self.cancelled.append(timestamp)
        self.state['cancel'] = timestamp


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.surge = FakeSurge()
        self.backend = Backend(self.surge, self.home, self.home / 'scanner.js', lambda: NOW)

    def tearDown(self):
        self.temp.cleanup()

    def choose(self, identifier='POLICY::d'):
        return self.backend.select(identifier, route_token(self.surge.state))

    def fails(self, code, identifier='POLICY::d'):
        with self.assertRaises(HelperError) as caught:
            self.choose(identifier)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def test_snapshot_has_known_zero_unknown_and_stable_order(self):
        snap = self.backend.snapshot()
        self.assertEqual([n['id'] for n in snap['nodes']], ['POLICY::a', 'POLICY::b', 'POLICY::c', 'POLICY::d', 'POLICY::e'])
        self.assertEqual(snap['nodes'][0]['risk'], 0)
        self.assertIsNone(snap['nodes'][1]['risk'])
        self.assertEqual(snap['nodes'][3]['ai'], 0)
        self.assertIsNone(snap['nodes'][4]['ai'])
        self.assertEqual(snap['current']['policy_id'], 'POLICY::a')
        self.assertEqual(self.surge.writes, [])

    def test_cached_hash_with_changed_name_is_not_reused(self):
        self.surge.state['groups']['悠兔'][0]['name'] += '-更新'
        snap = self.backend.snapshot()
        row = next(n for n in snap['nodes'] if n['id'] == 'POLICY::a')
        self.assertIsNone(row['ai'])
        self.assertIsNone(row['measured_at'])

    def test_success_sets_child_then_parent_and_verifies(self):
        result = self.choose()
        self.assertTrue(result['ok'])
        self.assertEqual(self.surge.writes, [('SakuraCat', 'SakuraCat::🇸🇬|新加坡-IEPL 02'), (TOP, 'SakuraCat')])
        self.assertEqual(result['current']['policy_id'], 'POLICY::d')

    def test_same_provider_only_changes_child(self):
        self.choose('POLICY::b')
        self.assertEqual(self.surge.writes, [('悠兔', '悠兔::专线2.5x-新加坡2')])

    def test_target_provider_already_has_child_only_changes_parent(self):
        self.choose('POLICY::c')
        self.assertEqual(self.surge.writes, [(TOP, 'SakuraCat')])

    def test_duplicate_current_choice_is_noop(self):
        result = self.choose('POLICY::a')
        self.assertTrue(result['unchanged'])
        self.assertEqual(self.surge.writes, [])

    def test_child_write_failure_never_writes_parent(self):
        self.surge.fail_groups.add('SakuraCat')
        self.fails('SELECT_FAILED')
        self.assertEqual(len(self.surge.writes), 1)
        self.assertEqual(self.surge.state['decisions'][TOP], '悠兔')

    def test_parent_failure_conditionally_rolls_back_child(self):
        before = copy.deepcopy(self.surge.state['decisions'])
        self.surge.fail_groups.add(TOP)
        message = self.fails('SELECT_FAILED')
        self.assertIn('已恢复', message)
        self.assertEqual(self.surge.state['decisions'], before)
        self.assertEqual(self.surge.writes[-1], ('SakuraCat', 'SakuraCat::🇸🇬|新加坡-IEPL 01'))

    def test_lost_write_ack_uses_readback_not_false_failure(self):
        def lost_ack(fake, group, name):
            fake.state['decisions'][group] = name
            raise HelperError('SURGE_TIMEOUT', 'ack lost')
        self.surge.on_set = lost_ack
        result = self.choose()
        self.assertTrue(result['ok'])
        self.assertEqual(len(self.surge.writes), 2)

    def test_failed_read_after_child_write_can_restore_conditionally(self):
        def read_failure(fake, index):
            if index == 3:
                raise HelperError('SURGE_TIMEOUT', 'read timeout')
        self.surge.on_read = read_failure
        before = copy.deepcopy(self.surge.state['decisions'])
        message = self.fails('SURGE_TIMEOUT')
        self.assertIn('已恢复', message)
        self.assertEqual(self.surge.state['decisions'], before)

    def test_manual_parent_change_after_child_does_not_get_overwritten(self):
        def manual(fake, index):
            if index == 4:
                fake.state['decisions'][TOP] = 'EEox'
        self.surge.on_read = manual
        self.fails('CONCURRENT_CHANGE')
        self.assertEqual(self.surge.state['decisions'][TOP], 'EEox')
        self.assertEqual(len(self.surge.writes), 1)

    def test_manual_child_change_after_write_does_not_get_overwritten(self):
        def manual(fake, index):
            if index == 3:
                fake.state['decisions']['SakuraCat'] = 'manual-new-choice'
        self.surge.on_read = manual
        self.fails('CONCURRENT_CHANGE')
        self.assertEqual(self.surge.state['decisions']['SakuraCat'], 'manual-new-choice')
        self.assertEqual(len(self.surge.writes), 1)

    def test_profile_change_before_write_aborts(self):
        def switched(fake, index):
            if index == 2:
                fake.state['profile'] = 'another profile'
        self.surge.on_read = switched
        self.fails('CONCURRENT_CHANGE')
        self.assertEqual(self.surge.writes, [])

    def test_profile_change_after_child_never_restores_into_new_profile(self):
        def switched(fake, index):
            if index == 4:
                fake.state['profile'] = 'another profile'
        self.surge.on_read = switched
        self.fails('CONCURRENT_CHANGE')
        self.assertEqual(len(self.surge.writes), 1)

    def test_stale_expected_token_rejects(self):
        expected = route_token(self.surge.state)
        self.surge.state['decisions'][TOP] = 'EEox'
        with self.assertRaises(HelperError) as caught:
            self.backend.select('POLICY::d', expected)
        self.assertEqual(caught.exception.code, 'ROUTE_CHANGED')
        self.assertEqual(self.surge.writes, [])

    def test_invalid_disabled_node_or_duplicate_name_rejects(self):
        self.fails('NODE_MISSING', 'POLICY::removed')
        self.surge.state['groups']['SakuraCat'][1]['enabled'] = False
        self.fails('NODE_MISSING')
        self.surge.state['groups']['SakuraCat'][1]['enabled'] = True
        duplicated = copy.deepcopy(self.surge.state['groups']['SakuraCat'][1])
        duplicated['lineHash'] = 'POLICY::other'
        self.surge.state['groups']['SakuraCat'].append(duplicated)
        self.fails('AMBIGUOUS_NODE')
        self.assertEqual(self.surge.writes, [])

    def test_non_rule_mode_rejects_without_changing_mode(self):
        self.surge.state['mode'] = 'direct'
        self.fails('NOT_RULE_MODE')
        self.assertEqual(self.surge.writes, [])
        self.assertEqual(self.surge.state['mode'], 'direct')

    def test_non_manual_groups_reject(self):
        self.surge.bad_types.add(TOP)
        self.fails('NOT_MANUAL_GROUP')
        self.assertEqual(self.surge.writes, [])

    def test_scan_active_rejects_selection(self):
        self.surge.state['lock'] = {'time': NOW - 80000}
        self.fails('SCAN_RUNNING')
        self.assertEqual(self.surge.writes, [])

    def test_scan_started_mid_selection_does_not_switch_parent(self):
        def scan_began(fake, index):
            if index == 4:
                fake.state['lock'] = {'time': NOW}
        self.surge.on_read = scan_began
        self.fails('SCAN_RUNNING')
        self.assertEqual(self.surge.state['decisions'][TOP], '悠兔')
        self.assertEqual(self.surge.state['decisions']['SakuraCat'], 'SakuraCat::🇸🇬|新加坡-IEPL 01')

    def test_cli_60_second_exit_does_not_mark_native_scan_finished(self):
        self.surge.state['lock'] = {'time': NOW - 80000}
        self.surge.state['progress'] = {'startedAt': NOW - 80000, 'stage': 'endpoints', 'completedJobs': 30, 'totalJobs': 198}
        private_write(self.home / 'scan-job.json', json.dumps({'requested_at': NOW - 80000, 'pid': 12345}))
        snap = self.backend.snapshot()
        self.assertTrue(snap['scan']['running'])
        self.assertEqual(snap['scan']['completed'], 30)
        self.assertEqual(snap['updated_at'], NOW - 90000)

    def test_expired_lock_is_interrupted_not_perpetual_running(self):
        self.surge.state['lock'] = {'time': NOW - 1900000}
        self.surge.state['progress']['stage'] = 'endpoints'
        snap = self.backend.snapshot()
        self.assertFalse(snap['scan']['running'])
        self.assertEqual(snap['scan']['stage'], 'interrupted')

    def test_cancel_only_writes_cancellation_key(self):
        self.surge.state['lock'] = {'time': NOW - 500}
        before = copy.deepcopy(self.surge.state['cache'])
        self.backend.cancel_scan()
        self.assertEqual(self.surge.cancelled, [NOW])
        self.assertEqual(self.surge.writes, [])
        self.assertEqual(self.surge.state['cache'], before)

    def test_cancel_idle_is_noop(self):
        result = self.backend.cancel_scan()
        self.assertTrue(result['ok'])
        self.assertEqual(self.surge.cancelled, [])

    def test_start_scan_spawns_argv_once_without_selection(self):
        private_write(self.backend.scanner, 'const CLAUDE_NETWORK_LOCK = true; // mock scanner only\n')
        launches = []
        class Child:
            pid = 12345
        def spawn(argv, **kwargs):
            launches.append((argv, kwargs))
            return Child()
        self.backend.spawn = spawn
        result = self.backend.start_scan()
        self.assertTrue(result['scan']['running'])
        # 检测 + 检测后自动测速（speed-worker 自己等待检测结束）
        self.assertEqual(len(launches), 2)
        self.assertEqual(launches[1][0][-1], 'speed-worker')
        self.assertTrue(json.loads((self.home / 'speed-job.json').read_text())['wait_scan'])
        launches.pop()
        self.assertEqual(launches[0][0][-2:], ['generic', '1800'])
        self.assertTrue(launches[0][1]['start_new_session'])
        self.assertEqual(self.surge.writes, [])
        self.assertIn('globalThis.__aiHelperRequestedAt=', (self.home / 'scan-request.js').read_text())
        with self.assertRaises(HelperError) as caught:
            self.backend.start_scan()
        self.assertEqual(caught.exception.code, 'SCAN_RUNNING')
        self.assertEqual(len(launches), 1)

    def test_start_scan_cooldown_rejects(self):
        self.surge.state['cache']['finishedAt'] = NOW - 10000
        with self.assertRaises(HelperError) as caught:
            self.backend.start_scan()
        self.assertEqual(caught.exception.code, 'COOLDOWN')

    def test_partial_cache_remains_explicit(self):
        self.surge.state['cache']['partial'] = True
        self.assertTrue(self.backend.snapshot()['partial'])

    def test_operation_lock_prevents_double_action(self):
        with operation_lock(self.home):
            with self.assertRaises(HelperError) as caught:
                with operation_lock(self.home):
                    pass
            self.assertEqual(caught.exception.code, 'BUSY')

    def test_private_file_permissions(self):
        path = self.home / 'file.json'
        private_write(path, '{}')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)


if __name__ == '__main__':
    unittest.main()
