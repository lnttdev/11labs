"use strict";

const ORIGIN_URL = "https://elevenlabs.io";
const APP_URL = "https://elevenlabs.io/app";
const SESSION_FORMAT = "elevenlabs-session-v1";

const el = {
  tabInfo: document.getElementById("tab-info"),
  wrongSite: document.getElementById("wrong-site"),
  controls: document.getElementById("controls"),
  status: document.getElementById("status"),
  fileInput: document.getElementById("file-input"),
  btnOpenSite: document.getElementById("btn-open-site"),
  btnExportFile: document.getElementById("btn-export-file"),
  btnExportCopy: document.getElementById("btn-export-copy"),
  btnImportFile: document.getElementById("btn-import-file"),
  btnImportPaste: document.getElementById("btn-import-paste"),
  btnDiag: document.getElementById("btn-diag"),
};

let activeTab = null;

function setStatus(message, level = "ok") {
  el.status.textContent = message;
  el.status.className = `status ${level}`;
}

function setBusy(busy) {
  for (const btn of [el.btnExportFile, el.btnExportCopy, el.btnImportFile, el.btnImportPaste, el.btnDiag]) {
    btn.disabled = busy;
  }
}

function isElevenLabsUrl(url) {
  try {
    const parsed = new URL(url || "");
    return parsed.protocol === "https:" && parsed.hostname === "elevenlabs.io";
  } catch {
    return false;
  }
}

function isElevenLabsDomain(domain) {
  const clean = String(domain || "").trim().replace(/^\./, "").toLowerCase();
  return clean === "elevenlabs.io" || clean.endsWith(".elevenlabs.io");
}

function extractEmail(firebaseRecords, declaredEmail) {
  for (const rec of firebaseRecords || []) {
    const val = rec && rec.value;
    if (!val || typeof val !== "object") continue;
    if (typeof val.email === "string" && val.email.trim()) return val.email.trim();
    if (Array.isArray(val.providerData)) {
      for (const p of val.providerData) {
        if (p && typeof p.email === "string" && p.email.trim()) return p.email.trim();
      }
    }
  }
  return typeof declaredEmail === "string" ? declaredEmail.trim() : "";
}

function hasFirebaseAuth(records) {
  return (records || []).some((r) => {
    if (!r || typeof r !== "object" || typeof r.fbase_key !== "string" || !r.value || typeof r.value !== "object") {
      return false;
    }
    const sts = r.value.stsTokenManager;
    return Boolean((sts && (sts.refreshToken || sts.accessToken)) || (r.value.uid && r.value.apiKey));
  });
}

function mergeFirebaseRecords(idbRecords, lsEntries) {
  const byKey = new Map();
  for (const r of idbRecords || []) {
    if (r && typeof r === "object" && typeof r.fbase_key === "string" && r.fbase_key) {
      byKey.set(r.fbase_key, r);
    }
  }
  for (const [k, rawVal] of Object.entries(lsEntries || {})) {
    if (!k.startsWith("firebase:authUser:") || byKey.has(k)) continue;
    try {
      const parsed = JSON.parse(String(rawVal));
      if (parsed && typeof parsed === "object") {
        byKey.set(k, { fbase_key: k, value: parsed });
      }
    } catch {
      // Bỏ qua giá trị không phải JSON.
    }
  }
  return Array.from(byKey.values());
}

