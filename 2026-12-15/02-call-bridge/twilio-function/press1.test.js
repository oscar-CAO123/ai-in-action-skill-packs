// Offline test for press1.js with a stand-in for Twilio's runtime. Run: node twilio-function/press1.test.js
const assert = require('node:assert');
let body = null;
global.Twilio = { Response: class { appendHeader() {} setBody(b) { body = b; } } };
const fn = require('./press1.js');
const NUM = '+61491570158';
const run = (event) => { fn.handler({ TWILIO_NUMBER: NUM }, event, () => {}); return body; };

let out = run({ Digits: '1', lead: '+61491570156' });
assert.match(out, /<Number>\+61491570156<\/Number>/);
assert.match(out, /callerId="\+61491570158"/);

for (const d of ['2', '', '11', '*']) assert.doesNotMatch(run({ Digits: d, lead: '+61491570156' }), /<Dial/);
for (const lead of ['+14155550100', '+6140000012', '', '+61491570156<Hangup/>', '+61900000000'])
  assert.doesNotMatch(run({ Digits: '1', lead }), /<Dial/);
assert.doesNotMatch(fn.twiml('1', '+61491570156', ''), /<Dial/); // no caller ID set: no call
console.log('press1: all checks OK');
