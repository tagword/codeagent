// 团队面板：步骤/运行级 token 用量展示（静态契约测试）
const fs = require('fs');
const path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'codeagent/web/static/25-teams-panel.js'), 'utf8');

function assert(cond, msg) { if (!cond) { console.error('FAIL: ' + msg); process.exit(1); } }

assert(src.includes('function _stepUsageHtml('), 'missing _stepUsageHtml');
assert(src.includes('function _fmtTokens('), 'missing _fmtTokens');
assert(src.includes('function _runUsageTotal('), 'missing _runUsageTotal');
assert(src.includes('_stepUsageHtml(s)'), 'step usage not rendered');
assert(src.includes('_runUsageTotal(run)'), 'run usage not rendered');
assert(src.includes('team-step__usage'), 'missing usage class');
assert(src.includes('team-run-usage'), 'missing run usage class');
assert(src.includes("' tokens'"), 'markdown export missing token');

// 行为：用桩跑 _fmtTokens / _runUsageTotal / _stepUsageHtml
const vm = require('vm');
const utils = fs.readFileSync(path.join(__dirname, '..', 'codeagent/web/static/00-utils.js'), 'utf8');
const ctx = { console, document: { readyState: 'complete', addEventListener: () => {}, getElementById: () => null }, window: {}, localStorage: { getItem: () => null, setItem: () => {} }, setTimeout, clearTimeout };
vm.createContext(ctx);
vm.runInContext(utils + '\n' + src + '\nthis.__t = { _fmtTokens, _runUsageTotal, _stepUsageHtml };', ctx);
const t = ctx.__t;
assert(t._fmtTokens(190) === '190 tok', 'fmt 190');
assert(t._fmtTokens(21246) === '21.2k tok', 'fmt 21246');
assert(t._fmtTokens(2500000) === '2.5M tok', 'fmt 2.5M');
assert(t._runUsageTotal({ steps: [{ usage: { total_tokens: 100 } }, { usage: { total_tokens: 50 } }, {}] }) === 150, 'run total');
assert(t._runUsageTotal({ usage: { total_tokens: 999 }, steps: [{ usage: { total_tokens: 1 } }] }) === 999, 'prefer run.usage');
assert(t._runUsageTotal({ usage: { total_tokens: 0 }, steps: [{ usage: { total_tokens: 7 } }] }) === 7, 'fallback when run.usage is 0');
assert(t._stepUsageHtml({ usage: {} }) === '', 'empty usage -> empty');
assert(t._stepUsageHtml({}) === '', 'no usage -> empty');
const h = t._stepUsageHtml({ usage: { total_tokens: 21246, prompt_tokens: 21179, completion_tokens: 67, model: 'm' } });
assert(h.includes('21.2k tok') && h.includes('title='), 'step usage html: ' + h);
console.log('OK team panel usage');
