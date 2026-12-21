'use strict';
const assert=require('node:assert/strict');
const view=require('./fox-free-sessions.js');
const ev=(start,end,status)=>({start:Date.parse(start),end:Date.parse(end),status});
const events=[
 ev('2026-08-01T22:30Z','2026-08-01T23:30Z','joined'),
 ev('2026-08-02T12:00Z','2026-08-02T13:00Z','available'),
 ev('2026-08-02T13:00Z','2026-08-02T14:00Z','reported')
];
assert.equal(view.dayKey(events[0].end),'2026-08-02');
assert.equal(view.forDay({events},'2026-08-01',0).length,1);
assert.equal(view.forDay({events},'2026-08-02',0).length,3);
assert.equal(view.forDay({events},'2026-08-02',Date.parse('2026-08-03')).length,2);
assert.match(view.statusLabel.reported,/unconfirmed/);
console.log('Provider session date and status checks passed');