async function copyTextReliable(text) {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch {
    // Fallback khi popup bị mất focus sau lệnh async.
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  const ok = document.execCommand("copy");
  ta.remove();
  if (!ok) throw new Error("Trình duyệt không cho ghi Clipboard — hãy dùng nút 'Tải file JSON'.");
}

function safeFilename(email) {
  const clean = (email || "account").replace(/[^a-zA-Z0-9._@-]+/g, "_").replace(/^_+|_+$/g, "") || "account";
  return `elevenlabs-session-${clean}.json`;
}

// Chạy trong MAIN world của tab https://elevenlabs.io (không tham chiếu biến ngoài).
async function readStorageInPage() {
  const local_storage = {};
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k === null) continue;
    const v = localStorage.getItem(k);
    if (v === null) continue;
    // Luôn giữ toàn bộ key firebase:*; bỏ qua rác PostHog (ph_*) phình hàng trăm KB.
    if (k.startsWith("firebase:") || (!k.startsWith("ph_") && v.length <= 32768)) {
      local_storage[k] = v;
    }
  }
  const firebase_local_storage = await new Promise((resolve, reject) => {
    const req = indexedDB.open("firebaseLocalStorageDb");
    req.onerror = () => reject(req.error || new Error("Không mở được firebaseLocalStorageDb"));
    req.onsuccess = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains("firebaseLocalStorage")) {
        db.close();
        resolve([]);
        return;
      }
      const tx = db.transaction("firebaseLocalStorage", "readonly");
      const getAll = tx.objectStore("firebaseLocalStorage").getAll();
      getAll.onsuccess = () => {
        const result = getAll.result || [];
        db.close();
        resolve(result);
      };
      getAll.onerror = () => {
        db.close();
        reject(getAll.error || new Error("Lỗi đọc firebaseLocalStorage"));
      };
    };
  });
  return { firebase_local_storage, local_storage };
}

// Chạy trong MAIN world của tab https://elevenlabs.io (không tham chiếu biến ngoài).
async function writeStorageInPage(records, lsEntries) {
  const mergedLs = { ...(lsEntries || {}) };
  for (const rec of records || []) {
    if (
      rec &&
      typeof rec.fbase_key === "string" &&
      rec.fbase_key.startsWith("firebase:") &&
      rec.value &&
      typeof rec.value === "object" &&
      !(rec.fbase_key in mergedLs)
    ) {
      mergedLs[rec.fbase_key] = JSON.stringify(rec.value);
    }
  }
  try {
    localStorage.clear();
    for (const [k, v] of Object.entries(mergedLs)) {
      localStorage.setItem(k, String(v));
    }
  } catch {
    // Bỏ qua lỗi quota localStorage nếu có.
  }
  const openWritable = () =>
    new Promise((resolve, reject) => {
      const req = indexedDB.open("firebaseLocalStorageDb");
      req.onerror = () => reject(req.error || new Error("Không mở được firebaseLocalStorageDb"));
      req.onsuccess = () => {
        const db = req.result;
        if (db.objectStoreNames.contains("firebaseLocalStorage")) {
          resolve(db);
          return;
        }
        const nextVersion = db.version + 1;
        db.close();
        const req2 = indexedDB.open("firebaseLocalStorageDb", nextVersion);
        req2.onupgradeneeded = () => {
          const db2 = req2.result;
          if (!db2.objectStoreNames.contains("firebaseLocalStorage")) {
            db2.createObjectStore("firebaseLocalStorage", { keyPath: "fbase_key" });
          }
        };
        req2.onerror = () => reject(req2.error || new Error("Lỗi nâng cấp firebaseLocalStorageDb"));
        req2.onsuccess = () => resolve(req2.result);
      };
    });
  const db = await openWritable();
  await new Promise((resolve, reject) => {
    const tx = db.transaction("firebaseLocalStorage", "readwrite");
    const store = tx.objectStore("firebaseLocalStorage");
    store.clear();
    for (const rec of records || []) store.put(rec);
    tx.oncomplete = () => {
      db.close();
      resolve();
    };
    tx.onerror = () => {
      db.close();
      reject(tx.error || new Error("Lỗi ghi firebaseLocalStorage"));
    };
    tx.onabort = () => {
      db.close();
      reject(tx.error || new Error("Transaction bị hủy"));
    };
  });
  return { count: (records || []).length };
}

