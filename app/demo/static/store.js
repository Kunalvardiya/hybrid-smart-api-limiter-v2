"use strict";

const $ = (id) => document.getElementById(id);
const currency = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 0,
});
const historyLimit = 30;
const store = "/api/store";
const page = location.pathname.split("/")[2] || ({activity: "security", profile: "account", shop: "shop"}[location.hash.slice(1)] || "home");
for (const section of document.querySelectorAll("[data-pages]")) {
  section.hidden = !section.dataset.pages.split(" ").includes(page);
}
if (page === "history") {
  $("activity-title").textContent = "Request history";
  $("security-panels").hidden = true;
}
if (page === "deals") $("shop-title").textContent = "Current offers";
for (const link of document.querySelectorAll("nav a")) {
  if (link.pathname === location.pathname) link.setAttribute("aria-current", "page");
}

function readSession(name, fallback) {
  try { return JSON.parse(sessionStorage.getItem(name)) ?? fallback; }
  catch { return fallback; }
}

function saveSession(name, value) {
  try { sessionStorage.setItem(name, JSON.stringify(value)); } catch {}
}
const history = $("history");
const identityKey = "daymark-judge-key";

function randomKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return "judge-" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function judgeKey(storageKey = identityKey) {
  const generated = randomKey();
  try {
    const key = sessionStorage.getItem(storageKey) || generated;
    sessionStorage.setItem(storageKey, key);
    return key;
  } catch {
    return generated;
  }
}

const key = judgeKey();
const checkoutKey = judgeKey("daymark-checkout-session");
const savedHistory = readSession("daymark-history", []);
const bag = readSession("daymark-bag", []);
const maxQuantity = 20;
const evidence = readSession("daymark-evidence", []);

function historyRow(item) {
  const entry = document.createElement("li");
  const route = document.createElement("code");
  route.textContent = `${item.method || "GET"} ${item.path}`;
  const result = document.createElement("span");
  result.textContent = [new Date(item.timestamp).toLocaleTimeString(), item.status, outcomeLabels[item.outcome],
    item.policy, item.latency, item.gateway].filter(Boolean).join(" · ");
  entry.dataset.outcome = item.outcome || "";
  entry.append(route, result);
  return entry;
}

const outcomeLabels = {
  allowed: "Allowed", limited: "Bucket exhausted", blocked: "Policy block",
  bypassed: "Limiter bypassed", rejected: "Limiter unavailable", bad_gateway: "Backend unavailable",
};

function responseMessage(response) {
  const outcome = response.headers.get("X-RateLimit-Outcome");
  const retry = response.headers.get("Retry-After");
  const hint = /^\d+$/.test(retry ?? "") ? ` Retry-After: ${retry} s.` : "";
  if (response.status === 429) {
    if (outcome === "blocked") return "Temporarily blocked by the gateway policy." + hint;
    if (outcome === "limited") {
      return "Too many requests. The token bucket is exhausted." + hint;
    }
    return "The request was rate limited." + hint;
  }
  if (response.status === 403) return "Access forbidden for this request.";
  if (response.headers.get("X-RateLimit-Status") === "bypassed") return "The gateway bypassed token limiting.";
  if (outcome === "rejected") return "The protection service is temporarily unavailable." + hint;
  if (outcome === "bad_gateway") return "The storefront service is temporarily unavailable.";
  if (!response.ok) return `The service returned HTTP ${response.status}.`;
  return "";
}

