// ProxyCheck 限流：429 退避重试成功；持续受限时回退 7 天内旧值；没有旧值则显示未知。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(__dirname + '/ai-node-panel.js', 'utf8');
const groups = {'悠兔':[{name:'悠兔::A',lineHash:'pa'},{name:'悠兔::B',lineHash:'pb'},{name:'悠兔::C',lineHash:'pc'}]};
groups['总节点选择'] = [{name:'悠兔',isGroup:true}];
const IP = {pa:'64.118.140.1', pb:'64.118.140.2', pc:'64.118.140.3'};
const DAY = 86400000;
const store = new Map([['local-ai-node-ip-risk-v1', JSON.stringify({
  [IP.pb]: {ip:IP.pb, risk:33, queriedAt:Date.now()-3*DAY, source:'ProxyCheck v3'},   // 过期但 7 天内 → 兜底
  [IP.pc]: {ip:IP.pc, risk:5, queriedAt:Date.now()-9*DAY, source:'ProxyCheck v3'},    // 超过 7 天 → 丢弃
})]]);
const pcCalls = {};
const fastTimeout = (fn, ms) => setTimeout(fn, ms >= 1000000 ? ms : Math.min(ms, 3));
new Promise((resolve, reject) => {
  const context = {
    console:{log:()=>{}}, Promise, Map, Set, Date, Number, JSON, String, Math, Array, Object, RegExp, Infinity,
    setTimeout:fastTimeout, clearTimeout, encodeURIComponent, $argument:'refresh', $trigger:'http-api',
    $persistentStore:{read:k=>store.get(k)||null, write:(v,k)=>{if(v===null)store.delete(k);else store.set(k,v);return true;}},
    $httpAPI:(m,p,b,cb)=>cb(groups),
    $surge:{selectGroupDetails:()=>({decisions:{}})},
    $httpClient:{get:(opts,cb)=>{
      let status=401, body='{"error":{"message":"Missing authentication token"}}';
      if (opts.url.includes('ipify')) { status=200; body=JSON.stringify({ip:IP[opts.policy]}); }
      else if (opts.url === 'https://chatgpt.com/') { status=200; body='<title>ChatGPT</title>'; }
      else if (opts.url.includes('proxycheck')) {
        const ip = decodeURIComponent(opts.url.split('/v3/')[1].split('?')[0]);
        pcCalls[ip] = (pcCalls[ip]||0) + 1;
        if (ip === IP.pa && pcCalls[ip] <= 2 || ip !== IP.pa) { status=429; body='{"status":"denied"}'; }
        else { status=200; body=JSON.stringify({status:'ok',[ip]:{detections:{risk:0},network:{type:'Business'}}}); }
      }
      setTimeout(()=>cb(null,{status,headers:{}},body),1);
    }},
    $done:resolve,
  };
  try { vm.runInNewContext(code, context); } catch (e) { reject(e); }
}).then(result => {
  const rows = Object.fromEntries(JSON.parse(store.get('local-ai-node-ranking-v1')).rows.map(r => [r.name, r]));
  assert.equal(pcCalls[IP.pa], 3, '429 后应退避重试直到成功');
  assert.equal(rows['悠兔::A'].risk, 0);
  assert.equal(pcCalls[IP.pb], 3, '持续 429 最多尝试 3 次');
  assert.equal(rows['悠兔::B'].risk, 33, '受限时回退 7 天内旧值');
  assert.equal(rows['悠兔::B'].riskData[0].stale, true);
  assert.equal(rows['悠兔::C'].risk, null, '超过 7 天的旧值不得使用');
  const cache = JSON.parse(store.get('local-ai-node-ip-risk-v1'));
  assert.ok(!cache[IP.pc], '超过 7 天的缓存应清理');
  assert.match(result.content, /1 个未取得/);
  console.log('PASS: 429 backoff retry, stale ≤7d fallback, >7d dropped, missing reported.');
}).catch(e => { console.error(e); process.exit(1); });