async function buildExportPayload() {
  const cookiesRaw = await chrome.cookies.getAll({ domain: "elevenlabs.io" });
  const cookies = cookiesRaw.map((c) => {
    const entry = {
      domain: c.domain,
      hostOnly: Boolean(c.hostOnly),
      httpOnly: Boolean(c.httpOnly),
      name: c.name,
      path: c.path || "/",
      sameSite: c.sameSite || "unspecified",
      secure: Boolean(c.secure),
      session: Boolean(c.session),
      value: c.value,
    };
    if (!c.session && typeof c.expirationDate === "number") {
      entry.expirationDate = c.expirationDate;
    }
    return entry;
  });

  const [execResult] = await chrome.scripting.executeScript({
    target: { tabId: activeTab.id },
    world: "MAIN",
    func: readStorageInPage,
  });
  const storage = (execResult && execResult.result) || { firebase_local_storage: [], local_storage: {} };
  const ls = storage.local_storage || {};
  const fb = mergeFirebaseRecords(storage.firebase_local_storage, ls);
  if (!hasFirebaseAuth(fb)) {
    throw new Error(
      "Tab hiện tại chưa đăng nhập ElevenLabs (không thấy phiên trong localStorage hay firebaseLocalStorageDb)."
    );
  }
  const email = extractEmail(fb, "");
  return {
    format: SESSION_FORMAT,
    version: 1,
    url: ORIGIN_URL,
    exported_at: new Date().toISOString(),
    email,
    cookies,
    firebase_local_storage: fb,
    local_storage: ls,
  };
}