function record(path, method, response, elapsed, message) {
  const status = response ? `HTTP ${response.status}` : "Network error";
  const policy = response?.headers.get("X-Policy-State") || "—";
  const outcome = response?.headers.get("X-RateLimit-Outcome");
  const gateway = response?.headers.get("X-Gateway-Instance") || "—";
  const retry = response?.headers.get("Retry-After");
  const latency = `${Math.round(elapsed)} ms`;
  $("last-status").textContent = status;
  $("last-policy").textContent = policy;
  $("last-policy").dataset.state = policy;
  $("last-latency").textContent = latency;
  $("last-tokens").textContent = response?.headers.get("X-RateLimit-Remaining") ?? "—";
  $("last-capacity").textContent = response?.headers.get("X-RateLimit-Limit") ?? "—";
  $("last-retry").textContent = /^\d+$/.test(retry ?? "") ? `${retry} s` : "—";
  $("last-client").textContent = response?.headers.get("X-Client-Id") ?? "—";
  $("last-gateway").textContent = gateway;
  $("last-message").textContent = message;

  const item = {method, path: new URL(path, location.href).pathname, status, outcome, policy, latency, gateway,
    timestamp: Number(response?.headers.get("X-Decision-Timestamp")) || Date.now(),
    client: response?.headers.get("X-Client-Id"), capacity: response?.headers.get("X-RateLimit-Limit"),
    remaining: response?.headers.get("X-RateLimit-Remaining"), refill: response?.headers.get("X-RateLimit-Refill"),
    consumed: response?.headers.get("X-RateLimit-Consumed"),
    upstreamStatus: response?.headers.get("X-Upstream-Status"), receipt: response?.headers.get("X-Backend-Receipt"),
  };
  $("last-refill").textContent = item.refill ? `${item.refill} tokens/s` : "—";
  const alert = $("security-alert");
  alert.hidden = outcome !== "blocked";
  alert.textContent = outcome === "blocked"
    ? `BLOCKED · ${item.client} · ${new Date(item.timestamp).toLocaleTimeString()} · ${message}` : "";
  savedHistory.unshift(item);
  savedHistory.splice(historyLimit);
  saveSession("daymark-history", savedHistory);
  history.prepend(historyRow(item));
  if (history.children.length > historyLimit) history.lastElementChild.remove();
}

async function request(path, identity = key, { payload, checkout = false } = {}) {
  const start = performance.now();
  let response;
  let data;
  let message;
  const method = payload ? "POST" : "GET";
  const headers = { "X-API-Key": identity };
  if (checkout) headers["X-Checkout-Session"] = checkoutKey;
  if (payload) headers["Content-Type"] = "application/json";
  try {
    response = await fetch(path, {
      method, headers, body: payload ? JSON.stringify(payload) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(12000),
    });
    message = responseMessage(response);
    if (response.ok) data = await response.json();
    else if (checkout && [402, 409, 422].includes(response.status)) {
      const problem = await response.json();
      if (typeof problem.detail === "string") message = problem.detail;
    }
  } catch {
    message = response ? "The API response could not be read." : "Could not reach the API or the request timed out.";
  }
  if (identity === key) record(path, method, response, performance.now() - start, message);
  return {
    data, message, status: response?.status, client: response?.headers.get("X-Client-Id"),
    timestamp: Number(response?.headers.get("X-Decision-Timestamp")) || Date.now(),
    gateway: response?.headers.get("X-Gateway-Instance"),
    remaining: response?.headers.get("X-RateLimit-Remaining"),
    refill: response?.headers.get("X-RateLimit-Refill"),
    consumed: response?.headers.get("X-RateLimit-Consumed"),
    upstreamStatus: response?.headers.get("X-Upstream-Status"),
    receipt: response?.headers.get("X-Backend-Receipt"),
    policy: response?.headers.get("X-Policy-State"),
    capacity: response?.headers.get("X-RateLimit-Limit"),
    outcome: response?.headers.get("X-RateLimit-Outcome"),
  };
}

function productArt(product) {
  const image = document.createElement("img");
  image.className = "product-art";
  image.src = product.image_url;
  image.alt = product.name;
  image.width = image.height = 640;
  image.loading = "lazy";
  return image;
}

function productCard(product) {
  const button = document.createElement("a");
  button.href = `/demo/product/${encodeURIComponent(product.id)}`;
  button.className = "product";
  const info = document.createElement("span");
  info.className = "product-info";
  const label = document.createElement("small");
  label.textContent = product.category;
  const name = document.createElement("strong");
  name.textContent = product.name;
  const price = document.createElement("span");
  price.textContent = currency.format(product.price);
  if (product.original_price) {
    const previous = document.createElement("del");
    previous.textContent = " " + currency.format(product.original_price);
    price.append(previous);
  }
  info.append(label, name, price);
  button.append(productArt(product), info);

  return button;
}

