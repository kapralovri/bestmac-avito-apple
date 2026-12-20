const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const storage = new Map(), sent = [];
let ok = true, price = 95000;
const ctx = {
  location: { hash: "", href: "https://www.avito.ru/moskva/noutbuki" },
  setTimeout() {},
  localStorage: { getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v) },
  chrome: {
    runtime: { sendMessage: (_, cb) => cb({}) },
    storage: { local: { get: (_, cb) => cb({ token: "test", lastPostAt: Date.now() }), set() {} } },
  },
  document: {
    querySelector: () => null,
    querySelectorAll: () => [{ querySelector: s => {
      if (s.includes("item-title")) return {href: "https://www.avito.ru/moskva/noutbuki/mac_1234567", getAttribute: () => "Mac"};
      if (s.includes("price")) return { getAttribute: () => String(price) };
      return null;
    }}],
  },
  fetch: async (_, req) => { sent.push(JSON.parse(req.body).cards[0].price); return {ok}; },
};
vm.runInNewContext(fs.readFileSync(__dirname + "/content.js", "utf8"), ctx);
(async () => {
  await ctx.tick();
  await ctx.tick();
  price = 72000;
  ok = false;
  await ctx.tick();
  ok = true;
  await ctx.tick();
  await ctx.tick();
  price = 82000;
  await ctx.tick();
  assert.deepEqual(sent, [95000, 72000, 72000, 82000]);
  console.log("OK — новая цена, дубль, ошибка отправки, повтор, рост");
})().catch(err => { console.error(err); process.exitCode = 1; });
