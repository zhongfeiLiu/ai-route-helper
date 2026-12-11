import json
from pathlib import Path
import plistlib
import tempfile
import unittest

import backend
from backend import make_snapshot
from test_backend import fixture
import guard_plus
from speed import parse_bandwidth, parse_latency


def archive(entries):
    """Minimal NSKeyedArchiver dict {key: {'rules': [rule]}} in LuLu's layout."""
    objects = ['$null']
    def add(o):
        objects.append(o); return plistlib.UID(len(objects) - 1)
    dict_cls = add({'$classname': 'NSMutableDictionary', '$classes': ['NSMutableDictionary', 'NSDictionary', 'NSObject']})
    arr_cls = add({'$classname': 'NSMutableArray', '$classes': ['NSMutableArray', 'NSArray', 'NSObject']})
    rule_cls = add({'$classname': 'Rule', '$classes': ['Rule', 'NSObject']})
    root = {'NS.keys': [], 'NS.objects': [], '$class': dict_cls}
    root_uid = add(root)
    for key, rules in entries.items():
        uids = [add({'key': add(key), 'action': add(r.get('action', 0)), 'endpointAddr': add('*'),
                     'endpointPort': add('*'), 'isDisabled': plistlib.UID(0), '$class': rule_cls}) for r in rules]
        value = add({'NS.keys': [add('rules')], 'NS.objects': [add({'NS.objects': uids, '$class': arr_cls})], '$class': dict_cls})
        root['NS.keys'].append(add(key)); root['NS.objects'].append(value)
    return plistlib.dumps({'$version': 100000, '$archiver': 'NSKeyedArchiver', '$top': {'root': root_uid}, '$objects': objects},
                          fmt=plistlib.FMT_BINARY)


class SpeedTests(unittest.TestCase):
    def test_parse_latency(self):
        self.assertEqual(parse_latency('{"n":{"tcp":145,"receive":182,"available":350}}'), {'latency_ms': 350, 'tcp_ms': 145})
        self.assertIsNone(parse_latency('{}'))
        self.assertIsNone(parse_latency('{"n":{"error":"timeout"}}'))

    def test_parse_bandwidth(self):
        out = '{"type":"start"}\n{"type":"line","line":"x"}\n{"avg":1102354.3,"median":1129868.1,"type":"result","total":11025784}\n'
        self.assertEqual(parse_bandwidth(out), 9.0)
        self.assertIsNone(parse_bandwidth('{"type":"complete"}'))

    def test_snapshot_attaches_speed_only_to_same_node(self):
        s = fixture(); snap0 = make_snapshot(s)
        node = snap0['nodes'][0]
        speed = {node['id']: {'provider': node['provider'], 'name': node['name'], 'latency_ms': 300, 'mbps': 42.0},
                 snap0['nodes'][1]['id']: {'provider': 'other', 'name': 'renamed', 'latency_ms': 1, 'mbps': 999}}
        snap = make_snapshot(s, speed=speed)
        by = {n['id']: n for n in snap['nodes']}
        self.assertEqual(by[node['id']]['mbps'], 42.0)
        self.assertIsNone(by[snap0['nodes'][1]['id']]['mbps'])

    def test_speed_breaks_ties_after_gpt_and_risk(self):
        s = fixture(); snap0 = make_snapshot(s)
        for row in s['cache']['rows']:
            row.update(aiScore=100, risk=0)
        nodes = make_snapshot(s)['nodes']
        slow, fast = nodes[0], nodes[1]
        speed = {slow['id']: {'provider': slow['provider'], 'name': slow['name'], 'mbps': 5},
                 fast['id']: {'provider': fast['provider'], 'name': fast['name'], 'mbps': 80}}
        ranked = [n['id'] for n in make_snapshot(s, speed=speed)['nodes']]
        self.assertLess(ranked.index(fast['id']), ranked.index(slow['id']))


class BestOrderTests(unittest.TestCase):
    def row(self, name, ai=100, risk=None, mbps=None, latency=None):
        return {'name': name, 'provider': 'p', 'ai': ai, 'risk': risk, 'mbps': mbps, 'latency_ms': latency}

    def test_tiers_beat_small_risk_differences(self):
        rows = [self.row('risk0-slow', risk=0, mbps=5), self.row('risk3-fast', risk=3, mbps=120),
                self.row('risk40-fastest', risk=40, mbps=300), self.row('gpt-fail', ai=0, risk=0, mbps=500),
                self.row('unknown-risk', risk=None, mbps=400), self.row('high-risk', risk=80, mbps=900)]
        order = [r['name'] for r in sorted(rows, key=backend.best_key)]
        self.assertEqual(order, ['risk3-fast', 'risk0-slow', 'risk40-fastest', 'unknown-risk', 'high-risk', 'gpt-fail'])

    def test_latency_then_risk_break_ties(self):
        rows = [self.row('a', risk=10, latency=800), self.row('b', risk=0, latency=300), self.row('c', risk=5, latency=300)]
        self.assertEqual([r['name'] for r in sorted(rows, key=backend.best_key)], ['b', 'c', 'a'])


