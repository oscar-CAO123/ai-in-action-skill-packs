// Twilio Function "press1" (deploy with visibility PROTECTED, so only signed Twilio requests reach it).
// The owner's call posts here when a key is pressed. 1 = dial the lead from our number and join the calls.
// Environment variable on the Function service: TWILIO_NUMBER (the caller ID, e.g. +61491570158).
// No packages, no storage. Only Australian numbers are dialled.

const AU = /^\+61[2-478]\d{8}$/;

function esc(s) {
  return String(s).replace(/[<>&"']/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&apos;' }[c]));
}

function twiml(digits, lead, callerId) {
  const say = (t) => `<Say voice="Polly.Olivia-Neural">${esc(t)}</Say>`;
  let body;
  if (digits !== '1') body = say('Okay. Not calling them.') + '<Hangup/>';
  else if (!AU.test(lead || '') || !AU.test(callerId || '')) body = say('Sorry, I can not call that number.') + '<Hangup/>';
  else body = say('Calling them now.')
    + `<Dial callerId="${esc(callerId)}" timeLimit="1800" answerOnBridge="true"><Number>${esc(lead)}</Number></Dial>`;
  return `<?xml version="1.0" encoding="UTF-8"?><Response>${body}</Response>`;
}

exports.twiml = twiml; // for the offline test

exports.handler = function (context, event, callback) {
  const res = new Twilio.Response();
  res.appendHeader('Content-Type', 'text/xml');
  res.setBody(twiml(String(event.Digits || ''), String(event.lead || ''), context.TWILIO_NUMBER));
  callback(null, res);
};
