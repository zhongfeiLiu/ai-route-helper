/* Local, on-demand AI endpoint/IP checks. Never changes a policy selection. */
'use strict';
const CLAUDE_NETWORK_LOCK = true;
const SETTINGS = {
  schema: 2,
  cacheKey: 'local-ai-node-ranking-v1',
  lockKey: 'local-ai-node-ranking-lock-v1',
  riskCacheKey: 'local-ai-node-ip-risk-v1',
  progressKey: 'local-ai-node-ranking-progress-v1',
  cancelKey: 'local-ai-node-ranking-cancel-v1',
  riskTtlMs: 24 * 3600 * 1000,      // IP 风险一天内基本不变；在此期间直接复用
  riskKeepMs: 7 * 24 * 3600 * 1000,  // 查询失败或受限时，最多回退到 7 天内的旧值
  staleMs: 30 * 60 * 1000,
  deadlineMs: 1750000,
  concurrency: 8,
  perNodeConcurrency: 2,
  requestTimeout: 10,
  // Discover providers from the user's live total-selection group.
};
const CORE = [
  {kind: 'chatgpt', url: 'https://chatgpt.com/'},
  {kind: 'codex', url: 'https://codex-cloud-backend.chatgpt.com/'},
  {kind: 'openai_api', url: 'https://api.openai.com/v1/models'},
];

