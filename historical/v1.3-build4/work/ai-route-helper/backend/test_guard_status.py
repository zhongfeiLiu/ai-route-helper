import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import guard_status as guard


PROXY = '''<dictionary> {
  HTTPEnable : 1
  HTTPProxy : 127.0.0.1
  HTTPPort : 6152
  HTTPSEnable : 1
  HTTPSProxy : 127.0.0.1
  HTTPSPort : 6152
}'''
INTERFACES = '''lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
    inet6 ::1 prefixlen 128
    inet6 fe80::1%lo0 prefixlen 64
 en0: flags=1
    inet6 2606:4700:4700::1111 prefixlen 64
    inet6 2606:4700:4700::1111 prefixlen 64
    inet6 fd00::123 prefixlen 64
    inet6 2001:db8::123 prefixlen 64
    inet6 ff02::1 prefixlen 16
    inet6 invalid-value prefixlen 64
'''
STATUS = json.dumps({'mode': 'rule', 'features': {'system-proxy': True, 'enhanced-mode': True},
                     'device-identifier': 'must-never-return', 'profile': 'not-for-export'})
LAUNCHD = '''gui/501/com.dsh.egress-sentinel = {
\tstate = not running
\tlast exit code = 0
\tresource coalition = {\n\t\tstate = active\n\t}
\trun interval = 30 seconds
}'''


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.overrides = {}

    def __call__(self, argv, *, timeout):
        self.calls.append((argv, timeout))
        key = argv[0]
        if key in self.overrides:
            value = self.overrides[key]
            if isinstance(value, Exception):
                raise value
            return value
        outputs = {'/bin/launchctl': LAUNCHD, '/usr/sbin/scutil': PROXY,
                   '/usr/bin/pgrep': '1234\n', guard.CLI: STATUS, '/sbin/ifconfig': INTERFACES}
        return subprocess.CompletedProcess(argv, 0, outputs[key], '')


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.base = self.home / 'Library/Application Support/egress-sentinel'
        self.base.mkdir(parents=True)
        self.plist = self.home / 'Library/LaunchAgents/com.dsh.egress-sentinel.plist'
        self.plist.parent.mkdir(parents=True)
        self.plist.write_text('fixture')
        (self.base / 'sentinel.sh').write_text('fixture script, never execute')
        (self.base / '.tick').write_text('123')
        self.runner = FakeRunner()

    def tearDown(self):
        self.temp.cleanup()

    def snap(self):
        return guard.snapshot_guard(runner=self.runner, home=self.home, uid=501, now_ms=123456)

    def test_success_is_always_unverified(self):
        x = self.snap()
        self.assertEqual(x['status'], 'incomplete')
        self.assertFalse(x['strict_verified'])
        self.assertFalse(x['enforcement']['fail_closed_verified'])
        self.assertFalse(x['enforcement']['kernel_block_verified'])
        self.assertTrue(x['legacy']['launchd_loaded'])
        self.assertEqual(x['legacy']['launchd_state'], 'not running')
        self.assertEqual(x['legacy']['interval_seconds'], 30)
        self.assertTrue(x['proxy']['matches_expected'])
        self.assertTrue(x['surge']['enhanced_mode_enabled'])
        self.assertEqual(x['errors'], [])

    def test_commands_are_fixed_read_only_and_bounded(self):
        self.snap()
        self.assertEqual([x[0] for x in self.runner.calls], [
            ['/bin/launchctl', 'print', 'gui/501/com.dsh.egress-sentinel'],
            ['/usr/sbin/scutil', '--proxy'], ['/usr/bin/pgrep', '-x', 'Surge'],
            [guard.CLI, '--raw', 'status'], ['/sbin/ifconfig']])
        self.assertTrue(all(timeout == 5 for _, timeout in self.runner.calls))
        combined = json.dumps(self.runner.calls)
        for forbidden in ('http:', 'https:', '/usr/bin/curl', '/usr/bin/nc', '/bin/kill', '--run', 'sentinel.sh', 'bootout', 'bootstrap'):
            self.assertNotIn(forbidden, combined)

    def test_ip_addresses_and_private_status_fields_are_not_returned(self):
        x = self.snap()
        self.assertEqual(x['ipv6']['global_unicast_count'], 1)
        self.assertTrue(x['ipv6']['global_unicast_present'])
        encoded = json.dumps(x)
        for value in ('2606:4700:4700::1111', 'fd00::123', 'must-never-return', 'not-for-export'):
            self.assertNotIn(value, encoded)

    def test_proxy_nonloopback_with_same_port_is_rejected(self):
        self.runner.overrides['/usr/sbin/scutil'] = subprocess.CompletedProcess([], 0, PROXY.replace('127.0.0.1', '198.51.100.8'), '')
        x = self.snap()
        self.assertFalse(x['proxy']['matches_expected'])
        self.assertFalse(x['proxy']['http_host_loopback'])
        self.assertIn('proxy_mismatch', [f['id'] for f in x['findings']])

    def test_localhost_is_not_resolved_or_accepted(self):
        self.runner.overrides['/usr/sbin/scutil'] = subprocess.CompletedProcess([], 0, PROXY.replace('127.0.0.1', 'localhost'), '')
        self.assertFalse(self.snap()['proxy']['matches_expected'])

    def test_different_loopback_and_wrong_port_not_expected(self):
        self.runner.overrides['/usr/sbin/scutil'] = subprocess.CompletedProcess([], 0, PROXY.replace('127.0.0.1', '127.0.0.2').replace('6152', '6153'), '')
        x = self.snap()
        self.assertTrue(x['proxy']['http_host_loopback'])
        self.assertFalse(x['proxy']['matches_expected'])

    def test_missing_proxy_keys_do_not_pass(self):
        self.runner.overrides['/usr/sbin/scutil'] = subprocess.CompletedProcess([], 0, '<dictionary> {\n}', '')
        x = self.snap()
        self.assertFalse(x['proxy']['http_enabled'])
        self.assertFalse(x['proxy']['matches_expected'])

    def test_launchd_missing_is_false(self):
        self.runner.overrides['/bin/launchctl'] = subprocess.CompletedProcess([], 113, '', 'Could not find service "com.dsh.egress-sentinel" in domain')
        x = self.snap()
        self.assertFalse(x['legacy']['launchd_loaded'])
        self.assertEqual(x['legacy']['launchd_state'], 'unloaded')

    def test_launchd_permission_error_is_unknown_not_unloaded(self):
        self.runner.overrides['/bin/launchctl'] = subprocess.CompletedProcess([], 1, '', 'Operation not permitted')
        x = self.snap()
        self.assertIsNone(x['legacy']['launchd_loaded'])
        self.assertTrue(x['errors'])

    def test_launchd_bad_success_response_is_unknown(self):
        self.runner.overrides['/bin/launchctl'] = subprocess.CompletedProcess([], 0, 'other-service = {}', '')
        self.assertIsNone(self.snap()['legacy']['launchd_loaded'])

    def test_all_timeouts_keep_unknowns_and_strict_false(self):
        for name in ['/bin/launchctl', '/usr/sbin/scutil', '/usr/bin/pgrep', guard.CLI, '/sbin/ifconfig']:
            self.runner.overrides[name] = subprocess.TimeoutExpired('fixture', 5)
        x = self.snap()
        self.assertEqual(len(x['errors']), 5)
        self.assertIsNone(x['ipv6']['global_unicast_present'])
        self.assertIsNone(x['proxy']['matches_expected'])
        self.assertFalse(x['strict_verified'])

    def test_no_global_ipv6_is_not_blocking_proof(self):
        self.runner.overrides['/sbin/ifconfig'] = subprocess.CompletedProcess([], 0, 'lo0: flags=1\n    inet6 ::1 prefixlen 128\n    inet6 fe80::1%lo0 prefixlen 64\n', '')
        x = self.snap()
        self.assertEqual(x['ipv6']['global_unicast_count'], 0)
        self.assertFalse(x['ipv6']['global_unicast_present'])
        self.assertFalse(x['ipv6']['blocked_verified'])
        self.assertFalse(x['strict_verified'])

    def test_empty_ifconfig_is_unknown_not_no_ipv6(self):
        self.runner.overrides['/sbin/ifconfig'] = subprocess.CompletedProcess([], 0, '', '')
        self.assertIsNone(self.snap()['ipv6']['global_unicast_count'])

    def test_frozen_marker_does_not_verify_pid_or_execute_signals(self):
        (self.base / '.frozen').write_text('fixture\n1 2 3; malicious\n0\n')
        x = self.snap()
        self.assertTrue(x['legacy']['frozen_marker_exists'])
        self.assertFalse(x['legacy']['frozen_processes_verified'])
        self.assertEqual(len(self.runner.calls), 5)
        self.assertNotIn('malicious', json.dumps(x))

    def test_tick_is_labeled_as_local_pass_trace_not_heartbeat(self):
        x = self.snap()
        self.assertIsInstance(x['legacy']['local_pass_trace_at'], int)
        self.assertNotIn('heartbeat', json.dumps(x))

    def test_symlink_metadata_and_script_are_not_followed(self):
        (self.base / 'sentinel.sh').unlink()
        (self.base / 'sentinel.sh').symlink_to(self.plist)
        (self.base / '.tick').unlink()
        (self.base / '.tick').symlink_to(self.plist)
        x = self.snap()
        self.assertFalse(x['legacy']['installed'])
        self.assertFalse(x['legacy']['known_legacy_version'])
        self.assertIsNone(x['legacy']['local_pass_trace_at'])

    def test_known_legacy_defects_are_only_attached_to_known_hash(self):
        x = self.snap()
        self.assertNotIn('legacy_fail_open', [f['id'] for f in x['findings']])
        with patch.object(guard, '_known_script', return_value=True):
            x = self.snap()
        self.assertIn('legacy_fail_open', [f['id'] for f in x['findings']])

    def test_bad_cli_status_does_not_guess_features(self):
        self.runner.overrides[guard.CLI] = subprocess.CompletedProcess([], 0, '{"features": []}', '')
        x = self.snap()
        self.assertIsNone(x['surge']['enhanced_mode_enabled'])
        self.assertTrue(x['errors'])

    def test_string_feature_flags_are_not_booleans(self):
        self.runner.overrides[guard.CLI] = subprocess.CompletedProcess([], 0, '{"mode":"unexpected","features":{"enhanced-mode":"true"}}', '')
        x = self.snap()
        self.assertIsNone(x['surge']['enhanced_mode_enabled'])
        self.assertEqual(x['surge']['outbound_mode'], 'unknown')

    def test_excessive_output_is_rejected_without_returning_it(self):
        self.runner.overrides['/sbin/ifconfig'] = subprocess.CompletedProcess([], 0, 'SECRET' * guard.MAX_OUTPUT, '')
        x = self.snap()
        self.assertIsNone(x['ipv6']['global_unicast_count'])
        self.assertNotIn('SECRET', json.dumps(x))


if __name__ == '__main__':
    unittest.main()
