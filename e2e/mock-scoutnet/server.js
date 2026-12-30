// Mock Scoutnet for the ScoutID e2e suite. No dependencies.
// Implements the 3 endpoints the provider's ScoutnetClient uses, plus test admin endpoints.
// Answers are built from recordings of the real Scoutnet (responses/, personal data replaced); the nightly
// ../scoutnet-check.py compares those with what Scoutnet answers now. How tokens behave, as measured:
// - a token works only with the User-Agent that asked for it;
// - a login without app_id revokes the member's tokens of that User-Agent, one with app_id (10+ characters:
//   no expiry) only those with the same app_id too (device_name makes no difference).
// The real one also has /api/refresh_token, which the provider does not use and this one does not have.
// Assumed: what a token revoked by the member gets (401, as a replaced one).
const http = require('http');
const crypto = require('crypto');
const { GROUPS, people } = require('./fixtures');

// A fresh copy of a recorded answer: { status, headers, body }.
const recorded = (name) => JSON.parse(JSON.stringify(require(`./responses/${name}.json`)));

const PORT = process.env.PORT || 8080;
const TOKEN_TTL_MS = 40 * 60 * 1000; // non-persistent tokens (the API document says 10 min)

let P = people();
let profileFetches = 0; // calls of /api/get/profile since the last reset
let outage = false; // profile and roles answer this status (503 by default)
let delayMs = 0; // profile and roles answer this late
const tokens = new Map(); // token -> { key, userAgent, appId, expires (null: never) }
let issued = []; // every token handed out since the last reset, also those no longer valid
let logins = []; // what each successful authenticate since the last reset sent