function json(text, fallback) { try { const value = JSON.parse(text); return value === null ? fallback : value; } catch (_) { return fallback; } }
function allowedProbeURL(url) {
  return typeof url === 'string' && /^https:\/\/(chatgpt\.com|codex-cloud-backend\.chatgpt\.com|api\.openai\.com|api\.ipify\.org|www\.cloudflare\.com|proxycheck\.io)(?:\/|\?|$)/i.test(url);
}
function number(value) { return typeof value === 'number' && Number.isFinite(value); }
function safeText(value) { return String(value || '').replace(/[\r\n\t]/g, ' ').slice(0, 140); }
function compactName(node) {
  let name = node.name.replace(/^.*?::/, '').replace(/[\u{1F1E6}-\u{1F1FF}]/gu, '').replace(/^\|/, '');
  name = name.replace('专线2.5x-', '专线').replace('高速隧道1x-', '隧道').replace(/新加坡/g, 'SG');
  return node.provider + '·' + safeText(name);
}
function order(a, b) {
  const aiA = number(a.aiScore) ? a.aiScore : -1;
  const aiB = number(b.aiScore) ? b.aiScore : -1;
  if (aiA !== aiB) return aiB - aiA;
  const riskA = number(a.risk) ? a.risk : Infinity;
  const riskB = number(b.risk) ? b.risk : Infinity;
  if (riskA !== riskB) return riskA - riskB;
  const nameA = a.provider + a.name, nameB = b.provider + b.name;
  return nameA < nameB ? -1 : nameA > nameB ? 1 : 0;
}
function validPublicIP(ip) {
  if (typeof ip !== 'string' || ip.length > 45) return false;
  if (/^(?:\d{1,3}\.){3}\d{1,3}$/.test(ip)) {
    const p = ip.split('.').map(Number);
    return p.every((x,i) => x >= 0 && x <= 255 && String(x) === ip.split('.')[i]) && p[0] !== 0 && p[0] !== 10 && p[0] !== 127 && p[0] < 224 &&
      !(p[0] === 169 && p[1] === 254) && !(p[0] === 172 && p[1] >= 16 && p[1] <= 31) &&
      !(p[0] === 192 && p[1] === 168) && !(p[0] === 100 && p[1] >= 64 && p[1] <= 127) &&
      !(p[0] === 198 && (p[1] === 18 || p[1] === 19 || p[1] === 51 && p[2] === 100)) &&
      !(p[0] === 192 && p[1] === 0 && (p[2] === 0 || p[2] === 2)) &&
      !(p[0] === 203 && p[1] === 0 && p[2] === 113);
  }
  if (!/^[0-9a-f:]+$/i.test(ip)) return false;
  const parts = ip.split('::');
  if (parts.length > 2) return false;
  const left = parts[0] ? parts[0].split(':') : [];
  const right = parts.length === 2 && parts[1] ? parts[1].split(':') : [];
  const explicit = left.concat(right);
  if (!explicit.every(x => /^[0-9a-f]{1,4}$/i.test(x))) return false;
  if (parts.length === 1 ? left.length !== 8 : explicit.length >= 8) return false;
  const words = left.concat(Array(parts.length === 2 ? 8-explicit.length : 0).fill('0'),right).map(x=>parseInt(x,16));
  // Only globally routed unicast addresses; reject documentation/benchmark space.
  return words[0] >= 0x2000 && words[0] <= 0x3fff &&
    !(words[0] === 0x2001 && (words[1] === 0xdb8 || words[1] === 2)) &&
    !(words[0] === 0x3fff && words[1] < 0x1000);
}
function timeLabel(timestamp) {
  if (!number(timestamp)) return '未检测';
  // Fixed UTC+8 matches the user's Singapore timezone, independent of host timezone.
  const d = new Date(timestamp + 8 * 3600000);
  return d.toISOString().slice(5, 16).replace('T', ' ');
}
function outcome(kind, error, response, body) {
  const headers = {};
  for (const key of Object.keys((response && response.headers) || {})) headers[key.toLowerCase()] = response.headers[key];
  const parsed = json(String(body || ''), null);
  const err = parsed && parsed.error;
  const status = response ? Number(response.status) : null;
  const title = ((String(body || '').match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '').trim();
  const message = err && typeof err === 'object' ? String(err.message || '').toLowerCase() : '';
  const challenge = String(headers['cf-mitigated'] || '').toLowerCase() === 'challenge' || /just a moment/i.test(title);
  const regionBlocked = /unsupported.?country|not available in your country|region.*not supported/i.test(message + ' ' + (err && err.code || ''));
  let passed = false;
  if (!error && !challenge && !regionBlocked) {
    if (kind === 'chatgpt') passed = status === 200 && title === 'ChatGPT';
    else if (kind === 'claude_api') passed = status === 401 && err && err.type === 'authentication_error';
    else if (kind === 'codex' || kind === 'openai_api') passed = status === 401 && !!err && /authentication/.test(message);
  }
  let failure = null;
  if (error) {
    const text = String(error).toLowerCase();
    failure = /certificate.*(name|match)|hostname.*match/.test(text) ? '证书名称不匹配' :
      /certificate|ssl|tls/.test(text) ? 'TLS/证书连接失败' : /timed? ?out|timeout/.test(text) ? '连接超时' : '连接失败';
  } else if (challenge) failure = '需浏览器验证';
  else if (regionBlocked) failure = '地区限制响应';
  else if (!passed && CORE.some(x => x.kind === kind)) failure = '非预期响应 ' + status;
  return {kind, status, passed: !!passed, challenge, failure};
}
function summarize(node, probes) {
  const core = probes.filter(p => CORE.some(t => t.kind === p.kind));
  const counts = {};
  for (const target of CORE) counts[target.kind] = core.filter(p => p.kind === target.kind && p.passed).length;
  const ips = [...new Set(probes.filter(p => p.kind === 'exit_ip' && validPublicIP(p.ip)).map(p => p.ip))];
  const web = probes.find(p => p.kind === 'claude_web');
  const complete = core.length === 6;
  const gptPass = counts.chatgpt + counts.codex + counts.openai_api;
  return {...node, counts, coreRequests: core.length, aiScore: complete ? core.filter(p => p.passed).length / 6 * 100 : null,
    gpt: complete ? (gptPass === 6 ? '通过' : gptPass === 0 ? '失败' : '部分通过') : '未完成',
    claudeApi: '联网已锁定', claudeWeb: '联网已锁定',
    ips, risk: null, riskData: [], failures: [...new Set(core.map(p => p.failure).filter(Boolean))]};
}
function inventory(groups) {
  const nodes = [];
  const seen = new Set();
  const providers = (groups['总节点选择'] || []).filter(p => p && p.isGroup && p.enabled !== false).map(p => p.name);
  for (const provider of providers) {
    for (const p of groups[provider] || []) {
      if (!p || p.isGroup || p.enabled === false || !p.lineHash || !p.name) continue;
      if (/^(DIRECT|REJECT|REJECT-DROP)$/i.test(p.name)) continue;
      if (seen.has(p.lineHash)) continue;
      seen.add(p.lineHash);
      nodes.push({provider, name: p.name, policy: p.lineHash});
    }
  }
  return nodes;
}
function renderRanking(cache, nodes, message) {
  const byPolicy = new Map(((cache && cache.rows) || []).map(r => [r.policy, r]));
  const rows = nodes.map(n => byPolicy.get(n.policy) || {...n, aiScore: null, risk: null}).sort(order);
  const stale = cache && Date.now() - cache.finishedAt > SETTINGS.staleMs;
  const lines = [];
  if (cache && cache.partial) lines.push('上次检测未完成；未完成项显示未知，请重测。');
  if (message) lines.push(message);
  lines.push(cache ? timeLabel(cache.finishedAt) + (stale ? ' · 建议重测' : ' · 已排序') : '尚未检测');
  const best = rows[0];
  if (best) lines.push('首位 ' + compactName(best) + ' · GPT ' + (number(best.aiScore) ? best.aiScore : '—') + ' · 风险 ' + (number(best.risk) ? best.risk : '未知'));
  lines.push('打开「AI线路助手」查看、检测和选用');
  return {title: 'GPT 线路排名 · ' + nodes.length + ' 条', content: lines.join('\n'), style: 'info'};
}
function renderCurrent(cache, nodes, decisions) {
  let name = '总节点选择';
  const path = [];
  const seen = new Set();
  while (decisions[name] && !seen.has(name)) { seen.add(name); path.push(name); name = decisions[name]; }
  path.push(name);
  const node = nodes.find(n => n.name === name);
  const row = node && cache && cache.rows.find(r => r.policy === node.policy);
  const lines = [node ? compactName(node) : safeText(name)];
  if (!row) lines.push('当前节点尚无检测结果，或不在本次 ' + nodes.length + ' 条范围内。');
  else {
    lines.push('GPT 连通 ' + (number(row.aiScore) ? row.aiScore : '未知') + '/100；IP 风险 ' + (number(row.risk) ? row.risk + '/100' : '未知'));
    lines.push(timeLabel(cache.finishedAt) + (Date.now() - cache.finishedAt > SETTINGS.staleMs ? ' · 建议重测' : ' · 详情见助手'));
  }
  return {title: '当前线路', content: lines.join('\n'), style: 'info'};
}

async function run() {
  let done = false;
  let ownsLock = false;
  let deadline;
  let cancelTimer;
  let startedAt;
  let nodes = [];
  let cache = json($persistentStore.read(SETTINGS.cacheKey), null);
  if (cache && cache.schema !== SETTINGS.schema) cache = null;
  function finish(result) {
    if (done) return;
    done = true;
    if (deadline) clearTimeout(deadline);
    if (cancelTimer) clearTimeout(cancelTimer);
    if (ownsLock && json($persistentStore.read(SETTINGS.lockKey), {}).time === startedAt) $persistentStore.write(null, SETTINGS.lockKey);
    $done(result);
  }
  function request(options) {
    // Fail closed: no Claude, Anthropic, arbitrary host, or redirect probes.
    const allowed = allowedProbeURL(options.url);
    if (!CLAUDE_NETWORK_LOCK || !allowed) return Promise.resolve({error:'privacy policy blocked request', response:null, body:''});
    return new Promise(resolve => {
      $httpClient.get({...options, timeout: SETTINGS.requestTimeout, 'auto-cookie': false, 'auto-redirect': false, insecure: false},
        (error, response, body) => resolve({error, response, body: String(body || '')}));
    });
  }
  async function pool(items, concurrency, task, keyForItem, perKeyLimit) {
    const pending = items.map((item,index)=>({item,index}));
    const runningByKey = new Map();
    let running = 0, failed = false;
    await new Promise((resolve,reject)=>{
      function pump() {
        if (failed) return;
        while (!done && running < concurrency && pending.length) {
          const pos = pending.findIndex(job=>!keyForItem || (runningByKey.get(keyForItem(job.item)) || 0) < perKeyLimit);
          if (pos < 0) break;
          const job = pending.splice(pos,1)[0];
          const key = keyForItem ? keyForItem(job.item) : '';
          running++; runningByKey.set(key,(runningByKey.get(key)||0)+1);
          Promise.resolve().then(()=>task(job.item,job.index)).then(()=>{
            running--; runningByKey.set(key,runningByKey.get(key)-1); pump();
          },error=>{failed=true;reject(error);});
        }
        if (!running && (done || !pending.length)) resolve();
      }
      pump();
    });
  }
  try {
    const groups = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('无法读取节点列表')), 8000);
      $httpAPI('GET', '/v1/policy_groups', {}, data => { clearTimeout(timer); resolve(data || {}); });
    });
    nodes = inventory(groups);
    const mode = typeof $argument === 'string' ? $argument : 'ranking';
    const trigger = typeof $trigger === 'string' ? $trigger : '';
    if (mode === 'current') {
      finish(renderCurrent(cache, nodes, $surge.selectGroupDetails().decisions || {})); return;
    }
    const force = mode === 'refresh'; // Panels only read cached results; app initiates a scan.
    if (!force) { finish(renderRanking(cache, nodes)); return; }
    if (!nodes.length) throw new Error('本次范围内没有可检测节点');
    // A second click must not create duplicate scans or silently select another route.
    const existingLock = json($persistentStore.read(SETTINGS.lockKey), null);
    if (existingLock && Date.now() - existingLock.time < SETTINGS.deadlineMs + 30000) {
      finish(renderRanking(cache, nodes, '已有检测正在进行，请稍后刷新查看。')); return;
    }
    if (cache && Date.now() - cache.finishedAt < 60000) {
      finish(renderRanking(cache, nodes, '刚完成检测，60 秒后可再次重测。')); return;
    }
    startedAt = Date.now();
    $persistentStore.write(JSON.stringify({time:startedAt}), SETTINGS.lockKey); ownsLock = true;
    function checkCancellation() {
      if (done) return;
      const cancelledAt = Number($persistentStore.read(SETTINGS.cancelKey));
      const requestedAt = typeof __aiHelperRequestedAt === 'number' ? __aiHelperRequestedAt : startedAt;
      if (cancelledAt >= requestedAt) {
        const progress = json($persistentStore.read(SETTINGS.progressKey), {});
        $persistentStore.write(JSON.stringify({...progress,startedAt,stage:'cancelled',finishedAt:Date.now()}), SETTINGS.progressKey);
        finish(renderRanking(cache,nodes,'已停止检测，保留上次结果。'));
        return;
      }
      cancelTimer = setTimeout(checkCancellation, 500);
    }
    cancelTimer = setTimeout(checkCancellation, 500);
    const records = new Map(nodes.map(n => [n.policy, []]));
    let rows = [];
    function save(partial) {
      const result = {schema: SETTINGS.schema, startedAt, finishedAt: Date.now(), partial, rows: rows.length ? rows : nodes.map(n => summarize(n, records.get(n.policy)))};
      $persistentStore.write(JSON.stringify(result), SETTINGS.cacheKey);
      cache = result;
      return result;
    }
    deadline = setTimeout(() => {
      const partial = save(true);
      const progress = json($persistentStore.read(SETTINGS.progressKey), {});
      $persistentStore.write(JSON.stringify({...progress,stage:'partial',finishedAt:partial.finishedAt}), SETTINGS.progressKey);
      console.log('AI_RANK_SCAN ' + JSON.stringify({nodes:nodes.length, partial:true}));
      finish(renderRanking(partial, nodes, '检测达到时间上限；未完成项显示未知。'));
    }, SETTINGS.deadlineMs);
    const jobs = [];
    for (let round = 1; round <= 2; round++) for (const node of nodes) {
      for (const target of CORE) jobs.push({node, round, ...target});
      jobs.push({node, round, kind:'exit_ip', url:'https://api.ipify.org?format=json'});
    }
    let completedJobs = 0;
    $persistentStore.write(JSON.stringify({startedAt,completedJobs:0,totalJobs:jobs.length,stage:'endpoints'}), SETTINGS.progressKey);
    await pool(jobs, SETTINGS.concurrency, async job => {
      const result = await request({url:job.url, policy:job.node.policy});
      if (done) return;
      let record;
      if (job.kind === 'exit_ip') {
        let ip = !result.error && result.response && result.response.status === 200 ? (json(result.body, {}) || {}).ip : null;
        if (!validPublicIP(ip)) {
          const retry = await request({url:'https://www.cloudflare.com/cdn-cgi/trace', policy:job.node.policy});
          if (done) return;
          ip = !retry.error && retry.response && retry.response.status === 200 ? ((retry.body.match(/^ip=(.+)$/m) || [])[1] || '').trim() : null;
        }
        record = {kind:job.kind, ip:validPublicIP(ip) ? ip : null};
      } else record = outcome(job.kind, result.error, result.response, result.body);
      record.round = job.round;
      records.get(job.node.policy).push(record);
      completedJobs++;
      if (completedJobs % 12 === 0 || completedJobs === jobs.length) {
        $persistentStore.write(JSON.stringify({startedAt,completedJobs,totalJobs:jobs.length,stage:'endpoints'}), SETTINGS.progressKey);
        console.log('AI_RANK_PROGRESS ' + completedJobs + '/' + jobs.length);
      }
    }, job=>job.node.policy, SETTINGS.perNodeConcurrency);
    if (done) return;
    rows = nodes.map(n => summarize(n, records.get(n.policy)));
    $persistentStore.write(JSON.stringify({startedAt,completedJobs,totalJobs:jobs.length,stage:'risk'}), SETTINGS.progressKey);
    const allIPs = [...new Set(rows.flatMap(r => r.ips))];
    const riskCache = json($persistentStore.read(SETTINGS.riskCacheKey), {});
    const riskResults = {};
    let rateLimited = false, denied = false, usedStale = 0;
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    // ProxyCheck 免费档有短时频率限制：串行查询、遇 429 退避重试，而不是整批放弃。
    await pool(allIPs, 1, async ip => {
      const saved = riskCache[ip];
      if (saved && Date.now() - saved.queriedAt < SETTINGS.riskTtlMs && number(saved.risk)) { riskResults[ip] = saved; return; }
      for (let attempt = 0; attempt < 3 && !denied && !done; attempt++) {
        if (attempt) await wait(attempt * 3000);
        const result = await request({url:'https://proxycheck.io/v3/' + encodeURIComponent(ip) + '?tag=0', policy:'总节点选择'});
        if (done) return;
        const status = result.response && result.response.status;
        if (status === 429) { rateLimited = true; continue; }
        if (status === 401 || status === 403) { denied = true; break; }
        const parsed = json(result.body, {});
        const entry = parsed && parsed[ip];
        const risk = entry && entry.detections && entry.detections.risk;
        if (!result.error && status === 200 && ['ok','warning'].includes(parsed.status) && number(risk) && risk >= 0 && risk <= 100) {
          const item = {ip, risk, queriedAt:Date.now(), source:'ProxyCheck v3', type:entry.network && entry.network.type || null, country:entry.location && entry.location.country_code || null};
          riskResults[ip] = item; riskCache[ip] = item;
        }
        break;
      }
      if (!riskResults[ip] && saved && number(saved.risk) && Date.now() - saved.queriedAt < SETTINGS.riskKeepMs) {
        riskResults[ip] = {...saved, stale: true}; usedStale++;
      }
      await wait(250);
    });
    if (done) return;
    for (const row of rows) {
      row.riskData = row.ips.map(ip => riskResults[ip]).filter(Boolean);
      if (row.ips.length && row.riskData.length === row.ips.length) row.risk = Math.max(...row.riskData.map(x => x.risk));
    }
    // Keep only recent IP risk entries; never retain credentials or response bodies.
    for (const ip of Object.keys(riskCache)) if (!riskCache[ip] || Date.now() - riskCache[ip].queriedAt > SETTINGS.riskKeepMs) delete riskCache[ip];
    $persistentStore.write(JSON.stringify(riskCache), SETTINGS.riskCacheKey);
    const result = save(false);
    $persistentStore.write(JSON.stringify({startedAt,completedJobs,totalJobs:jobs.length,stage:'complete',finishedAt:result.finishedAt}), SETTINGS.progressKey);
    console.log('AI_RANK_SCAN ' + JSON.stringify({nodes:nodes.length, partial:false, durationSeconds:Math.round((Date.now()-startedAt)/1000), scores:rows.map(r => ({name:r.name, ai:r.aiScore, risk:r.risk}))}));
    const missing = allIPs.filter(ip => !riskResults[ip]).length;
    finish(renderRanking(result, nodes, missing ? 'IP 风险有 ' + missing + ' 个未取得，显示未知。' : usedStale ? '部分 IP 风险沿用 7 天内的旧值。' : undefined));
  } catch (error) {
    if (ownsLock && !done) {
      const progress = json($persistentStore.read(SETTINGS.progressKey), {});
      $persistentStore.write(JSON.stringify({...progress,startedAt,stage:'error',finishedAt:Date.now()}), SETTINGS.progressKey);
    }
    console.log('AI_RANK_ERROR ' + safeText(error && error.message || error));
    finish({title:'AI 排名检测未完成', content:'保留上次结果。' + safeText(error && error.message || error) + '\n没有切换线路，请稍后手动刷新。', style:'alert'});
  }
}

// Also usable by local tests without invoking any Surge API.
if (typeof module !== 'undefined' && module.exports) module.exports = {allowedProbeURL, SETTINGS, CORE, order, validPublicIP, outcome, summarize, inventory, renderRanking, renderCurrent};
else run();
