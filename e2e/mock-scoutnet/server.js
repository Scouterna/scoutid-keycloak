// Mock Scoutnet for the ScoutID e2e suite. No dependencies.
// Implements the 4 endpoints the provider's ScoutnetClient uses, plus test admin endpoints.
const http = require('http');
const crypto = require('crypto');
const { GROUPS, people } = require('./fixtures');

const PORT = process.env.PORT || 8080;
const TOKEN_TTL_MS = 10 * 60 * 1000; // non-persistent tokens

let P = people();
let profileFetches = 0; // calls of /api/get/profile since the last reset
let outage = false; // profile, roles and token refresh answer this status (503 by default)
let delayMs = 0; // profile, roles and token refresh answer this late
const tokens = new Map(); // token -> { key, persistent, appId, expires }
let issued = []; // every token handed out since the last reset, also those no longer valid

const log = (...a) => console.log(new Date().toISOString(), ...a);
const send = (res, code, body) => {
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(body));
};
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
    if (u.toLowerCase() === p.email.toLowerCase()) return key;
    if (/^\d+$/.test(u) && u.length < 10 && Number(u) === p.memberNo) return key;
  }
  return null;
}

function issueToken(key, appId) {
  const token = crypto.randomBytes(24).toString('hex');
  tokens.set(token, { key, appId: appId || null, persistent: !!appId, expires: Date.now() + TOKEN_TTL_MS });
  issued.push(token);
  return token;
}
function tokenOwner(req) {
  const m = /^Bearer (.+)$/.exec(req.headers.authorization || '');
  const t = m && tokens.get(m[1]);
  if (!t) return null;
  if (!t.persistent && t.expires < Date.now()) return null;
  return { token: m[1], ...t };
}

// ---- response shapes (see the provider's ScoutnetClient and client/dto/*) ---------------
const memberSummary = (p) => ({ member_no: p.memberNo, first_name: p.first, last_name: p.last, email: p.email });

function roleSummary(p) {
  const all = { ...p.groupRoles };
  for (const r of Object.values(p.troopRoles)) Object.assign(all, r);
  const out = {};
  for (const [id, key] of Object.entries(all)) out[id] = { role_key: key, role_name: key.replace(/_/g, ' ') };
  return out;
}

function profile(p) {
  const g = GROUPS[p.group];
  const contact = {};
  if (p.scouternaEmail) contact['1'] = { key: 'scouterna-email', value: p.scouternaEmail };
  // No personnummer in here, like the real profile API.
  return {
    member_no: p.memberNo, first_name: p.first, last_name: p.last, email: p.email,
    dob: p.dob, sex: p.sex, language: 'sv', avatar_url: null,
    contact_info: contact,
    memberships: {
      group: {
        [p.group]: {
          is_primary: true,
          group: { name: g.name, group_no: p.group },
          troop: p.troop ? { name: g.troops[p.troop], id: p.troop } : null,
          patrol: null,
          roles: p.groupRoles,
        },
      },
    },
    role_summary: roleSummary(p),
  };
}

function userRoles(p) {
  const empty = () => ({});
  return {
    organisation: empty(), region: empty(), project: empty(), network: empty(), corps: empty(), district: empty(),
    group: Object.keys(p.groupRoles).length ? { [p.group]: p.groupRoles } : {},
    troop: p.troopRoles,
    patrol: {},
  };
}

// ---- admin (test control; the port is published on 127.0.0.1 only) ---------------------
function state() {
  return {
    outage,
    delayMs,
    profileFetches,
    people: Object.entries(P).map(([key, p]) => ({
      key, first: p.first, last: p.last, member: p.member, memberNo: p.memberNo, pnr: p.pnr, email: p.email,
      persistentTokens: [...tokens.values()].filter((t) => t.key === key && t.persistent).length,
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
  } else if ((m = /^\/admin\/expire-tokens\/([\w-]+)$/.exec(path)) && P[m[1]]) {
    // Persistent tokens stop working for the profile, but can still be exchanged for new ones.
    for (const v of tokens.values()) if (v.key === m[1]) v.stale = true;
  } else if (path === '/admin/outage') { outage = body.enabled ? Number(body.status) || 503 : false; }
  else if (path === '/admin/delay') { delayMs = Number(body.ms) || 0; }
  else if ((m = /^\/admin\/rename\/([\w-]+)$/.exec(path)) && P[m[1]]) { P[m[1]].first = String(body.first); P[m[1]].last = String(body.last); }
  else if (path === '/admin/reset') { P = people(); tokens.clear(); issued = []; outage = false; delayMs = 0; profileFetches = 0; }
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
      if (!p || !p.member || p.password !== b.password) {
        log('authenticate FAIL');
        return send(res, 401, { err: 'Incorrect login: Invalid username or password' });
      }
      const token = issueToken(key, b.app_id);
      log('authenticate OK', key, b.app_id ? `(persistent, app_id=${b.app_id})` : '(short-lived)');
      return send(res, 200, { token, member: memberSummary(p) });
    }

    if (path === '/api/refresh_token' || path === '/api/get/profile' || path === '/api/get/user_roles') {
      if (delayMs) await new Promise((ok) => setTimeout(ok, delayMs));
      if (outage) return send(res, outage, { err: 'Scoutnet is down' });
    }

    if (path === '/api/refresh_token' && req.method === 'POST') {
      const t = tokenOwner(req);
      if (!t || !t.persistent) return send(res, 401, { err: 'Invalid or revoked token' });
      tokens.delete(t.token);
      const token = issueToken(t.key, t.appId);
      log('refresh OK', t.key);
      return send(res, 200, { token, member: memberSummary(P[t.key]) });
    }

    if (path === '/api/get/profile' || path === '/api/get/user_roles') {
      const t = tokenOwner(req);
      if (!t || t.stale || !P[t.key].member) return send(res, 401, { err: 'Invalid or expired token' });
      if (path.endsWith('profile')) profileFetches++;
      return send(res, 200, path.endsWith('profile') ? profile(P[t.key]) : userRoles(P[t.key]));
    }

    send(res, 404, { err: 'Not found' });
  } catch (e) {
    log('error', e);
    send(res, 500, { err: 'Internal error' });
  }
}).listen(PORT, () => log(`mock-scoutnet on :${PORT}`));