class LuLuRuleTests(unittest.TestCase):
    CLAUDE = 'com.anthropic.claude-code:Developer ID Application: Anthropic PBC (Q6L2SF6YDW)'

    def test_effective_block(self):
        self.assertTrue(guard_plus.effective_block([{'action': 0, 'endpointAddr': '*', 'endpointPort': '*'}]))
        self.assertFalse(guard_plus.effective_block([{'action': 0, 'endpointAddr': '*', 'endpointPort': '*'}, {'action': 1}]))
        self.assertFalse(guard_plus.effective_block([{'action': 0, 'endpointAddr': '*', 'endpointPort': '*', 'isDisabled': 1}]))
        self.assertFalse(guard_plus.effective_block([]))

    CS = {'identifier': 'com.anthropic.claude-code', 'team': 'Q6L2SF6YDW',
          'authorities': ['Developer ID Application: Anthropic PBC (Q6L2SF6YDW)', 'Developer ID Certification Authority', 'Apple Root CA']}

    def entry(self):
        return {'key': self.CLAUDE, 'path': '/opt/homebrew/bin/claude.exe', 'name': 'claude.exe', 'cs': self.CS}

    def test_add_restores_missing_and_keeps_others(self):
        current = archive({'com.apple.curl': [{'action': 1}], 'org.other': [{'action': 1}]})
        out = guard_plus.add_block_entries(current, [self.entry(), {'key': '/Applications/Claude.app/*', 'path': '/Applications/Claude.app/*', 'name': '*', 'cs': None}])
        entries = guard_plus.rule_entries(out)
        self.assertTrue(guard_plus.effective_block(entries[self.CLAUDE]))
        self.assertTrue(guard_plus.effective_block(entries['/Applications/Claude.app/*']))
        rule = entries[self.CLAUDE][0]
        self.assertEqual((rule['type'], rule['action'], rule['endpointPort']), (3, 0, '*'))
        self.assertEqual(rule['csInfo']['signatureAuthorities'][0], self.CS['authorities'][0])
        a = plistlib.loads(out); o, root = guard_plus._root(a)
        keys = [guard_plus._decode(o, k) for k in root['NS.keys']]
        self.assertEqual(sorted(keys), sorted(['com.apple.curl', 'org.other', self.CLAUDE, '/Applications/Claude.app/*']))
        self.assertEqual(guard_plus.rule_entries(out).keys(), {self.CLAUDE, '/Applications/Claude.app/*'})

    def test_add_replaces_allow_rule(self):
        current = archive({self.CLAUDE: [{'action': 1}]})
        out = guard_plus.add_block_entries(current, [self.entry()])
        self.assertTrue(guard_plus.effective_block(guard_plus.rule_entries(out)[self.CLAUDE]))

    def test_add_into_empty_archive(self):
        out = guard_plus.add_block_entries(guard_plus.empty_archive(), [self.entry()])
        self.assertTrue(guard_plus.effective_block(guard_plus.rule_entries(out)[self.CLAUDE]))

    def test_discovery_filters_team_and_dedupes(self):
        paths = [Path('/x/a'), Path('/x/b'), Path('/x/c')]
        infos = {'/x/a': self.CS, '/x/b': self.CS, '/x/c': {**self.CS, 'team': 'OTHER', 'identifier': 'evil'}}
        orig = (guard_plus.claude_candidate_paths, guard_plus.IDENTITY_CACHE, guard_plus.CLAUDE_APP)
        with tempfile.TemporaryDirectory() as d:
            for p in paths:
                pass
            guard_plus.claude_candidate_paths = lambda: [Path(d) / p.name for p in paths]
            for p in paths:
                (Path(d) / p.name).write_bytes(b'x')
            guard_plus.IDENTITY_CACHE = Path(d) / 'cache.json'
            guard_plus.CLAUDE_APP = Path(d) / 'missing.app'
            try:
                found = guard_plus.discover_claude(lambda p: infos['/x/' + p.name])
                self.assertEqual([e['key'] for e in found], [self.CLAUDE])
                # cached: identity function must not be called again
                again = guard_plus.discover_claude(lambda p: self.fail('should use cache'))
                self.assertEqual([e['key'] for e in again], [self.CLAUDE])
            finally:
                guard_plus.claude_candidate_paths, guard_plus.IDENTITY_CACHE, guard_plus.CLAUDE_APP = orig


