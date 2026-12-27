// Messenger relay: GET /health and /pending, POST /ack and /in/<name> (LINE, Telegram, Discord).
// SOURCES maps names to types; SECRET_<NAME> uppercases names and replaces - with _.
// D1, not KV: the VM polls every 30 s (2,880 lists a day) and KV's free plan allows 1,000 list calls a day.
// This Worker does not generate replies, except Discord's required interaction response.
function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

const enc = new TextEncoder();
const equal = (a, b) => timingSafeEqual(enc.encode(a), enc.encode(b));
const json = (value, status = 200) => new Response(JSON.stringify(value), {
  status,
  headers: { 'Content-Type': 'application/json' },
});
const bearer = (req, secret) => !!secret && equal(req.headers.get('Authorization') || '', 'Bearer ' + secret);

async function lineSignature(body, signature, secret) {
  const key = await crypto.subtle.importKey(
    'raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']
  );
  const mac = new Uint8Array(await crypto.subtle.sign('HMAC', key, enc.encode(body)));
  return equal(signature, btoa(String.fromCharCode(...mac)));
}

function describe(m) {
  switch (m.type) {
    case 'text':
      return m.text || '';
    case 'sticker':
      return ['[スタンプ]', (m.keywords || []).join(' '), m.text || ''].filter(Boolean).join(' ');
    case 'image':
      return '[画像]';
    case 'video':
      return '[動画]';
    case 'audio':
      return '[音声]';
    case 'file':
      return ['[ファイル]', m.fileName || ''].filter(Boolean).join(' ');
    case 'location':
      return ['[位置情報]', m.title || '', m.address || ''].filter(Boolean).join(' ');
    default:
      return '[' + m.type + ']';
  }
}

function hex(s, length) {
  if (!new RegExp('^[0-9a-fA-F]{' + length * 2 + '}$').test(s)) return null;
  return Uint8Array.from(s.match(/../g), x => parseInt(x, 16));
}

async function discordSignature(body, req, secret) {
  const sig = hex(req.headers.get('X-Signature-Ed25519') || '', 64);
  const pub = hex(secret, 32);
  const ts = req.headers.get('X-Signature-Timestamp') || '';
  if (!sig || !pub || !/^\d+$/.test(ts) || Math.abs(Date.now() / 1000 - Number(ts)) > 300) return false;
  try {
    let key;
    let alg = { name: 'Ed25519' };
    try {
      key = await crypto.subtle.importKey('raw', pub, alg, false, ['verify']);
    } catch {
      alg = { name: 'NODE-ED25519', namedCurve: 'NODE-ED25519' };
      key = await crypto.subtle.importKey('raw', pub, alg, false, ['verify']);
    }
    return await crypto.subtle.verify(alg, key, sig, enc.encode(ts + body));
  } catch {
    return false;
  }
}

async function save(db, key, source, kind, sender, event, messageId) {
  const sql = 'INSERT OR IGNORE INTO events ' +
    '(key,user_id,text,ts,message_id,source,kind,event_json) VALUES (?,?,?,?,?,?,?,?)';
  const result = await db.prepare(sql).bind(
    key, String(sender || ''), event.text || '', event.timestamp ?? null,
    String(messageId || ''), source, kind, JSON.stringify(event)
  ).run();
  return result.meta.changes || 0;
}