async function handleExport(toClipboard) {
  setBusy(true);
  try {
    const payload = await buildExportPayload();
    const text = JSON.stringify(payload, null, 2) + "\n";
    const label = payload.email || "chưa rõ email";
    if (toClipboard) {
      await copyTextReliable(text);
      setStatus(
        `Đã copy phiên ${label} vào Clipboard (${payload.firebase_local_storage.length} Firebase, ${payload.cookies.length} cookie).`,
        "ok"
      );
      return;
    }
    const blobUrl = URL.createObjectURL(new Blob([text], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = safeFilename(payload.email);
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
    setStatus(
      `Đã tải ${safeFilename(payload.email)} (${payload.firebase_local_storage.length} Firebase, ${payload.cookies.length} cookie).`,
      "ok"
    );
  } catch (err) {
    setStatus(err.message || String(err), "err");
  } finally {
    setBusy(false);
  }
}

function parseImportText(raw) {
  const cleaned = String(raw || "").replace(/^\uFEFF/, "").trim();
  if (!cleaned) throw new Error("Nội dung JSON trống.");
  let data;
  try {
    data = JSON.parse(cleaned);
  } catch (err) {
    throw new Error(`JSON không hợp lệ: ${err.message}`);
  }
  const obj =
    data && typeof data === "object" && !Array.isArray(data) && Array.isArray(data.sessions)
      ? data.sessions[0]
      : Array.isArray(data) && data[0] && (data[0].firebase_local_storage || data[0].firebaseLocalStorage)
        ? data[0]
        : data;
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
    throw new Error(
      "File chỉ là mảng cookie thuần (thiếu Firebase IndexedDB). Không đủ để đăng nhập ElevenLabs."
    );
  }
  const local_storage = obj.local_storage || obj.localStorage || {};
  const fb = mergeFirebaseRecords(obj.firebase_local_storage || obj.firebaseLocalStorage || [], local_storage);
  if (!hasFirebaseAuth(fb)) {
    throw new Error(
      "File thiếu dữ liệu phiên Firebase (firebase_local_storage / localStorage). Cookie thuần không thể đăng nhập ElevenLabs."
    );
  }
  const cookies = Array.isArray(obj.cookies) ? obj.cookies.filter((c) => c && isElevenLabsDomain(c.domain)) : [];
  return {
    email: extractEmail(fb, obj.email),
    cookies,
    firebase_local_storage: fb,
    local_storage,
  };
}

async function handleImportText(raw) {
  setBusy(true);
  try {
    const bundle = parseImportText(raw);
    const existing = await chrome.cookies.getAll({ domain: "elevenlabs.io" });
    for (const c of existing) {
      const protocol = c.secure ? "https" : "http";
      const url = `${protocol}://${c.domain.replace(/^\./, "")}${c.path || "/"}`;
      try {
        await chrome.cookies.remove({ url, name: c.name, storeId: c.storeId });
      } catch {
        // Bỏ qua cookie không xóa được.
      }
    }

    let cookiesSet = 0;
    for (const item of bundle.cookies) {
      const rawDomain = String(item.domain || "elevenlabs.io").trim();
      const host = rawDomain.replace(/^\./, "");
      const path = String(item.path || "/").startsWith("/") ? String(item.path || "/") : `/${item.path}`;
      const sameSite = String(item.sameSite || "unspecified").toLowerCase();
      let secure = Boolean(item.secure);
      if (sameSite === "no_restriction" || sameSite === "none") secure = true;
      let hostOnly = typeof item.hostOnly === "boolean" ? item.hostOnly : !rawDomain.startsWith(".");
      let finalPath = path;
      if (String(item.name).startsWith("__Host-")) {
        hostOnly = true;
        secure = true;
        finalPath = "/";
      } else if (String(item.name).startsWith("__Secure-")) {
        secure = true;
      }
      const details = {
        url: `https://${host}${finalPath}`,
        name: String(item.name),
        value: String(item.value ?? ""),
        path: finalPath,
        secure,
        httpOnly: Boolean(item.httpOnly),
      };
      if (!hostOnly) {
        details.domain = rawDomain.startsWith(".") ? rawDomain : `.${rawDomain}`;
      }
      if (["no_restriction", "lax", "strict", "unspecified"].includes(sameSite)) {
        details.sameSite = sameSite;
      } else if (sameSite === "none") {
        details.sameSite = "no_restriction";
      }
      const exp = item.expirationDate ?? item.expires;
      if (!item.session && typeof exp === "number" && exp > 0) {
        details.expirationDate = exp;
      }
      try {
        await chrome.cookies.set(details);
        cookiesSet++;
      } catch {
        // Một số cookie hết hạn hoặc bị hạn chế trình duyệt có thể bỏ qua.
      }
    }

    await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      world: "MAIN",
      func: writeStorageInPage,
      args: [bundle.firebase_local_storage, bundle.local_storage],
    });

    await chrome.tabs.update(activeTab.id, { url: APP_URL });
    setStatus(
      `Đã nhập phiên ${bundle.email || "(chưa rõ email)"} (${bundle.firebase_local_storage.length} Firebase, ${cookiesSet} cookie). Đang mở ElevenLabs…`,
      "ok"
    );
  } catch (err) {
    setStatus(err.message || String(err), "err");
  } finally {
    setBusy(false);
  }
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  activeTab = tab || null;
  if (activeTab && isElevenLabsUrl(activeTab.url)) {
    el.tabInfo.textContent = `Đang ở ${new URL(activeTab.url).pathname}`;
    el.controls.classList.remove("hidden");
  } else {
    el.tabInfo.textContent = "Tab hiện tại không phải elevenlabs.io";
    el.wrongSite.classList.remove("hidden");
  }
}

el.btnOpenSite.addEventListener("click", async () => {
  if (activeTab && activeTab.id) {
    await chrome.tabs.update(activeTab.id, { url: APP_URL });
  } else {
    await chrome.tabs.create({ url: APP_URL });
  }
  window.close();
});