const catalogButton = $("search").querySelector("button");

async function searchCatalog(query) {
  catalogButton.disabled = true;
  $("reset-search").disabled = true;
  $("products").setAttribute("aria-busy", "true");
  $("catalog-message").textContent = "Loading products…";
  const result = await request(`${store}/catalog?${new URLSearchParams({ q: query, category: $("category").value, deals: page === "deals" })}`);
  if (result.data) {
    if ($("category").options.length === 1) {
      for (const category of result.data.categories) $("category").add(new Option(category, category));
    }
    $("products").replaceChildren(...result.data.products.map(productCard));
    const count = result.data.products.length;
    $("catalog-message").textContent = query
      ? (count ? `${count} ${count === 1 ? "product" : "products"} found.` : "No products match your search.")
      : "";
  } else {
    $("catalog-message").textContent = result.message;
  }
  $("products").setAttribute("aria-busy", "false");
  $("reset-search").hidden = !query;
  $("reset-search").disabled = false;
  catalogButton.disabled = false;
}

async function showProduct(id) {
  const panel = $("product-page-content");
  panel.textContent = "Loading product…";
  const { data, message } = await request(`${store}/products/${encodeURIComponent(id)}`);
  if (!data) {
    panel.textContent = message;
    return;
  }
  const name = document.createElement("h1");
  name.textContent = data.name;
  const description = document.createElement("p");
  description.textContent = data.description;
  const price = document.createElement("p");
  price.textContent = currency.format(data.price);
  const add = document.createElement("button");
  add.textContent = "Add to bag";
  add.addEventListener("click", () => {
    const item = bag.find((product) => product.id === data.id);
    if (item?.quantity >= maxQuantity) {
      confirmation.textContent = "The demo limit is 20 per item.";
      return;
    }
    if (item) item.quantity++;
    else bag.push({ id: data.id, name: data.name, price: data.price, quantity: 1 });
    saveSession("daymark-bag", bag);
    add.textContent = "Add another";
    confirmation.textContent = `${data.name} added to your bag.`;
  });
  const confirmation = document.createElement("p");
  confirmation.setAttribute("role", "status");
  panel.replaceChildren(productArt(data), name, description, price, add, confirmation);
}

function subtotal() {
  return bag.reduce((sum, item) => sum + item.price * item.quantity, 0);
}

function renderBag(focusIndex, focusAction) {
  const list = $("bag-items");
  list.replaceChildren();
  for (const [index, item] of bag.entries()) {
    const row = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = `${item.name} × ${item.quantity} · ${currency.format(item.price * item.quantity)}`;
    const controls = document.createElement("div");
    controls.className = "controls";
    for (const [action, change, name, symbol] of [
      ["less", -1, "Decrease", "−"], ["more", 1, "Increase", "+"], ["remove", -item.quantity, "Remove", "Remove"],
    ]) {
      const button = document.createElement("button");
      button.className = "secondary";
      button.textContent = symbol;
      button.dataset.action = action;
      button.setAttribute("aria-label", `${name} ${item.name} quantity`);
      button.disabled = action === "more" && item.quantity >= maxQuantity;
      button.addEventListener("click", () => {
        item.quantity += change;
        if (item.quantity <= 0) bag.splice(index, 1);
        saveSession("daymark-bag", bag);
        renderBag(index, action);
      });
      controls.append(button);
    }
    row.append(label, controls);
    list.append(row);
  }
  $("bag-total").textContent = bag.length ? `Subtotal ${currency.format(subtotal())}` : "Your bag is empty.";
  $("checkout-link").hidden = !bag.length;
  if (focusIndex !== undefined) {
    const row = list.children[Math.min(focusIndex, list.children.length - 1)];
    (row?.querySelector(`[data-action="${focusAction}"]:enabled`) ||
     row?.querySelector("button:enabled") || $("bag").querySelector('a[href="/demo/shop"]')).focus();
  }
}

