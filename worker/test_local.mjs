// Local end-to-end check of worker.js against wrangler dev (local D1, local secrets).
// Usage: node test_local.mjs   (exit code 0 = all checks passed)
import { spawn, execSync } from "node:child_process";
import { createHmac, generateKeyPairSync, sign as edSign } from "node:crypto";
import { rmSync, writeFileSync, readFileSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

// wrangler reads wrangler.toml / .dev.vars / SQL files from the current directory.
process.chdir(dirname(fileURLToPath(import.meta.url)));
const PORT = 8787;
const BASE = `http://127.0.0.1:${PORT}`;
const SECRET = "local-test-secret";
const TOKEN = "local-test-token";
const env = { ...process.env, WRANGLER_SEND_METRICS: "false" };
const wrangler = (args) => execSync(`npx --yes wrangler@4 ${args}`, { stdio: "inherit", env });

const pair = generateKeyPairSync('ed25519');
const publicKey = pair.publicKey.export({format:'der',type:'spki'}).subarray(-32).toString('hex');
writeFileSync("wrangler.test.toml", readFileSync("wrangler.toml.example", "utf8")
  .replace('"line":"line"', '"missing":"line","plain-discord":"discord","line":"line"'));
writeFileSync(".dev.vars", `FETCH_TOKEN=${TOKEN}\nSECRET_LINE=${SECRET}\nSECRET_TG=${SECRET}\nSECRET_DISCORD=${publicKey}\nSECRET_PLAIN_DISCORD=${publicKey}\n`);
rmSync(".wrangler/state", { recursive: true, force: true });
wrangler("d1 execute muse-messenger-connector --config wrangler.test.toml --local --file schema.sql");
// shell: Node refuses to spawn .cmd files directly on Windows (CVE-2024-27980).
const dev = spawn(`npx --yes wrangler@4 dev --config wrangler.test.toml --local --ip 127.0.0.1 --port ${PORT}`, { shell: true, env });
dev.stdout.on("data", () => {});
dev.stderr.on("data", () => {});

const sign = (body) => createHmac("sha256", SECRET).update(body).digest("base64");
const post = (path, body, headers = {}) =>
  fetch(BASE + path, { method: "POST", body, headers: { "Content-Type": "application/json", ...headers } });
const get = (path, headers = {}) => fetch(BASE + path, { headers });
const auth = { Authorization: `Bearer ${TOKEN}` };

let failed = 0;
function check(name, ok, detail = "") {
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + detail}`);
  if (!ok) failed++;
}

async function waitReady() {
  for (let i = 0; i < 90; i++) {
    try {
      if ((await get("/health")).ok) return;
    } catch (e) {
      // Not listening yet; wrangler dev takes a few seconds to start.
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error("wrangler dev did not become ready in 90 s");
}

try {
  await waitReady();
  const h = await get("/health");
  check("health", h.status === 200 && (await h.json()).status === "ok");

  const direct = (await import('data:text/javascript;base64,' + Buffer.from(readFileSync('worker.js')).toString('base64'))).default;
  const badSources = await direct.fetch(new Request('http://localhost/in/line', {method:'POST'}), {SOURCES:'{'});
  check('bad SOURCES', badSources.status === 500 && (await badSources.json()).error === 'bad SOURCES');
  const missing = await post('/in/missing', 'x');
  check('missing secret', missing.status === 503 && (await missing.json()).error === 'source not configured');

  const text = "こんにちは😀 テスト";
  const user = { type: "user", userId: "U1" };
  const body = JSON.stringify({
    destination: "Ubot",
    events: [
      { type: "message", replyToken: "rt-100", timestamp: 1700000000000, source: user,
        message: { type: "text", id: "100", text, markAsReadToken: "mr-100", quoteToken: "q-100" } },
      { type: "message", replyToken: "rt-101", timestamp: 1700000000001, source: user,
        message: { type: "sticker", id: "101", packageId: "446", stickerId: "1988", stickerResourceType: "STATIC", keywords: ["Happy", "Hello"], markAsReadToken: "mr-101" } },
      { type: "message", replyToken: "rt-102", timestamp: 1700000000002, source: user,
        message: { type: "image", id: "102", contentProvider: { type: "line" }, markAsReadToken: "mr-102" } },
      { type: "follow", replyToken: "rt-f", timestamp: 1700000000003, source: user },
      { type: "message", timestamp: 1700000000004, source: { type: "group", groupId: "G1" },
        message: { type: "text", id: "103", text: "group without userId" } },
    ],
  });
  let r = await post("/in/line", body, { "X-Line-Signature": "AAAA" });
  check("bad signature -> 401", r.status === 401, String(r.status));
  r = await post("/in/line", body);
  check("missing signature -> 401", r.status === 401, String(r.status));
  r = await post("/in/line", body, { "X-Line-Signature": sign(body) });
  const j = await r.json();
  check("valid webhook stores the three user messages", r.status === 200 && j.stored === 3, JSON.stringify(j));

  const verify = JSON.stringify({ destination: "Ubot", events: [] });
  r = await post("/in/line", verify, { "X-Line-Signature": sign(verify) });
  check("LINE console verify (empty events) -> 200", r.status === 200, String(r.status));

  r = await post("/in/line", body, { "X-Line-Signature": sign(body) });
  const again = await r.json();
  check("redelivery accepted and counted as nothing new", r.status === 200 && again.stored === 0, JSON.stringify(again));

  const bad = "{not json";
  r = await post("/in/line", bad, { "X-Line-Signature": sign(bad) });
  check("signed invalid json -> 400", r.status === 400, String(r.status));

  r = await post("/in/line", "x".repeat(262145));
  check("size limit", r.status === 413, String(r.status));

  r = await post("/webhook", body, { "X-Line-Signature": sign(body) });
  check("the old /webhook path is gone -> 404", r.status === 404, String(r.status));

  r = await get("/pending");
  check("pending without token -> 401", r.status === 401, String(r.status));
  r = await get("/pending", { Authorization: "Bearer wrong" });
  check("pending with wrong token -> 401", r.status === 401, String(r.status));

  r = await get("/pending", auth);
  const items = await r.json();
  check("pending returns three items after redelivery, oldest first", r.status === 200 && items.map((i) => i.key).join() === "line:m_100,line:m_101,line:m_102", JSON.stringify(items.map((i) => i.key)));
  check("pending items carry source and type", items.every((i) => i.source === "line" && i.type === "line"), JSON.stringify(items));
  const [t, s, im] = items.map((i) => i.event);
  check(
    "text item has the reply and read tokens",
    t && t.userId === "U1" && t.text === text && t.timestamp === 1700000000000 && t.messageId === "100" &&
      t.type === "text" && t.markAsReadToken === "mr-100" && t.replyToken === "rt-100" && t.message.quoteToken === "q-100",
    JSON.stringify(t)
  );
  check(
    "sticker item",
    s && s.type === "sticker" && s.text === "[スタンプ] Happy Hello" && s.message.packageId === "446" && s.message.stickerId === "1988" && s.markAsReadToken === "mr-101",
    JSON.stringify(s)
  );
  check("image item", im && im.type === "image" && im.text === "[画像]" && im.message.contentProvider.type === "line", JSON.stringify(im));

  r = await post("/ack", JSON.stringify({ keys: ["line:m_100"] }));
  check("ack without token -> 401", r.status === 401, String(r.status));
  r = await post("/ack", JSON.stringify({ keys: ["line:m_100", "line:m_101", "line:m_102", 123] }), auth);
  const a = await r.json();
  check("ack deletes string keys only", r.status === 200 && a.deleted === 3, JSON.stringify(a));

  r = await get("/pending", auth);
  check("pending empty after ack", (await r.json()).length === 0);

  r = await post("/ack", "null", auth);
  check("ack with a JSON body that is not an object -> 200, nothing deleted", r.status === 200 && (await r.json()).deleted === 0, String(r.status));
  const many = JSON.stringify({ destination: "Ubot", events: Array.from({ length: 120 }, (_, i) => (
    { type: "message", replyToken: "rt", timestamp: 1700000001000 + i, source: user, message: { type: "text", id: String(5000 + i), text: "n" } })) });
  r = await post("/in/line", many, { "X-Line-Signature": sign(many) });
  r = await get("/pending", auth);
  const page = await r.json();
  r = await post("/ack", JSON.stringify({ keys: page.map((i) => i.key) }), auth);
  const acked = await r.json();
  r = await get("/pending", auth);
  const rest = await r.json();
  check("a full page of 100 is acked in one call (chunked deletes)", page.length === 100 && acked.deleted === 100 && rest.length === 20, `${page.length} ${JSON.stringify(acked)} ${rest.length}`);
  await post("/ack", JSON.stringify({ keys: rest.map((i) => i.key) }), auth);
  r = await post("/ack", JSON.stringify({ keys: Array(501).fill("k") }), auth);
  check("ack refuses more than 500 keys", r.status === 400, String(r.status));

  r = await post('/in/absent', '{}'); check('missing source', r.status === 404);
  const tg = JSON.stringify({update_id:123,message:{message_id:42,date:1700000000,chat:{id:7,type:'private'},from:{id:8,first_name:'test'},text:'hello'}});
  r = await post('/in/tg', tg, {'X-Telegram-Bot-Api-Secret-Token':'wrong'}); check('telegram bad secret', r.status === 401);
  r = await post('/in/tg', 'x'.repeat(262145), {'X-Telegram-Bot-Api-Secret-Token':'wrong'});
  check('unauthorized oversized telegram request', r.status === 401);
  const th = {'X-Telegram-Bot-Api-Secret-Token':SECRET};
  r = await post('/in/tg', tg, th); check('telegram message', (await r.json()).stored === 1);
  r = await post('/in/tg', tg, th); check('telegram duplicate', (await r.json()).stored === 0);
  r = await post('/in/tg', '{"update_id":124}', th); check('telegram ignored', (await r.json()).stored === 0);
  const signed = async (obj, ts = String(Math.floor(Date.now()/1000)), bad = false, source = 'discord') => {
    const body = JSON.stringify(obj), signature = edSign(null, Buffer.from(ts + body), pair.privateKey).toString('hex');
    return post('/in/' + source, body, {'X-Signature-Timestamp':ts,'X-Signature-Ed25519':bad ? '00'.repeat(64) : signature});
  };
  r = await signed({type:1}); check('discord ping', (await r.json()).type === 1);
  r = await signed({type:1}, undefined, true); check('discord invalid signature', r.status === 401);
  r = await signed({type:1}, '1'); check('discord old timestamp', r.status === 401);
  r = await signed({type:2,id:'123',application_id:'456',token:'example',user:{id:'789',username:'example'},data:{name:'muse',options:[{name:'text',value:'hello'}]}});
  const dj = await r.json(); check('discord ephemeral command', dj.type === 5 && dj.data.flags === 64);
  r = await signed({type:2,id:'124',application_id:'456',token:'example',user:{id:'789'},data:{name:'muse'}}, undefined, false, 'plain-discord');
  check('discord normal command', JSON.stringify(await r.json()) === '{"type":5}');
  r = await get('/pending', auth); const all = await r.json();
  check('pending source and event shapes', all.length === 3 && all.every(x => x.key && x.source && x.type && x.event) &&
    all.some(x => x.source === 'discord' && x.event.text === 'hello' && x.event.applicationId === '456' && x.event.interactionToken === 'example') &&
    all.some(x => x.source === 'tg' && x.event.chatId === 7 && x.event.messageId === 42), JSON.stringify(all));
  r = await get('/pending?sources=tg', auth);
  const filtered = await r.json();
  check('pending filtered by source', filtered.length === 1 && filtered.every(x => x.source === 'tg'));
  r = await get('/pending?sources=tg,bad_name', auth);
  check('pending invalid source', r.status === 400);
  r = await get('/pending?sources=' + Array(51).fill('tg').join(','), auth);
  check('pending too many sources', r.status === 400);
  await post('/ack', JSON.stringify({keys:all.map(x=>x.key)}), auth);
  check('ack all', (await (await get('/pending', auth)).json()).length === 0);
  const group = JSON.stringify({events:[{type:'message',timestamp:1700000000000,source:{type:'group',groupId:'G1',userId:'U1'},message:{type:'text',id:'9',text:'x'}},{type:'message',timestamp:1700000000000,source:{type:'user',userId:'U1'},message:{type:'text',id:'10',text:'x'}}]});
  await post('/in/line', group, {'X-Line-Signature':sign(group)});
  const edit = JSON.stringify({update_id:200,edited_message:{message_id:1,date:10,edit_date:20,chat:{id:7},from:{id:8},text:'edited'}});
  await post('/in/tg', edit, th);
  await signed({type:2,id:'125',application_id:'456',token:'example',user:{id:'789'},data:{name:'muse',options:[{name:'sub',options:[{name:'other',value:'other'},{name:'text',value:'nested'}]}]}});
  const changed = await (await get('/pending', auth)).json();
  const groupEvent = changed.find(x => x.key === 'line:m_9')?.event;
  check('LINE conversation fields', groupEvent?.sourceType === 'group' && groupEvent?.groupId === 'G1');
  check('numeric key ordering', changed.filter(x => x.source === 'line').map(x => x.key).join() === 'line:m_9,line:m_10');
  const linePage = await (await get('/pending?sources=line', auth)).json();
  check('filtered numeric key ordering', linePage.map(x => x.key).join() === 'line:m_9,line:m_10');
  check('telegram edit timestamp', changed.find(x => x.key === 'tg:u_200')?.event.timestamp === 20000);
  check('discord nested options', changed.find(x => x.key === 'discord:i_125')?.event.text === 'nested');
  await post('/ack', JSON.stringify({keys:changed.map(x=>x.key)}), auth);
  r = await get("/nope");
  check("unknown path -> 404", r.status === 404, String(r.status));
} catch (e) {
  console.log("FAIL harness: " + e.message);
  failed++;
} finally {
  // Kill the whole tree (cmd -> npx -> wrangler -> workerd); dev.kill() would leave workerd running.
  if (process.platform === 'win32') {
    try { execSync(`taskkill /pid ${dev.pid} /T /F`, { stdio: 'ignore' }); }
    catch {
      // A process that already exited needs no termination; otherwise report the failure.
      if (dev.exitCode === null && dev.signalCode === null) { console.log('FAIL could not stop wrangler process tree'); failed++; }
    }
  } else dev.kill();
  rmSync('wrangler.test.toml', {force:true});
  rmSync('.dev.vars', {force:true});
  for (let attempt = 0; ; attempt++) {
    try { rmSync('.wrangler', {recursive:true,force:true, maxRetries:10, retryDelay:200}); break; }
    catch (e) { if (attempt >= 20) throw e; await new Promise(resolve => setTimeout(resolve, 250)); }
  }
}
console.log(failed ? `${failed} check(s) failed` : "all checks passed");
process.exit(failed ? 1 : 0);