export default {
  async fetch(req, env) {
    const path = new URL(req.url).pathname;
    if (req.method === 'GET' && path === '/health') return json({ status: 'ok' });
    if (req.method === 'GET' && path === '/pending') {
      if (!bearer(req, env.FETCH_TOKEN)) return json({ error: 'unauthorized' }, 401);
      const params = new URL(req.url).searchParams;
      let query = env.DB.prepare('SELECT * FROM events ORDER BY ts, length(key), key LIMIT 100');
      if (params.has('sources')) {
        const names = params.get('sources').split(',');
        if (names.length > 50 || names.some(name => !/^[a-z0-9-]{1,32}$/.test(name))) {
          return json({ error: 'invalid sources' }, 400);
        }
        const placeholders = names.map(() => '?').join(',');
        query = env.DB.prepare(
          `SELECT * FROM events WHERE source IN (${placeholders}) ORDER BY ts, length(key), key LIMIT 100`
        ).bind(...names);
      }
      const { results } = await query.all();
      return json(results.map(r => ({ key: r.key, source: r.source, type: r.kind, event: JSON.parse(r.event_json) })));
    }
    if (req.method === 'POST' && path === '/ack') {
      if (!bearer(req, env.FETCH_TOKEN)) return json({ error: 'unauthorized' }, 401);
      let body;
      try {
        body = await req.json();
      } catch {
        return json({ error: 'invalid json' }, 400);
      }
      const keys = (Array.isArray(body?.keys) ? body.keys : []).filter(k => typeof k === 'string');
      if (keys.length > 500) return json({ error: 'too many keys' }, 400);
      // One DELETE per 50 keys: the Workers Free plan allows 50 D1 queries per invocation,
      // and /pending hands out up to 100 rows at a time.
      for (let i = 0; i < keys.length; i += 50) {
        const chunk = keys.slice(i, i + 50);
        await env.DB.prepare(`DELETE FROM events WHERE key IN (${chunk.map(() => '?').join(',')})`).bind(...chunk).run();
      }
      return json({ status: 'ok', deleted: keys.length });
    }
    const match = path.match(/^\/in\/([a-z0-9-]{1,32})$/);
    if (req.method !== 'POST' || !match) return json({ error: 'not found' }, 404);
    let sources;
    try {
      sources = JSON.parse(env.SOURCES || '{}');
      if (!sources || typeof sources !== 'object' || Array.isArray(sources)) throw Error();
    } catch {
      return json({ error: 'bad SOURCES' }, 500);
    }
    const name = match[1];
    const config = sources[name];
    const kind = typeof config === 'string' ? config : config?.type;
    if (!['line', 'telegram', 'discord'].includes(kind)) return json({ error: 'not found' }, 404);
    const secret = env['SECRET_' + name.toUpperCase().replaceAll('-', '_')];
    if (!secret) return json({ error: 'source not configured' }, 503);
    if (kind === 'telegram' && !equal(req.headers.get('X-Telegram-Bot-Api-Secret-Token') || '', secret)) {
      return json({ error: 'unauthorized' }, 401);
    }
    if (Number(req.headers.get('Content-Length')) > 262144) return json({ error: 'payload too large' }, 413);
    const bytes = await req.arrayBuffer();
    if (bytes.byteLength > 262144) return json({ error: 'payload too large' }, 413);
    const body = new TextDecoder().decode(bytes);
    const now = Date.now();
    if (kind === 'line' && !await lineSignature(body, req.headers.get('X-Line-Signature') || '', secret)) {
      return json({ error: 'invalid signature' }, 401);
    }
    if (kind === 'discord' && !await discordSignature(body, req, secret)) {
      return json({ error: 'invalid signature' }, 401);
    }
    let payload;
    try {
      payload = JSON.parse(body);
    } catch {
      return json({ error: 'invalid json' }, 400);
    }
    if (kind === 'line') {
      let stored = 0;
      for (const e of payload.events || []) {
        const m = e.message || {};
        const userId = e.source?.userId;
        if (e.type !== 'message' || !userId || !m.id || !m.type) continue;
        const event = {
          userId,
          sourceType: e.source?.type ?? null,
          ...(e.source?.groupId ? { groupId: e.source.groupId } : {}),
          ...(e.source?.roomId ? { roomId: e.source.roomId } : {}),
          text: describe(m),
          timestamp: e.timestamp || null,
          messageId: m.id,
          type: m.type,
          message: m,
          markAsReadToken: m.markAsReadToken || null,
          replyToken: e.replyToken || null,
        };
        stored += await save(env.DB, name + ':m_' + m.id, name, kind, userId, event, m.id);  // 0 for a redelivery
      }
      return json({ status: 'ok', stored });
    }
    if (kind === 'telegram') {
      const m = payload.message || payload.edited_message;
      if (!m) return json({ status: 'ok', stored: 0 });
      const type = typeof m.text === 'string' ? 'text' :
        ['photo', 'sticker', 'voice', 'audio', 'video', 'document', 'location'].find(k => m[k]) || 'other';
      const labels = {
        photo: '[写真]', sticker: '[スタンプ]', voice: '[音声]', audio: '[音声]',
        video: '[動画]', document: '[ファイル]', location: '[位置情報]', other: '[other]',
      };
      const text = typeof m.text === 'string' ? m.text : typeof m.caption === 'string' ? m.caption :
        [labels[type], type === 'sticker' ? m.sticker.emoji :
          type === 'document' ? m.document.file_name : ''].filter(Boolean).join(' ');
      const timestamp = payload.edited_message ? m.edit_date ?? m.date : m.date;
      const event = {
        updateId: payload.update_id ?? null,
        chatId: m.chat?.id ?? null,
        chatType: m.chat?.type ?? null,
        fromId: m.from?.id ?? null,
        fromName: m.from?.username || m.from?.first_name || '',
        messageId: m.message_id ?? null,
        type,
        text,
        message: m,
        edited: !!payload.edited_message,
        timestamp: timestamp == null ? null : timestamp * 1000,
      };
      const stored = await save(env.DB, name + ':u_' + payload.update_id, name, kind, event.fromId, event, m.message_id);
      return json({ status: 'ok', stored });
    }
    if (payload.type === 1) return json({ type: 1 });
    if (payload.type !== 2) return json({ error: 'unsupported interaction' }, 400);
    const user = payload.member?.user || payload.user || {};
    const options = payload.data?.options || [];
    const strings = [];
    function collect(options) {
      for (const option of options) {
        if (typeof option.value === 'string') strings.push(option);
        if (Array.isArray(option.options)) collect(option.options);
      }
    }
    collect(options);
    const text = strings.find(o => o.name === 'text')?.value ?? strings.map(o => o.value).join(' ');
    const ephemeral = config?.ephemeral === true;
    const event = {
      interactionId: payload.id ?? null,
      applicationId: payload.application_id ?? null,
      interactionToken: payload.token ?? null,
      userId: user.id ?? null,
      userName: user.global_name || user.username || '',
      channelId: payload.channel_id ?? null,
      guildId: payload.guild_id ?? null,
      command: payload.data?.name ?? null,
      text,
      timestamp: now,
      ephemeral,
    };
    await save(env.DB, name + ':i_' + payload.id, name, kind, user.id, event, payload.id);
    return json(ephemeral ? { type: 5, data: { flags: 64 } } : { type: 5 });
  },
};