function prepareCheckout() {
  const form = $("checkout-form");
  $("place-order").disabled = !bag.length;
  $("checkout-result").textContent = bag.length ? "" : "Add a product to your bag before checking out.";
  for (const item of bag) {
    const row = document.createElement("li");
    row.textContent = `${item.name} × ${item.quantity}`;
    $("checkout-items").append(row);
  }
  $("checkout-total").textContent = `Estimated subtotal ${currency.format(subtotal())}`;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if ($("place-order").disabled) return;
    const fields = Object.fromEntries(new FormData(form));
    const attempt = readSession("daymark-checkout-attempt", null) || crypto.randomUUID();
    saveSession("daymark-checkout-attempt", attempt);
    const payload = { ...fields, attempt_id: attempt, items: bag.map(({ id, quantity }) => ({ id, quantity })) };
    $("place-order").disabled = true;
    $("checkout-result").textContent = "Submitting your demo order…";
    try {
      const { data, message, status } = await request(`${store}/checkout`, key, { payload, checkout: true });
      if (!data) {
        if (status === 402 || status === 422) saveSession("daymark-checkout-attempt", null);
        $("checkout-result").textContent = message;
        return;
      }
      saveSession("daymark-confirmation", data);
      saveSession("daymark-checkout-attempt", null);
      saveSession("daymark-bag", []);
      location.replace("/demo/confirmation");
    } finally {
      $("place-order").disabled = false;
    }
  });
}

$("payment-method").addEventListener("change", () => {
  const delivery = $("payment-method").value === "cod";
  $("simulation-result").hidden = delivery;
  if (delivery) $("payment-result").value = "success";
});

const paymentLabels = {upi: "UPI simulation", card: "Card simulation", cod: "Cash on delivery simulation"};
function orderSummary(order) {
  const payment = order.payment_status === "due_on_delivery" ? "due on delivery (demo)" : "simulation approved";
  return `Order ${order.id} · ${currency.format(order.total)} · ${paymentLabels[order.payment_method]} · ${payment}`;
}

async function renderRecentOrders() {
  const { data, message } = await request(`${store}/orders`, key, { checkout: true });
  const records = data?.orders.map(orderSummary) || [];
  if (!records.length) records.push(message || "No demo orders in this session.");
  for (const summary of records) {
    const row = document.createElement("li");
    row.textContent = summary;
    $("recent-orders").append(row);
  }
}

$("category").addEventListener("change", () => searchCatalog($("query").value.trim()));

$("search").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!catalogButton.disabled) searchCatalog($("query").value.trim());
});

$("reset-search").addEventListener("click", () => {
  $("query").value = "";
  $("query").focus();
  searchCatalog("");
});

$("profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  $("customer").disabled = true;
  $("profile-result").textContent = "Loading profile…";
  $("profile-interests").textContent = "";
  const { data, message } = await request(`${store}/profiles/${encodeURIComponent($("customer").value)}`);
  $("profile-result").textContent = data ? `${data.name} · ${data.city}` : message;
  $("profile-interests").textContent = data ? data.interests.join(", ") : "";
  $("orders").replaceChildren();
  for (const order of data?.orders.length ? data.orders : [{status: data ? "No orders yet." : message}]) {
    const row = document.createElement("li");
    row.textContent = [order.reference, order.product, order.status].filter(Boolean).join(" · ");
    $("orders").append(row);
  }
  $("customer").disabled = false;
  button.disabled = false;
});

$("probe").addEventListener("click", async () => {
  $("probe").disabled = true;
  await request(`${store}/status`);
  $("probe").disabled = false;
});

const demoRoutes = ["catalog", "products/daypack", "profiles/maya", "status"];
let stopTest = false;