const log = (...a) => console.log(new Date().toISOString(), ...a);
// Non-ASCII as \uXXXX, like PHP.
const send = (res, status, body, type = 'application/json') => {
  res.writeHead(status, { 'Content-Type': type });
  res.end(typeof body === 'string' ? body
    : JSON.stringify(body).replace(/[\u0080-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`));
};
const replay = (res, name) => {
  const r = recorded(name);
  send(res, r.status, r.body, r.headers['content-type']);
};
const notFound = (res) => replay(res, 'unknown_url');
// Scoutnet is PHP: an empty object comes out as an empty list.
const php = (o) => (Object.keys(o).length ? o : []);
const readBody = (req) => new Promise((ok) => {
  let b = ''; req.on('data', (c) => (b += c)); req.on('end', () => { try { ok(b ? JSON.parse(b) : {}); } catch { ok({}); } });
});

// Username can be personnummer (12 or 10 digits, with or without dash), email or member number.
function findByUsername(u) {
  u = String(u || '').trim();
  const digits = u.replace(/-/g, '');
  for (const [key, p] of Object.entries(P)) {
    if (/^\d{12}$/.test(digits) && digits === p.pnr) return key;
    if (/^\d{10}$/.test(digits) && digits === p.pnr.slice(2)) return key;
    if (p.email && u.toLowerCase() === p.email.toLowerCase()) return key;
    if (/^\d+$/.test(u) && u.length < 10 && Number(u) === p.memberNo) return key;
  }
  return null;
}

function issueToken(key, userAgent, appId) {
  const persistent = String(appId || '').length >= 10;
  const expires = persistent ? null : Date.now() + TOKEN_TTL_MS;
  const part = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
  const payload = { user_id: P[key].memberNo, app_id: appId || null, ...(expires && { exp: Math.floor(expires / 1000) }) };
  const token = `${part({ typ: 'JWT', alg: 'HS256' })}.${part(payload)}.${crypto.randomBytes(32).toString('base64url')}`;
  tokens.set(token, { key, userAgent, appId: appId || null, expires });
  issued.push(token);
  return token;
}
function login(key, userAgent, appId) {
  for (const [token, t] of tokens) {
    if (t.key === key && t.userAgent === userAgent && (!appId || t.appId === appId)) tokens.delete(token);
  }
  return issueToken(key, userAgent, appId);
}
const bearer = (req) => (/^Bearer (.+)$/.exec(req.headers.authorization || '') || [])[1];
function tokenOwner(req) {
  const token = bearer(req);
  const t = tokens.get(token);
  if (!t || t.userAgent !== req.headers['user-agent']) return null;
  if (t.expires && t.expires < Date.now()) return null;
  return { token, ...t };
}
function refused(req, res) {
  const token = bearer(req);
  if (!token) return replay(res, 'profile_no_token');
  const jwt = /^eyJ[\w-]*\.eyJ[\w-]*\.[\w-]+$/.test(token);
  replay(res, jwt ? 'profile_invalid_token' : 'profile_unrecognised_token');
}

// ---- answers: a recording with the fixture person filled in ----------------------------
const IDENTITY = { member_no: 'memberNo', first_name: 'first', last_name: 'last', email: 'email' };
function identify(target, p) {
  for (const [field, own] of Object.entries(IDENTITY)) target[field] = p[own];
}

function authentication(p, token) {
  const { body } = recorded('authenticate_ok');
  identify(body.member, p);
  return { ...body, token };
}

function profile(p) {
  const { body } = recorded('profile_ok');
  identify(body, p);
  Object.assign(body, { username: String(p.memberNo), dob: p.dob, sex: p.sex, last_login: p.lastLogin || null });

  const membership = Object.values(body.memberships.group)[0];
  Object.assign(membership, {
    group: { name: GROUPS[p.group].name, group_no: p.group },
    troop: p.troop ? { name: GROUPS[p.group].troops[p.troop], id: p.troop } : null,
    roles: p.groupRoles,
  });
  if (!Object.keys(p.groupRoles).length) delete membership.roles; // no key at all without a role
  body.memberships.group = { [p.group]: membership };

  const roles = { ...p.groupRoles };
  for (const r of Object.values(p.troopRoles)) Object.assign(roles, r);
  const summary = Object.values(recorded('profile_ok').body.role_summary)[0];
  body.role_summary = php(Object.fromEntries(Object.entries(roles).map(([id, key]) => [id,
    { ...summary, role_id: Number(id), role_key: key, role_name: key.replace(/_/g, ' '), assignments: [] }])));

  body.contact_info = php(p.scouternaEmail ? { 1: { key: 'scouterna-email', value: p.scouternaEmail } } : {});
  return body;
}

function userRoles(p) {
  const { body } = recorded('user_roles_ok');
  for (const kind of Object.keys(body)) body[kind] = [];
  body.group = php(Object.keys(p.groupRoles).length ? { [p.group]: p.groupRoles } : {});
  body.troop = php(p.troopRoles);
  return body;
}

// ---- admin (test control; the port is published on 127.0.0.1 only) ---------------------
function state() {
  return {
    outage,
    delayMs,
    profileFetches,
    logins,
    people: Object.entries(P).map(([key, p]) => ({
      key, first: p.first, last: p.last, member: p.member, memberNo: p.memberNo, pnr: p.pnr, email: p.email,
      persistentTokens: [...tokens.values()].filter((t) => t.key === key && !t.expires).length,
      userAgents: [...tokens.values()].filter((t) => t.key === key && !t.expires).map((t) => t.userAgent),
    })),
  };
}

async function admin(req, res, path) {
  // A browser cannot send application/json cross-site without a CORS preflight, which the mock
  // never answers: this keeps a web page from driving the test controls on localhost.
  if (req.method !== 'GET' && !/^application\/json\s*(;|$)/i.test(req.headers['content-type'] || '')) {
    return send(res, 415, { err: 'Content-Type: application/json required' });
  }
  const body = await readBody(req);
  if (path === '/admin/state') return send(res, 200, state());
  if (req.method !== 'POST') return send(res, 405, { err: 'POST required' });
  // The tests search Keycloak's database and exports for these.
  if (path === '/admin/issued-tokens') return send(res, 200, issued);
  let m;
  if ((m = /^\/admin\/make-member\/([\w-]+)$/.exec(path)) && P[m[1]]) { P[m[1]].member = true; }
  else if ((m = /^\/admin\/remove-member\/([\w-]+)$/.exec(path)) && P[m[1]]) { P[m[1]].member = false; }
  else if ((m = /^\/admin\/revoke-tokens\/([\w-]+)$/.exec(path)) && P[m[1]]) {
    for (const [t, v] of tokens) if (v.key === m[1]) tokens.delete(t);
  } else if (path === '/admin/outage') { outage = body.enabled ? Number(body.status) || 503 : false; }
  else if (path === '/admin/delay') { delayMs = Number(body.ms) || 0; }
  else if ((m = /^\/admin\/rename\/([\w-]+)$/.exec(path)) && P[m[1]]) { P[m[1]].first = String(body.first); P[m[1]].last = String(body.last); }
  else if (path === '/admin/reset') { P = people(); tokens.clear(); issued = []; logins = []; outage = false; delayMs = 0; profileFetches = 0; }
  else return send(res, 404, { err: 'unknown admin action or bad input' });
  log('admin:', path);
  send(res, 200, state());
}

// ---- router ----------------------------------------------------------------------------
http.createServer(async (req, res) => {
  const path = req.url.split('?')[0];
  try {
    if (path === '/health') return send(res, 200, { ok: true });
    if (path.startsWith('/admin/')) return await admin(req, res, path);

    if (path === '/api/authenticate' && req.method === 'POST') {
      const b = await readBody(req);
      const key = findByUsername(b.username);
      const p = key && P[key];
      const missing = [['username', b.username], ['password', b.password]]
        .filter(([, v]) => !v).map(([name]) => `Please enter your ${name}`);
      if (missing.length) return send(res, 401, { err: `Incorrect login: ${missing.join(', ')}` });
      if (!p || !p.member || p.password !== b.password) {
        log('authenticate FAIL');
        return replay(res, 'authenticate_wrong_password');
      }
      const token = login(key, req.headers['user-agent'], b.app_id);
      logins.push({ key, appId: b.app_id || null, appName: b.app_name || null });
      p.lastLogin = new Date().toISOString().slice(0, 19).replace('T', ' ');
      log('authenticate OK', key, b.app_id ? `(persistent, app_id=${b.app_id})` : '(short-lived)');
      return send(res, 200, authentication(p, token));
    }

    if (path === '/api/get/profile' || path === '/api/get/user_roles') {
      if (delayMs) await new Promise((ok) => setTimeout(ok, delayMs));
      if (outage === 404) return notFound(res);
      // A 4xx refusal is a page, as from a proxy: it says nothing about the token.
      if (outage > 0 && outage < 429) return send(res, outage, '<html><h1>Refused</h1></html>', 'text/html');
      if (outage) return send(res, outage, { err: 'Scoutnet is down' });
    }

    if (path === '/api/get/profile' || path === '/api/get/user_roles') {
      const t = tokenOwner(req);
      if (!t || !P[t.key].member) return refused(req, res);
      if (path.endsWith('profile')) profileFetches++;
      return send(res, 200, path.endsWith('profile') ? profile(P[t.key]) : userRoles(P[t.key]));
    }

    notFound(res);
  } catch (e) {
    log('error', e);
    send(res, 500, { err: 'Internal error' });
  }
}).listen(PORT, () => log(`mock-scoutnet on :${PORT}`));
