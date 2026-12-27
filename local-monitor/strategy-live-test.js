// Run with node local-monitor/strategy-live-test.js
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync(__dirname+'/strategy.html','utf8');
const script = html.split('<script>')[1].split('function forecasts')[0];
const card = {querySelector:()=>null};
const render = new Function('document',script+';return live')({getElementById:()=>card});
const data = {connected:true,readings:{soc:{value:64,last_reported:new Date().toISOString()}},
 dynamicPreview:{status:'preview',socPct:64,asOf:Date.now()/1000,fixedIncomeGbp:.46572}};
render(data);
assert.match(card.innerHTML,/£0.47/);
for(const state of [{failed:true},{connected:false},{...data,dynamicPreview:{status:'SOC unavailable'}},
 {...data,dynamicPreview:{status:'preview',asOf:Date.now()/1000-200}}]){
 render(state);
 assert.match(card.innerHTML,/64%/);
 assert.match(card.innerHTML,/not live/);
 assert.doesNotMatch(card.innerHTML,/£0.47/);
}
assert.match(card.innerHTML,/Plan expired/);
render(data);
assert.match(card.innerHTML,/£0.47/);