function testing(active) {
  $("burst").disabled = active;
  $("adaptive").disabled = active;
  $("isolate").disabled = active;
  $("recover").disabled = active;
  $("stop").disabled = !active;
}

$("stop").addEventListener("click", () => {
  stopTest = true;
  $("stop").disabled = true;
  $("burst-result").textContent = "Finishing requests already sent…";
});

async function sendDemo(count, routes) {
  const results = [];
  let sent = 0;
  async function send() {
    while (!stopTest && sent < count) {
      const route = routes[sent++ % routes.length];
      const result = await request(`${store}/${route}`);
      results.push(result);
      if (result.outcome === "blocked") return;
    }
  }
  await Promise.all(Array.from({ length: Math.min(6, count) }, send));
  return results;
}

function summarize(results) {
  const successful = results.filter(({ status }) => status >= 200 && status < 300).length;
  const limited = results.filter(({ outcome }) => outcome === "limited").length;
  const blocked = results.filter(({ outcome }) => outcome === "blocked").length;
  const other = results.length - successful - limited - blocked;
  return `${results.length} sent · ${successful} successful · ${limited} bucket limited · ${blocked} policy blocked · ${other} other`;
}

function describe(result) {
  const capacity = result.capacity ? ` · bucket capacity ${result.capacity}` : "";
  const balance = result.remaining == null ? "" : ` · ${result.remaining} remaining`;
  const spent = result.consumed == null ? "" : ` · ${result.consumed} spent`;
  return `${result.policy} · HTTP ${result.status} · ${outcomeLabels[result.outcome]}${capacity}${balance}${spent}`;
}

function showEvidence({data, ...result}) {
  evidence.push(result);
  saveSession("daymark-evidence", evidence.slice(-20));
  renderEvidence(result);
}

