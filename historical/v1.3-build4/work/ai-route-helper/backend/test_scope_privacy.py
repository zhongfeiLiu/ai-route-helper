import copy
from pathlib import Path
import tempfile
import unittest
from backend import Backend, HelperError, inventory, make_snapshot, private_write, TOP
from test_backend import fixture, option, FakeSurge, NOW

class ScopePrivacyTests(unittest.TestCase):
    def test_dynamic_all_regions_and_new_provider(self):
        s=fixture();s['groups'][TOP].append(option('新增订阅','new-group',True));s['groups']['新增订阅']=[option('日本东京','japan'),option('美国洛杉矶','us')]
        s['groups']['悠兔'].append(option('悠兔::香港1','hk'))
        self.assertTrue({'POLICY::japan','POLICY::us','POLICY::hk'} <= {n['id'] for n in inventory(s)})
        s['groups']['新增订阅']=[option('美国洛杉矶','us')]
        self.assertNotIn('POLICY::japan',{n['id'] for n in inventory(s)})
    def test_direct_reject_disabled_group_and_duplicate_excluded(self):
        s=fixture();s['groups']['悠兔'] += [option('DIRECT','direct'),option('REJECT','reject'),option('失效','disabled',enabled=False),option('子组','nested',True),copy.deepcopy(s['groups']['悠兔'][0])]
        self.assertEqual(len(inventory(s)),5)
    def test_protocol_and_claude_status(self):
        snap=make_snapshot(fixture())
        self.assertEqual(snap['protocol_version'],2);self.assertTrue(snap['claude_locked']);self.assertEqual(snap['score_kind'],'gpt')
        self.assertTrue(all(n['claude_api']=='联网已锁定' and n['claude_web']=='联网已锁定' for n in snap['nodes']))
    def test_old_combined_score_never_relabelled_as_gpt(self):
        s=fixture();s['cache']['schema']=1;r=s['cache']['rows'][0];r.update(aiScore=75,coreRequests=8,counts={'chatgpt':2,'codex':2,'openai_api':2,'claude_api':0},failures=['Claude failed'])
        snap=make_snapshot(s);n=next(n for n in snap['nodes'] if n['id']=='POLICY::a')
        self.assertEqual(n['ai'],100);self.assertEqual(n['failures'],[])
        self.assertIsNone(next(n for n in snap['nodes'] if n['id']=='POLICY::b')['ai'])
    def test_old_or_claude_capable_scanner_is_not_launched(self):
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp);b=Backend(FakeSurge(),home,home/'scanner.js',lambda:NOW)
            b.spawn=lambda *a,**k: self.fail('Must not spawn a privacy-invalid scanner')
            for source in ['// old scanner','const CLAUDE_NETWORK_LOCK = true; const u="https://api.anthropic.com/v1/models";']:
                private_write(b.scanner,source)
                with self.assertRaises(HelperError) as ctx:b.start_scan()
                self.assertEqual(ctx.exception.code,'PRIVACY_LOCK')
if __name__=='__main__':unittest.main()