el.btnExportFile.addEventListener("click", () => handleExport(false));
el.btnExportCopy.addEventListener("click", () => handleExport(true));
el.btnImportFile.addEventListener("click", () => el.fileInput.click());
el.fileInput.addEventListener("change", async () => {
  const file = el.fileInput.files && el.fileInput.files[0];
  el.fileInput.value = "";
  if (!file) return;
  const text = await file.text();
  await handleImportText(text);
});
// Chạy trong MAIN world: chỉ thu thập tên DB/store/key/trường (KHÔNG lấy giá trị token/bí mật).
async function diagnoseStorageInPage() {
  const summarizeKey = (k) => {
    const s = String(k ?? "");
    return s.length > 36 ? `${s.slice(0, 24)}…(len=${s.length})` : s;
  };
  const dbsMeta = indexedDB.databases ? await indexedDB.databases() : [{ name: "firebaseLocalStorageDb", version: null }];
  const idb = [];
  for (const meta of dbsMeta) {
    if (!meta || !meta.name) continue;
    try {
      const info = await new Promise((resolve, reject) => {
        const req = indexedDB.open(meta.name);
        req.onerror = () => reject(req.error || new Error("open failed"));
        req.onsuccess = async () => {
          const db = req.result;
          const stores = [];
          try {
            for (const storeName of Array.from(db.objectStoreNames)) {
              const storeInfo = await new Promise((res2, rej2) => {
                const tx = db.transaction(storeName, "readonly");
                const store = tx.objectStore(storeName);
                const entries = [];
                const curReq = store.openCursor();
                curReq.onerror = () => rej2(curReq.error);
                curReq.onsuccess = () => {
                  const cur = curReq.result;
                  if (!cur || entries.length >= 10) {
                    res2({ name: storeName, keyPath: store.keyPath, sampleCount: entries.length, samples: entries });
                    return;
                  }
                  const v = cur.value;
                  const valKeys = v && typeof v === "object" ? Object.keys(v).slice(0, 20) : [];
                  const nestedValKeys =
                    v && typeof v === "object" && v.value && typeof v.value === "object"
                      ? Object.keys(v.value).slice(0, 20)
                      : typeof (v && v.value);
                  entries.push({
                    key: summarizeKey(cur.key),
                    valType: typeof v,
                    valKeys,
                    nestedValKeys,
                  });
                  cur.continue();
                };
              });
              stores.push(storeInfo);
            }
          } finally {
            db.close();
          }
          resolve({ name: meta.name, version: db.version, stores });
        };
      });
      idb.push(info);
    } catch (e) {
      idb.push({ name: meta.name, error: String(e) });
    }
  }
  const ls = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k !== null) ls.push(`${summarizeKey(k)} (len=${(localStorage.getItem(k) || "").length})`);
  }
  const ss = [];
  for (let i = 0; i < sessionStorage.length; i++) {
    const k = sessionStorage.key(i);
    if (k !== null) ss.push(`${summarizeKey(k)} (len=${(sessionStorage.getItem(k) || "").length})`);
  }
  return { origin: location.origin, path: location.pathname, idb, ls, ss };
}

async function handleDiagnose() {
  setBusy(true);
  try {
    const cookiesRaw = await chrome.cookies.getAll({ domain: "elevenlabs.io" });
    const cookies = cookiesRaw.map((c) => ({
      domain: c.domain,
      name: c.name,
      httpOnly: c.httpOnly,
      secure: c.secure,
      session: c.session,
      valLen: (c.value || "").length,
    }));
    const [execResult] = await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      world: "MAIN",
      func: diagnoseStorageInPage,
    });
    const report = {
      incognito: Boolean(activeTab.incognito),
      cookieCount: cookies.length,
      httpOnlyCookies: cookies.filter((c) => c.httpOnly),
      otherDomains: [...new Set(cookies.map((c) => c.domain))],
      storage: (execResult && execResult.result) || { error: "executeScript returned empty" },
    };
    const text = JSON.stringify(report, null, 2);
    try {
      await navigator.clipboard.writeText(text);
      setStatus(`Đã copy báo cáo chẩn đoán (không chứa token) vào Clipboard!\n\n${text}`, "warn");
    } catch {
      setStatus(text, "warn");
    }
  } catch (err) {
    setStatus(`Lỗi chẩn đoán: ${err.message || err}`, "err");
  } finally {
    setBusy(false);
  }
}

el.btnImportPaste.addEventListener("click", async () => {
  try {
    const text = await navigator.clipboard.readText();
    await handleImportText(text);
  } catch (err) {
    setStatus(`Không đọc được Clipboard: ${err.message || err}`, "err");
  }
});
el.btnDiag.addEventListener("click", () => handleDiagnose());

init();