class GuardFindingTests(unittest.TestCase):
    def audit(self, lulu=None, surge=None, base=None, services=None, config=None):
        import guard_status
        b = {'legacy': {'launchd_loaded': True, 'known_legacy_version': True, 'frozen_marker_exists': False},
             'surge': {'running': True, 'outbound_mode': 'rule', 'enhanced_mode_enabled': True},
             'proxy': {'matches_expected': True}, 'ipv6': {'global_unicast_present': False}}
        for k, v in (base or {}).items():
            b[k].update(v)
        l = {'installed': True, 'extension_active': True, 'extension_running': True, 'app_running': True,
             'disabled': False, 'rules_readable': True, 'rules_missing': [], 'rules_required': 9}
        l.update(lulu or {})
        sg = {'temp_rules': ['PROTOCOL,STUN,REJECT'], 'routes': {}, 'route_direct': [], 'route_unknown': []}
        sg.update(surge or {})
        orig = (guard_status.snapshot_guard, guard_plus.lulu_status, guard_plus.surge_status, guard_plus.network_services, guard_plus.load_config, guard_plus.latest_manifest)
        guard_plus.guard_status.snapshot_guard = lambda: json.loads(json.dumps(b))
        guard_plus.lulu_status = lambda: l
        guard_plus.surge_status = lambda: sg
        guard_plus.network_services = lambda: services or []
        guard_plus.load_config = lambda: config or {}
        guard_plus.latest_manifest = lambda: None
        try:
            return guard_plus.full_audit()
        finally:
            (guard_status.snapshot_guard, guard_plus.lulu_status, guard_plus.surge_status, guard_plus.network_services, guard_plus.load_config, guard_plus.latest_manifest) = orig

    def ids(self, audit):
        return {f['id']: f for f in audit['findings']}

    def test_all_good_only_legacy(self):
        a = self.audit()
        self.assertEqual(set(self.ids(a)), {'legacy_active'})
        self.assertEqual(self.ids(a)['legacy_active']['fix'], 'legacy_retire')
        self.assertEqual(a['level'], 'partial')

    def test_protected_when_legacy_gone(self):
        a = self.audit(base={'legacy': {'launchd_loaded': False}})
        self.assertEqual(a['level'], 'protected'); self.assertEqual(a['fixable_count'], 0)

    def test_legacy_not_retired_without_lulu(self):
        a = self.audit(lulu={'rules_missing': ['x']})
        f = self.ids(a)
        self.assertIsNone(f['legacy_active']['fix'])
        self.assertEqual(f['lulu_rules_missing']['fix'], 'lulu_rules'); self.assertTrue(f['lulu_rules_missing']['admin'])
        self.assertEqual(a['level'], 'risk')

    def test_ipv6_stun_route_proxy(self):
        a = self.audit(base={'ipv6': {'global_unicast_present': True}, 'proxy': {'matches_expected': False}},
                       surge={'temp_rules': [], 'route_direct': ['claude.ai']},
                       services=[{'name': 'Wi-Fi', 'ipv6': 'Automatic'}, {'name': 'USB', 'ipv6': 'Link-local only'}])
        f = self.ids(a)
        self.assertEqual(f['ipv6_available']['fix'], 'ipv6_off'); self.assertIn('Wi-Fi', f['ipv6_available']['detail'])
        self.assertNotIn('USB', f['ipv6_available']['detail'])
        self.assertEqual(f['webrtc_open']['fix'], 'stun_block')
        self.assertEqual(f['claude_route_direct']['fix'], 'claude_route')
        self.assertEqual(f['proxy_mismatch']['fix'], 'system_proxy')
        self.assertTrue(a['needs_admin'])

    def test_lulu_missing(self):
        f = self.ids(self.audit(lulu={'installed': False}))
        self.assertEqual(f['lulu_missing']['fix'], 'lulu_install')


class AdminScriptTests(unittest.TestCase):
    def test_applescript_compiles_with_chinese_and_quotes(self):
        import subprocess
        script = guard_plus.admin_applescript("/bin/sh '/tmp/a b/fix.sh'", 'AI 线路助手需要管理员权限来修复 "Claude" 防护项\\。')
        self.assertNotIn('\\u', script)
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / 's.applescript', Path(d) / 's.scpt'
            src.write_text(script, encoding='utf-8')
            res = subprocess.run(['/usr/bin/osacompile', '-o', str(out), str(src)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_latest_manifest_skips_failed_runs(self):
        with tempfile.TemporaryDirectory() as d:
            orig = guard_plus.BACKUPS
            guard_plus.BACKUPS = Path(d)
            try:
                for name, undo in (('20260101-000001', [{'kind': 'temp_rules'}]), ('20260101-000002', [])):
                    (Path(d) / name).mkdir()
                    (Path(d) / name / 'manifest.json').write_text(json.dumps({'undo': undo}))
                self.assertEqual(guard_plus.latest_manifest().name, '20260101-000001')
            finally:
                guard_plus.BACKUPS = orig


if __name__ == '__main__':
    unittest.main()