function renderEvidence(result) {
  const row = document.createElement("li");
  row.textContent = `${new Date(result.timestamp).toLocaleTimeString()} · ${describe(result)} · ${result.gateway || "gateway unknown"}${result.client ? " · " + result.client : ""}`;
  $("test-evidence").append(row);
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function drive(routes, matches) {
  for (let i = 0; i < 20 && !stopTest; i++) {
    const started = performance.now();
    const results = await sendDemo(24, routes);
    const observed = results.find(({ outcome }) => outcome === "blocked") || results.find(matches);
    if (observed || results.some(({ status }) => !status || status >= 500)) return observed;
    await delay(Math.max(0, 1000 - (performance.now() - started)));
  }
}

async function runAdaptiveTest() {
  for (let i = 0; i < 88 && !stopTest; i++) {
    const started = performance.now();
    $("burst-result").textContent = `Building a baseline with mixed browsing · ${Math.floor(i / 2)} of 44 seconds`;
    const result = await request(`${store}/${demoRoutes[i % demoRoutes.length]}`);
    if (result.outcome === "blocked") {
      showEvidence(result);
      return "This session is already blocked. Wait for recovery before running the full test.";
    }
    if (!result.status || result.status >= 500) return result.message;
    if (i === 0 && result.policy === "NORMAL") showEvidence(result);
    await delay(Math.max(0, 500 - (performance.now() - started)));
  }
  if (stopTest) return "Test stopped.";

  $("burst-result").textContent = "Checking one route repeatedly to observe monitoring…";
  for (let i = 0; i < 45 && !stopTest; i++) {
    const started = performance.now();
    const result = await request(`${store}/status`);
    if (!result.status || result.status >= 500) return result.message;
    if (result.policy === "MONITORED" || result.outcome === "blocked") {
      showEvidence(result);
      if (result.outcome === "blocked") return "Policy block confirmed.";
      break;
    }
    await delay(Math.max(0, 340 - (performance.now() - started)));
  }
  if (stopTest) return "Test stopped.";

  $("burst-result").textContent = "Sending mixed requests to observe adaptive throttling…";
  const throttle = await drive(demoRoutes, ({ policy, outcome }) => policy === "THROTTLED" && outcome === "limited");
  if (stopTest) return "Test stopped.";
  if (!throttle) return "The gateway did not return a THROTTLED rejection in this run.";
  showEvidence(throttle);
  if (throttle.outcome === "blocked") return "Policy block confirmed. Try opening a product with this session.";

  $("burst-result").textContent = "Sending concentrated requests to observe policy blocking…";
  const block = await drive(["status"], ({ outcome }) => outcome === "blocked");
  if (stopTest) return "Test stopped.";
  if (!block) return "The gateway throttled this session, but no policy block was observed in this run.";
  showEvidence(block);
  return "Policy block confirmed. Try opening a product with this session.";
}

async function runTest(run, clearEvidence = false) {
  stopTest = false;
  testing(true);
  if (clearEvidence) {
    evidence.length = 0;
    saveSession("daymark-evidence", evidence);
    $("test-evidence").replaceChildren();
  }
  try {
    $("burst-result").textContent = await run();
  } finally {
    testing(false);
  }
}

$("burst").addEventListener("click", () => runTest(async () => {
  $("burst-result").textContent = "Sending requests…";
  return summarize(await sendDemo(24, ["status"]));
}));
$("adaptive").addEventListener("click", () => runTest(runAdaptiveTest, true));

$("isolate").addEventListener("click", () => runTest(async () => {
  const result = await request(`${store}/status`, randomKey());
  if (!result.client) return result.message;
  const main = savedHistory.find((item) => item.client)?.client;
  return result.client === main ? "Both probes resolved to the same gateway identity."
    : `Independent client ${result.client} · ${describe(result)}`;
}));
$("recover").addEventListener("click", () => runTest(async () => {
  let previous;
  for (let i = 0; i < 50 && !stopTest; i++) {
    const result = await request(`${store}/status`);
    if (!result.policy) return result.message;
    if (result.policy !== previous) showEvidence(result);
    previous = result.policy;
    if (result.policy === "NORMAL" && result.status === 200) return "Access restored · HTTP 200.";
    $("burst-result").textContent = `Observing recovery · ${describe(result)}`;
    await delay(3000);
  }
  return stopTest ? "Test stopped." : "Recovery is still in progress.";
}));
$("export-history").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify({ recentRequests: savedHistory, walkthrough: evidence }, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "daymark-browser-requests.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
history.append(...savedHistory.map(historyRow));
for (const result of evidence) renderEvidence(result);
if (["home", "shop", "deals"].includes(page)) searchCatalog("");
if (page === "product") showProduct(decodeURIComponent(location.pathname.split("/")[3]));
if (page === "bag") renderBag();
if (page === "account") renderRecentOrders();
if (page === "checkout") prepareCheckout();
if (page === "confirmation") {
  const order = readSession("daymark-confirmation", null);
  $("confirmation-message").textContent = order ? orderSummary(order) : "No recent order confirmation in this tab.";
}

let liveLoading = false;
async function refreshLiveLimiter() {
  if (liveLoading || document.hidden) return;
  liveLoading = true;
  try {
    const response = await fetch(`${store}/limits/snapshot`, {
      headers: { "X-API-Key": key }, cache: "no-store", signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error("Snapshot unavailable");
    const data = await response.json();
    for (const field of ["policy", "capacity", "available", "refill", "token_cost"]) {
      $(`live-${field}`).textContent = data[field];
    }
    for (const [field, value] of Object.entries(data.counts)) $(`live-${field}`).textContent = value;
    $("live-note").textContent = `${data.client} · ${data.gateway} · ${new Date(data.timestamp).toLocaleTimeString()}` +
      (data.truncated || data.gaps ? " · Telemetry window is partial." : "");
  } catch {
    $("live-note").textContent = "Live snapshot unavailable. Any visible figures are from the previous update.";
  } finally {
    liveLoading = false;
  }
}

if (page === "security") {
  request(`${store}/status`);
  refreshLiveLimiter();
  setInterval(refreshLiveLimiter, 3000);
  document.addEventListener("visibilitychange", refreshLiveLimiter);
}
