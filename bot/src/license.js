/**
 * KerneLab Pro Ed25519 offline licensing backend and Telegram Admin commands.
 *
 * Wire protocol (must match kernelab rust-core/src/license.rs byte-for-byte):
 *   Token:   KLAB1.<base64url_no_pad(payload_utf8)>.<base64url_no_pad(sig_64bytes)>
 *   Payload: v1|<license_key>|<tier>|<device_hash>|<issued_at_unix_sec>|<expires_at_unix_sec>|<max_devices>
 *   Sig:     raw 64-byte Ed25519 signature over UTF-8 bytes of payload_utf8
 *
 * Storage:
 *   1. Cloudflare KV binding `env.KERNELAB_LICENSES` when bound.
 *   2. Automatic fallback to GitHub Draft Release JSON asset (`kernelab-pro-licenses` / `licenses.json`)
 *      in `env.KERNELAB_LICENSE_REPO || env.TELEGRAM_REPO || "tekocheng/telegram-artifact"` using `env.GH_TOKEN`.
 */

import {
  DEFAULT_TELEGRAM_REPO,
  EMOJI_STRIP_RE,
  LICENSE_STATE_TAG,
  USER_AGENT,
  escapeHtml,
  ghFetch,
  sanitizeError,
} from "./core.js";

export const DEFAULT_LICENSE_REPO = DEFAULT_TELEGRAM_REPO;
export const DEFAULT_CONTACT_LABEL = "617373686f6c65";
export const DEFAULT_PURCHASE_URL = "https://github.com/tekocheng/kernelab-releases";
export const DEFAULT_MAX_DEVICES = 2;
export const MAX_ALLOWED_DEVICES = 20;
export const LICENSE_ASSET_NAME = "licenses.json";
export const LICENSE_TOKEN_PREFIX = "KLAB1";
export const LICENSE_PAYLOAD_VERSION = "v1";

const KV_KEY_PREFIX = "lic:";
const KV_INDEX_KEY = "lic_index";
const KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; // 32 chars (power of 2 -> zero modulo bias)
const LICENSE_KEY_RE = /^KLAB-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$/;
const DEVICE_HASH_RE = /^[0-9a-f]{64}$/;
const HEX_64_RE = /^[0-9a-fA-F]{64}$/;
const ED25519_PKCS8_PREFIX = new Uint8Array([
  0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06,
  0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20,
]);

const MAX_TELEGRAM_TEXT_CHARS = 3900;
const MAX_LICENSE_API_BODY_BYTES = 16 * 1024;
const BASE64URL_NO_PAD_RE = /^[A-Za-z0-9_-]+$/;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

export const LICENSE_COMMANDS = new Set([
  "genkey",
  "signkey",
  "keyinfo",
  "resetkey",
  "revokekey",
  "listkeys",
]);

function safeString(value) {
  return typeof value === "string" ? value : "";
}

export function licenseRepoFromEnv(env) {
  const override = env && env.KERNELAB_LICENSE_REPO;
  const fallback = env && env.TELEGRAM_REPO;
  let raw = String(override || fallback || DEFAULT_LICENSE_REPO).trim();
  if (!raw) return DEFAULT_LICENSE_REPO;
  raw = raw
    .replace(/^https?:\/\/(?:www\.)?github\.com\//i, "")
    .replace(/^\/+|\/+$/g, "")
    .replace(/\.git$/i, "");
  if (!/^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(raw)) {
    throw new Error(`Invalid KERNELAB_LICENSE_REPO ('${raw}'); use owner/repo format.`);
  }
  return raw;
}

export function normalizeLicenseKey(raw) {
  if (typeof raw !== "string") return "";
  const s = raw.trim().toUpperCase();
  return LICENSE_KEY_RE.test(s) ? s : "";
}

export function normalizeDeviceHash(raw) {
  if (typeof raw !== "string") return "";
  const s = raw.trim().toLowerCase();
  return DEVICE_HASH_RE.test(s) ? s : "";
}

export function maskLicenseKey(key) {
  const clean = normalizeLicenseKey(key);
  if (!clean) return "KLAB-****";
  return `KLAB-****-****-****-${clean.slice(-4)}`;
}

export function generateLicenseKey() {
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  let chars = "";
  for (let i = 0; i < 16; i += 1) {
    chars += KEY_ALPHABET[bytes[i] & 31];
  }
  return `KLAB-${chars.slice(0, 4)}-${chars.slice(4, 8)}-${chars.slice(8, 12)}-${chars.slice(12, 16)}`;
}

export function sanitizeLicenseNote(raw, maxLen = 120) {
  const s = typeof raw === "string" ? raw : typeof raw === "number" ? String(raw) : "";
  return s
    .replace(EMOJI_STRIP_RE, "")
    .replace(/[\r\n\t]+/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim()
    .slice(0, maxLen);
}

export function base64UrlEncode(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = "";
  for (let i = 0; i < arr.length; i += 1) {
    bin += String.fromCharCode(arr[i]);
  }
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function decodeBase64UrlNoPadToBytes(input) {
  if (typeof input !== "string" || !input || input.length % 4 === 1 || !BASE64URL_NO_PAD_RE.test(input)) {
    return null;
  }
  const std = input.replace(/-/g, "+").replace(/_/g, "/");
  const pad = std.length % 4 === 0 ? "" : "=".repeat(4 - (std.length % 4));
  try {
    const bin = atob(std + pad);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) {
      out[i] = bin.charCodeAt(i);
    }
    return out;
  } catch {
    return null;
  }
}

export function extractLicenseKeyFromToken(rawToken) {
  if (typeof rawToken !== "string") return "";
  const trimmed = rawToken.trim();
  if (!trimmed || trimmed.length > 4096) return "";
  const parts = trimmed.split(".");
  if (parts.length !== 3 || parts[0] !== LICENSE_TOKEN_PREFIX) return "";
  if (!BASE64URL_NO_PAD_RE.test(parts[2])) return "";
  const payloadBytes = decodeBase64UrlNoPadToBytes(parts[1]);
  if (!payloadBytes) return "";
  let payloadStr;
  try {
    payloadStr = new TextDecoder("utf-8", { fatal: true }).decode(payloadBytes);
  } catch {
    return "";
  }
  const fields = payloadStr.split("|");
  if (fields.length !== 7 || fields[0] !== LICENSE_PAYLOAD_VERSION) return "";
  return normalizeLicenseKey(fields[1]);
}

function hexToBytes(hex) {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i += 1) {
    out[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

function decodeBase64ToBytes(input) {
  const clean = String(input || "")
    .replace(/-----BEGIN [A-Z0-9 ]+-----/g, "")
    .replace(/-----END [A-Z0-9 ]+-----/g, "")
    .replace(/\s+/g, "")
    .replace(/-/g, "+")
    .replace(/_/g, "/");
  if (!clean || clean.length % 4 === 1 || !/^[A-Za-z0-9+/=]+$/.test(clean)) {
    throw new Error("Invalid LICENSE_ED25519_PRIVATE_KEY encoding.");
  }
  const pad = clean.length % 4 === 0 ? "" : "=".repeat(4 - (clean.length % 4));
  const bin = atob(clean + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function wrapRawSeedToPkcs8(seedBytes) {
  const pkcs8 = new Uint8Array(ED25519_PKCS8_PREFIX.length + seedBytes.length);
  pkcs8.set(ED25519_PKCS8_PREFIX, 0);
  pkcs8.set(seedBytes, ED25519_PKCS8_PREFIX.length);
  return pkcs8;
}

function hasEd25519Pkcs8Prefix(bytes) {
  if (!bytes || bytes.length !== 48) return false;
  for (let i = 0; i < ED25519_PKCS8_PREFIX.length; i += 1) {
    if (bytes[i] !== ED25519_PKCS8_PREFIX[i]) return false;
  }
  return true;
}

export function parseEd25519PrivateKeyToPkcs8(rawSecret) {
  const trimmed = typeof rawSecret === "string" ? rawSecret.trim() : "";
  if (!trimmed) {
    throw new Error("LICENSE_ED25519_PRIVATE_KEY is not configured.");
  }
  if (HEX_64_RE.test(trimmed)) {
    return wrapRawSeedToPkcs8(hexToBytes(trimmed));
  }
  const decoded = decodeBase64ToBytes(trimmed);
  if (decoded.length === 48) {
    if (!hasEd25519Pkcs8Prefix(decoded)) {
      throw new Error("Invalid LICENSE_ED25519_PRIVATE_KEY PKCS#8 header.");
    }
    return decoded;
  }
  if (decoded.length === 32) {
    return wrapRawSeedToPkcs8(decoded);
  }
  throw new Error("Invalid LICENSE_ED25519_PRIVATE_KEY length; expected 48-byte PKCS#8 DER base64 or 64-char hex seed.");
}

async function importEd25519SigningKey(env) {
  const pkcs8 = parseEd25519PrivateKeyToPkcs8(env && env.LICENSE_ED25519_PRIVATE_KEY);
  return globalThis.crypto.subtle.importKey(
    "pkcs8",
    pkcs8,
    { name: "Ed25519" },
    false,
    ["sign"]
  );
}

export function buildCanonicalPayload({
  licenseKey,
  tier = "pro",
  deviceHash,
  issuedAt,
  expiresAt = 0,
  maxDevices = DEFAULT_MAX_DEVICES,
}) {
  const cleanKey = normalizeLicenseKey(licenseKey);
  if (!cleanKey) throw new Error("Invalid license_key for payload.");
  const cleanTier = String(tier || "pro").trim().toLowerCase();
  if (!/^[a-z0-9_-]{1,16}$/.test(cleanTier)) throw new Error("Invalid tier for payload.");
  const cleanHash = normalizeDeviceHash(deviceHash);
  if (!cleanHash) throw new Error("Invalid device_hash for payload.");
  const issued = Number.isInteger(issuedAt) && issuedAt > 0 ? issuedAt : Math.floor(Date.now() / 1000);
  const expires = Number.isInteger(expiresAt) && expiresAt >= 0 ? expiresAt : 0;
  const maxDev = Number.isInteger(maxDevices) && maxDevices >= 1 ? maxDevices : DEFAULT_MAX_DEVICES;
  return `${LICENSE_PAYLOAD_VERSION}|${cleanKey}|${cleanTier}|${cleanHash}|${issued}|${expires}|${maxDev}`;
}

export async function signLicenseToken(env, fields, preloadedKey = null) {
  const key = preloadedKey || (await importEd25519SigningKey(env));
  const payloadUtf8 = buildCanonicalPayload(fields);
  const payloadBytes = new TextEncoder().encode(payloadUtf8);
  const sigBuf = await globalThis.crypto.subtle.sign("Ed25519", key, payloadBytes);
  const sigBytes = new Uint8Array(sigBuf);
  if (sigBytes.length !== 64) {
    throw new Error(`Unexpected Ed25519 signature length: ${sigBytes.length}`);
  }
  const token = `${LICENSE_TOKEN_PREFIX}.${base64UrlEncode(payloadBytes)}.${base64UrlEncode(sigBytes)}`;
  return { token, payload: payloadUtf8 };
}

export function getLicenseConfig(env) {
  const contactLabel =
    String((env && env.PRO_CONTACT_LABEL) || DEFAULT_CONTACT_LABEL).trim() || DEFAULT_CONTACT_LABEL;
  const purchaseUrl =
    String((env && env.PRO_PURCHASE_URL) || DEFAULT_PURCHASE_URL).trim() || DEFAULT_PURCHASE_URL;
  const priceHint = String((env && env.PRO_PRICE_HINT) || "").trim();
  return {
    ok: true,
    contact_label: contactLabel,
    purchase_url: purchaseUrl,
    price_hint: priceHint,
    max_devices_default: DEFAULT_MAX_DEVICES,
  };
}

export function hasKvBinding(env) {
  return Boolean(
    env &&
      env.KERNELAB_LICENSES &&
      typeof env.KERNELAB_LICENSES.get === "function" &&
      typeof env.KERNELAB_LICENSES.put === "function"
  );
}

export function storageBackendLabel(env) {
  return hasKvBinding(env) ? "Cloudflare KV" : `GitHub Draft (${licenseRepoFromEnv(env)})`;
}

function normalizeLicenseRecord(raw, fallbackKey = "") {
  if (!raw || typeof raw !== "object") return null;
  const key = normalizeLicenseKey(raw.key || fallbackKey);
  if (!key) return null;
  const seen = new Set();
  const devices = [];
  if (Array.isArray(raw.devices)) {
    for (const d of raw.devices) {
      const h = normalizeDeviceHash(d);
      if (h && !seen.has(h)) {
        seen.add(h);
        devices.push(h);
      }
    }
  }
  const maxDevicesRaw = Number(raw.max_devices);
  const maxDevices =
    Number.isInteger(maxDevicesRaw) && maxDevicesRaw >= 1 && maxDevicesRaw <= MAX_ALLOWED_DEVICES
      ? maxDevicesRaw
      : DEFAULT_MAX_DEVICES;
  const createdAt = Number.isInteger(Number(raw.created_at)) && Number(raw.created_at) >= 0 ? Number(raw.created_at) : 0;
  const updatedAt = Number.isInteger(Number(raw.updated_at)) && Number(raw.updated_at) >= 0 ? Number(raw.updated_at) : createdAt;
  const expiresAt = Number.isInteger(Number(raw.expires_at)) && Number(raw.expires_at) >= 0 ? Number(raw.expires_at) : 0;
  const revokedAt = Number.isInteger(Number(raw.revoked_at)) && Number(raw.revoked_at) >= 0 ? Number(raw.revoked_at) : 0;
  const lastActivatedAt =
    Number.isInteger(Number(raw.last_activated_at)) && Number(raw.last_activated_at) >= 0
      ? Number(raw.last_activated_at)
      : 0;
  return {
    key,
    tier: String(raw.tier || "pro").trim().toLowerCase() || "pro",
    note: sanitizeLicenseNote(raw.note || "", 120),
    max_devices: maxDevices,
    devices,
    created_at: createdAt,
    updated_at: updatedAt,
    expires_at: expiresAt,
    revoked: Boolean(raw.revoked),
    revoked_at: revokedAt,
    revoked_reason: sanitizeLicenseNote(raw.revoked_reason || "", 160),
    last_app_version: sanitizeLicenseNote(raw.last_app_version || "", 48),
    last_activated_at: lastActivatedAt,
  };
}

// --- Cloudflare KV storage backend ---

async function kvGetKey(kv, key) {
  const raw = await kv.get(`${KV_KEY_PREFIX}${key}`);
  if (!raw) return null;
  const parsed = typeof raw === "string" ? JSON.parse(raw) : raw;
  return normalizeLicenseRecord(parsed, key);
}

async function kvPutKey(kv, record) {
  const metadata = {
    key: record.key,
    tier: record.tier,
    note: record.note,
    max_devices: record.max_devices,
    bound_devices: Array.isArray(record.devices) ? record.devices.length : 0,
    created_at: record.created_at,
    updated_at: record.updated_at,
    expires_at: record.expires_at,
    revoked: record.revoked,
  };
  await kv.put(`${KV_KEY_PREFIX}${record.key}`, JSON.stringify(record), { metadata });
  if (typeof kv.list !== "function") {
    let idx = [];
    try {
      const rawIdx = await kv.get(KV_INDEX_KEY);
      if (rawIdx) {
        const parsed = typeof rawIdx === "string" ? JSON.parse(rawIdx) : rawIdx;
        if (Array.isArray(parsed)) idx = parsed;
      }
    } catch {
      idx = [];
    }
    if (!idx.includes(record.key)) {
      idx.push(record.key);
      await kv.put(KV_INDEX_KEY, JSON.stringify(idx));
    }
  }
}

async function kvListKeys(kv) {
  const records = [];
  const legacyNames = [];
  if (typeof kv.list === "function") {
    let cursor;
    for (let page = 0; page < 20; page += 1) {
      const res = await kv.list({ prefix: KV_KEY_PREFIX, ...(cursor ? { cursor } : {}) });
      const items = res && Array.isArray(res.keys) ? res.keys : [];
      for (const item of items) {
        if (!item || typeof item.name !== "string" || !item.name.startsWith(KV_KEY_PREFIX)) continue;
        const key = item.name.slice(KV_KEY_PREFIX.length);
        const meta = item.metadata;
        if (meta && typeof meta === "object" && meta.key === key) {
          const boundCount = Number.isInteger(Number(meta.bound_devices)) && Number(meta.bound_devices) >= 0
            ? Number(meta.bound_devices)
            : 0;
          const rec = normalizeLicenseRecord(
            {
              ...meta,
              devices: boundCount > 0 ? Array.from({ length: boundCount }, (_, i) => String(i).padStart(64, "0")) : [],
            },
            key
          );
          if (rec) {
            records.push(rec);
            continue;
          }
        }
        legacyNames.push(key);
      }
      if (!res || res.list_complete || !res.cursor) break;
      cursor = res.cursor;
    }
  } else {
    const rawIdx = await kv.get(KV_INDEX_KEY);
    if (rawIdx) {
      const parsed = typeof rawIdx === "string" ? JSON.parse(rawIdx) : rawIdx;
      if (Array.isArray(parsed)) {
        for (const k of parsed) {
          const clean = normalizeLicenseKey(k);
          if (clean) legacyNames.push(clean);
        }
      }
    }
  }

  for (let i = 0; i < legacyNames.length; i += 25) {
    const chunk = legacyNames.slice(i, i + 25);
    const loaded = await Promise.all(chunk.map((k) => kvGetKey(kv, k)));
    for (const rec of loaded) {
      if (rec) records.push(rec);
    }
  }
  records.sort((a, b) => (b.created_at - a.created_at) || a.key.localeCompare(b.key));
  return records;
}

// --- GitHub Draft Release JSON asset fallback storage ---

function isSafeHttpsRedirectUrl(rawUrl) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") return false;
  if (parsed.username || parsed.password) return false;
  const host = parsed.hostname.toLowerCase();
  if (
    !host ||
    host === "localhost" ||
    host.endsWith(".local") ||
    host === "0.0.0.0" ||
    host.startsWith("127.") ||
    host.startsWith("10.") ||
    host.startsWith("169.254.") ||
    /^192\.168\./.test(host) ||
    /^172\.(?:1[6-9]|2\d|3[0-1])\./.test(host) ||
    host === "[::1]" ||
    host.startsWith("[fe80:") ||
    host.startsWith("[fc") ||
    host.startsWith("[fd")
  ) {
    return false;
  }
  return true;
}

async function ghFindLicenseRelease(env, repo) {
  for (let page = 1; page <= 10; page += 1) {
    const res = await ghFetch(env, `/repos/${repo}/releases?per_page=100&page=${page}`);
    if (!res.ok) {
      throw new Error(`GitHub license store read failed (HTTP ${res.status}).`);
    }
    const list = await res.json();
    if (!Array.isArray(list) || list.length === 0) return null;
    const match = list.find(
      (r) => r && String(r.tag_name || "").trim().toLowerCase() === LICENSE_STATE_TAG
    );
    if (match) return match;
    if (list.length < 100) return null;
  }
  return null;
}

async function ghDownloadReleaseAssetText(env, repo, assetId) {
  let res = await ghFetch(
    env,
    `/repos/${repo}/releases/assets/${encodeURIComponent(assetId)}`,
    {
      headers: { Accept: "application/octet-stream" },
      redirect: "manual",
    }
  );
  if (REDIRECT_STATUSES.has(res.status)) {
    const location = res.headers.get("Location") || res.headers.get("location") || "";
    if (!isSafeHttpsRedirectUrl(location)) {
      throw new Error("Blocked unsafe redirect while downloading GitHub license asset.");
    }
    // Fetch pre-signed object storage URL WITHOUT GitHub Authorization header.
    res = await fetch(location, {
      method: "GET",
      headers: { "User-Agent": USER_AGENT },
    });
  }
  if (!res.ok) {
    throw new Error(`GitHub license asset download failed (HTTP ${res.status}).`);
  }
  return res.text();
}

const LICENSE_ASSET_RE = /^licenses(?:-(\d+)(?:-[a-z0-9]+)?)?\.json$/i;

function ghPickLatestLicenseAsset(assets) {
  const matches = (Array.isArray(assets) ? assets : []).filter(
    (a) => a && typeof a.name === "string" && LICENSE_ASSET_RE.test(a.name)
  );
  if (matches.length === 0) return { asset: null, all: [] };
  matches.sort((a, b) => {
    const mA = a.name.match(LICENSE_ASSET_RE);
    const mB = b.name.match(LICENSE_ASSET_RE);
    const tsA = mA && mA[1] ? Number(mA[1]) : 0;
    const tsB = mB && mB[1] ? Number(mB[1]) : 0;
    if (tsB !== tsA) return tsB - tsA;
    const updA = Date.parse(String(a.updated_at || a.created_at || "")) || 0;
    const updB = Date.parse(String(b.updated_at || b.created_at || "")) || 0;
    if (updB !== updA) return updB - updA;
    return Number(b.id || 0) - Number(a.id || 0);
  });
  return { asset: matches[0], all: matches };
}

async function ghLoadStore(env) {
  const repo = licenseRepoFromEnv(env);
  const release = await ghFindLicenseRelease(env, repo);
  if (!release) {
    return { repo, release: null, asset: null, allLicenseAssets: [], data: { v: 1, updated_at: "", keys: {} } };
  }
  const { asset, all: allLicenseAssets } = ghPickLatestLicenseAsset(release.assets);
  if (!asset) {
    return { repo, release, asset: null, allLicenseAssets: [], data: { v: 1, updated_at: "", keys: {} } };
  }
  const rawText = (await ghDownloadReleaseAssetText(env, repo, asset.id)).trim();
  if (!rawText) {
    return { repo, release, asset, allLicenseAssets, data: { v: 1, updated_at: "", keys: {} } };
  }
  let parsed;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    throw new Error("Corrupt licenses.json in GitHub license store.");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Corrupt licenses.json root in GitHub license store.");
  }
  const rawKeys = parsed.keys && typeof parsed.keys === "object" && !Array.isArray(parsed.keys) ? parsed.keys : {};
  const keys = {};
  for (const [k, val] of Object.entries(rawKeys)) {
    const rec = normalizeLicenseRecord(val, k);
    if (rec) keys[rec.key] = rec;
  }
  return {
    repo,
    release,
    asset,
    allLicenseAssets,
    data: { v: 1, updated_at: String(parsed.updated_at || ""), keys },
  };
}

class GhStoreConflictError extends Error {
  constructor(message) {
    super(message);
    this.name = "GhStoreConflictError";
  }
}

async function ghSaveStore(env, loaded, data) {
  const repo = loaded.repo || licenseRepoFromEnv(env);
  const token = String((env && env.GH_TOKEN) || "").trim();
  if (!token) throw new Error("GH_TOKEN is not configured in Cloudflare Worker Secrets.");

  let release = loaded.release;
  if (!release) {
    const createRes = await ghFetch(env, `/repos/${repo}/releases`, {
      method: "POST",
      body: JSON.stringify({
        tag_name: LICENSE_STATE_TAG,
        name: "KerneLab Pro Licenses (Internal)",
        body: "Internal KerneLab Pro license store. Managed by telegram-artifact Worker. Do not publish or edit manually.",
        draft: true,
        prerelease: false,
      }),
    });
    if (!createRes.ok) {
      throw new Error(`Failed to create GitHub license draft release (HTTP ${createRes.status}).`);
    }
    release = await createRes.json();
  }

  const uploadBase = release.upload_url
    ? String(release.upload_url).replace(/\{[^}]*\}$/, "")
    : `https://uploads.github.com/repos/${repo}/releases/${encodeURIComponent(release.id)}/assets`;
  const prevMatch = loaded.asset && loaded.asset.name ? String(loaded.asset.name).match(LICENSE_ASSET_RE) : null;
  const prevSeq = prevMatch && prevMatch[1] ? Number(prevMatch[1]) : 0;
  // Deterministic monotonic sequence triggers GitHub HTTP 422 on concurrent writers so CAS retry merges cleanly.
  const newAssetName = `licenses-${Math.max(prevSeq + 1, 1)}.json`;
  const uploadUrl = `${uploadBase}?name=${encodeURIComponent(newAssetName)}`;
  const payloadText = JSON.stringify(
    {
      v: 1,
      updated_at: new Date().toISOString(),
      keys: data.keys,
    },
    null,
    2
  );

  // Upload the new version BEFORE deleting old assets so a failed upload never wipes keys.
  let uploadedAsset = null;
  let lastStatus = 0;
  let lastErr = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      const uploadRes = await fetch(uploadUrl, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${token}`,
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": USER_AGENT,
          "Content-Type": "application/json",
        },
        body: payloadText,
      });
      if (uploadRes.ok) {
        try {
          uploadedAsset = await uploadRes.json();
        } catch {
          uploadedAsset = { name: newAssetName };
        }
        break;
      }
      lastStatus = uploadRes.status;
      if (uploadRes.status === 422) {
        throw new GhStoreConflictError("Concurrent license asset upload conflict (HTTP 422).");
      }
      if (uploadRes.status < 500 && uploadRes.status !== 429) {
        break;
      }
    } catch (err) {
      if (err instanceof GhStoreConflictError) throw err;
      lastErr = err;
    }
  }
  if (!uploadedAsset) {
    if (lastStatus) {
      throw new Error(`Failed to upload ${newAssetName} asset (HTTP ${lastStatus}).`);
    }
    throw lastErr || new Error(`Failed to upload ${newAssetName} asset.`);
  }

  const newId = uploadedAsset && uploadedAsset.id !== undefined && uploadedAsset.id !== null
    ? String(uploadedAsset.id)
    : "";
  const oldAssets = Array.isArray(loaded.allLicenseAssets) && loaded.allLicenseAssets.length > 0
    ? loaded.allLicenseAssets
    : loaded.asset
      ? [loaded.asset]
      : [];
  for (const old of oldAssets) {
    if (!old || old.id === undefined || old.id === null) continue;
    if (newId && String(old.id) === newId) continue;
    try {
      await ghFetch(env, `/repos/${repo}/releases/assets/${encodeURIComponent(old.id)}`, {
        method: "DELETE",
      });
    } catch {
      // Best-effort cleanup; newest timestamped asset is already safely uploaded.
    }
  }
}

// --- Unified store operations ---

async function storeGetKey(env, key) {
  if (hasKvBinding(env)) {
    return kvGetKey(env.KERNELAB_LICENSES, key);
  }
  const loaded = await ghLoadStore(env);
  return loaded.data.keys[key] || null;
}

async function storeListKeys(env) {
  if (hasKvBinding(env)) {
    return kvListKeys(env.KERNELAB_LICENSES);
  }
  const loaded = await ghLoadStore(env);
  const records = Object.values(loaded.data.keys);
  records.sort((a, b) => (b.created_at - a.created_at) || a.key.localeCompare(b.key));
  return records;
}

async function storeMutateKey(env, key, mutatorFn) {
  if (hasKvBinding(env)) {
    // shortcut: Cloudflare KV is eventually consistent (~60s), so parallel activations on the same key can race; upgrade to D1/Durable Object if concurrent Pro sales grow.
    const existing = await kvGetKey(env.KERNELAB_LICENSES, key);
    const outcome = await mutatorFn(existing);
    if (outcome && outcome.save && outcome.record) {
      await kvPutKey(env.KERNELAB_LICENSES, outcome.record);
    }
    return outcome;
  }
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const loaded = await ghLoadStore(env);
    const existing = loaded.data.keys[key] || null;
    const outcome = await mutatorFn(existing);
    if (!outcome || !outcome.save || !outcome.record) {
      return outcome;
    }
    loaded.data.keys[outcome.record.key] = outcome.record;
    try {
      await ghSaveStore(env, loaded, loaded.data);
      return outcome;
    } catch (err) {
      if (err instanceof GhStoreConflictError && attempt < 2) continue;
      throw err;
    }
  }
  throw new Error("License store conflict after retries.");
}

async function storeCreateUniqueKey(env, buildRecordFn) {
  if (hasKvBinding(env)) {
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const candidate = generateLicenseKey();
      const existing = await kvGetKey(env.KERNELAB_LICENSES, candidate);
      if (!existing) {
        const record = buildRecordFn(candidate);
        await kvPutKey(env.KERNELAB_LICENSES, record);
        return record;
      }
    }
    throw new Error("Failed to generate a unique license key.");
  }
  for (let writeAttempt = 0; writeAttempt < 3; writeAttempt += 1) {
    const loaded = await ghLoadStore(env);
    let record = null;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const candidate = generateLicenseKey();
      if (!loaded.data.keys[candidate]) {
        record = buildRecordFn(candidate);
        loaded.data.keys[candidate] = record;
        break;
      }
    }
    if (!record) throw new Error("Failed to generate a unique license key.");
    try {
      await ghSaveStore(env, loaded, loaded.data);
      return record;
    } catch (err) {
      if (err instanceof GhStoreConflictError && writeAttempt < 2) continue;
      throw err;
    }
  }
  throw new Error("Failed to generate a unique license key.");
}

// --- Command parsers ---

export function parseGenKeyCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  let maxDevices = DEFAULT_MAX_DEVICES;
  const noteParts = [];
  let explicitMaxSet = false;

  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    const m = tok.match(/^(?:max|max_devices|devices)=(\d+)$/i);
    if (m) {
      const n = Number.parseInt(m[1], 10);
      if (!Number.isInteger(n) || n < 1 || n > MAX_ALLOWED_DEVICES) {
        return { error: `Invalid max_devices '${m[1]}'. Use 1..${MAX_ALLOWED_DEVICES}.` };
      }
      maxDevices = n;
      explicitMaxSet = true;
      continue;
    }
    if (!explicitMaxSet && i === tokens.length - 1 && /^\d{1,2}$/.test(tok)) {
      const n = Number.parseInt(tok, 10);
      if (n < 1 || n > MAX_ALLOWED_DEVICES) {
        return { error: `Invalid max_devices '${tok}'. Use 1..${MAX_ALLOWED_DEVICES}.` };
      }
      maxDevices = n;
      continue;
    }
    noteParts.push(tok);
  }

  return {
    note: sanitizeLicenseNote(noteParts.join(" "), 120),
    maxDevices,
  };
}

export function parseSignKeyCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) {
    return { error: "Format: /signkey <device_hash_64hex> [note]" };
  }
  const deviceHash = normalizeDeviceHash(tokens[0]);
  if (!deviceHash) {
    return { error: "Invalid device_hash. Expected a 64-character SHA-256 hex string." };
  }
  let maxDevices = DEFAULT_MAX_DEVICES;
  const noteParts = [];
  for (const tok of tokens.slice(1)) {
    const m = tok.match(/^(?:max|max_devices|devices)=(\d+)$/i);
    if (m) {
      const n = Number.parseInt(m[1], 10);
      if (!Number.isInteger(n) || n < 1 || n > MAX_ALLOWED_DEVICES) {
        return { error: `Invalid max_devices '${m[1]}'. Use 1..${MAX_ALLOWED_DEVICES}.` };
      }
      maxDevices = n;
      continue;
    }
    noteParts.push(tok);
  }
  return {
    deviceHash,
    note: sanitizeLicenseNote(noteParts.join(" "), 120),
    maxDevices,
  };
}

export function parseKeyArgCommand(rest, cmdName) {
  const tok = String(rest || "").trim().split(/\s+/).filter(Boolean)[0] || "";
  if (!tok) {
    return { error: `Format: /${cmdName} <KLAB-XXXX-XXXX-XXXX-XXXX>` };
  }
  const key = normalizeLicenseKey(tok);
  if (!key) {
    return { error: `Invalid license key '${tok}'. Expected KLAB-XXXX-XXXX-XXXX-XXXX.` };
  }
  return { key };
}

export function parseRevokeKeyCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) {
    return { error: "Format: /revokekey <KLAB-XXXX-XXXX-XXXX-XXXX> [reason]" };
  }
  const key = normalizeLicenseKey(tokens[0]);
  if (!key) {
    return { error: `Invalid license key '${tokens[0]}'. Expected KLAB-XXXX-XXXX-XXXX-XXXX.` };
  }
  return {
    key,
    reason: sanitizeLicenseNote(tokens.slice(1).join(" "), 160),
  };
}

// --- Formatting helpers ---

function fmtUnixUtc(sec) {
  if (!sec || sec <= 0) return "n/a";
  return new Date(sec * 1000).toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC");
}

function fmtUnixDate(sec) {
  if (!sec || sec <= 0) return "n/a";
  return new Date(sec * 1000).toISOString().slice(0, 10);
}

function fmtDevicePrefix(hash) {
  const clean = String(hash || "");
  if (clean.length <= 16) return clean;
  return `${clean.slice(0, 10)}...${clean.slice(-6)}`;
}

function licenseStatusLabel(record, nowSec) {
  if (record.revoked) return "REVOKED";
  if (record.expires_at > 0 && nowSec > record.expires_at) return "EXPIRED";
  return "ACTIVE";
}

function truncateTelegramLines(lines, maxChars = MAX_TELEGRAM_TEXT_CHARS) {
  const out = [];
  let used = 0;
  for (const ln of lines) {
    const s = String(ln);
    const cost = s.length + (out.length > 0 ? 1 : 0);
    if (used + cost > maxChars - 24) {
      out.push("... (truncated)");
      break;
    }
    out.push(s);
    used += cost;
  }
  return out.join("\n");
}

function jsonResponse(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      ...extraHeaders,
    },
  });
}

function extractClientIp(request) {
  const cfIp = request.headers.get("CF-Connecting-IP");
  if (cfIp && cfIp.trim()) return cfIp.trim().slice(0, 64);
  const xff = request.headers.get("X-Forwarded-For");
  if (xff && xff.trim()) return xff.split(",")[0].trim().slice(0, 64);
  return "unknown";
}

async function readJsonObject(request) {
  const contentLength = Number.parseInt(request.headers.get("Content-Length") || "", 10);
  if (Number.isFinite(contentLength) && contentLength > MAX_LICENSE_API_BODY_BYTES) {
    return {
      errorResponse: jsonResponse(
        { ok: false, error: "payload_too_large", message: "Request body is too large." },
        413
      ),
    };
  }
  let rawText;
  try {
    rawText = await request.text();
  } catch {
    return {
      errorResponse: jsonResponse(
        { ok: false, error: "invalid_json", message: "Request body must be valid JSON." },
        400
      ),
    };
  }
  if (rawText.length > MAX_LICENSE_API_BODY_BYTES) {
    return {
      errorResponse: jsonResponse(
        { ok: false, error: "payload_too_large", message: "Request body is too large." },
        413
      ),
    };
  }
  let body;
  try {
    body = JSON.parse(rawText);
  } catch {
    return {
      errorResponse: jsonResponse(
        { ok: false, error: "invalid_json", message: "Request body must be valid JSON." },
        400
      ),
    };
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return {
      errorResponse: jsonResponse(
        { ok: false, error: "invalid_json", message: "Request body must be a JSON object." },
        400
      ),
    };
  }
  return { body };
}

// --- Pure factory ---

export function createLicenseManager(options = {}) {
  const windowMs = Number.isInteger(options.rateLimitWindowMs) && options.rateLimitWindowMs > 0
    ? options.rateLimitWindowMs
    : 60_000;
  const maxPerIp = Number.isInteger(options.rateLimitMaxPerIp) && options.rateLimitMaxPerIp > 0
    ? options.rateLimitMaxPerIp
    : 15;
  const maxPerKey = Number.isInteger(options.rateLimitMaxPerKey) && options.rateLimitMaxPerKey > 0
    ? options.rateLimitMaxPerKey
    : 10;
  const maxBuckets = Number.isInteger(options.rateLimitMaxBuckets) && options.rateLimitMaxBuckets > 0
    ? options.rateLimitMaxBuckets
    : 2000;

  // shortcut: per-isolate in-memory rate limiter resets on recycle and is not shared across Cloudflare edges; pair with a Cloudflare WAF Rate Limiting rule on /api/license/*.
  const rateBuckets = new Map();

  function pruneExpiredBuckets(nowMs) {
    if (rateBuckets.size < maxBuckets) return;
    for (const [k, entry] of rateBuckets.entries()) {
      if (!entry || entry.resetAt <= nowMs) {
        rateBuckets.delete(k);
      }
    }
    if (rateBuckets.size >= maxBuckets) {
      const toDrop = Math.ceil(maxBuckets / 4);
      let dropped = 0;
      for (const k of rateBuckets.keys()) {
        rateBuckets.delete(k);
        dropped += 1;
        if (dropped >= toDrop) break;
      }
    }
  }

  function consumeBucket(bucketKey, limit, nowMs) {
    let entry = rateBuckets.get(bucketKey);
    if (!entry || entry.resetAt <= nowMs) {
      pruneExpiredBuckets(nowMs);
      entry = { count: 0, resetAt: nowMs + windowMs };
      rateBuckets.set(bucketKey, entry);
    }
    entry.count += 1;
    if (entry.count > limit) {
      return {
        allowed: false,
        retryAfterSec: Math.max(1, Math.ceil((entry.resetAt - nowMs) / 1000)),
      };
    }
    return { allowed: true, retryAfterSec: 0 };
  }

  function checkRateLimit(scope, ip, licenseKey, nowMs) {
    const ipCheck = consumeBucket(`${scope}:ip:${ip}`, maxPerIp, nowMs);
    if (!ipCheck.allowed) return ipCheck;
    if (licenseKey) {
      const keyCheck = consumeBucket(`${scope}:key:${licenseKey}`, maxPerKey, nowMs);
      if (!keyCheck.allowed) return keyCheck;
    }
    return { allowed: true, retryAfterSec: 0 };
  }

  async function handleActivate(request, env, nowMs) {
    if (request.method !== "POST") {
      return jsonResponse({ ok: false, error: "method_not_allowed", message: "Use POST." }, 405);
    }
    const parsedBody = await readJsonObject(request);
    if (parsedBody.errorResponse) return parsedBody.errorResponse;
    const body = parsedBody.body;

    const ip = extractClientIp(request);
    const licenseKey = normalizeLicenseKey(safeString(body.license_key));
    const rate = checkRateLimit("activate", ip, licenseKey, nowMs);
    if (!rate.allowed) {
      return jsonResponse(
        {
          ok: false,
          error: "rate_limited",
          message: "Too many activation attempts. Please wait and retry.",
          retry_after: rate.retryAfterSec,
        },
        429,
        { "Retry-After": String(rate.retryAfterSec) }
      );
    }

    if (!licenseKey) {
      return jsonResponse(
        { ok: false, error: "invalid_key_format", message: "License key must match KLAB-XXXX-XXXX-XXXX-XXXX." },
        400
      );
    }
    const deviceHash = normalizeDeviceHash(safeString(body.device_hash));
    if (!deviceHash) {
      return jsonResponse(
        { ok: false, error: "invalid_device_hash", message: "device_hash must be a 64-character lowercase SHA-256 hex string." },
        400
      );
    }
    const appVersion = sanitizeLicenseNote(safeString(body.app_version), 48);

    // Fail fast by importing the Ed25519 signing key BEFORE mutating store.
    let signingKey;
    try {
      signingKey = await importEd25519SigningKey(env);
    } catch {
      return jsonResponse(
        { ok: false, error: "signing_unavailable", message: "License signing is not configured on the server." },
        503
      );
    }

    const nowSec = Math.floor(nowMs / 1000);
    let outcome;
    try {
      outcome = await storeMutateKey(env, licenseKey, (record) => {
        if (!record) {
          return { save: false, status: 404, error: "license_not_found", message: "License key not found." };
        }
        if (record.revoked) {
          const msg = record.revoked_reason
            ? `License key has been revoked (${record.revoked_reason}).`
            : "License key has been revoked.";
          return { save: false, status: 403, error: "license_revoked", message: msg };
        }
        if (record.expires_at > 0 && nowSec > record.expires_at) {
          return { save: false, status: 403, error: "license_expired", message: "License key has expired." };
        }
        const alreadyBound = record.devices.includes(deviceHash);
        if (!alreadyBound && record.devices.length >= record.max_devices) {
          return {
            save: false,
            status: 409,
            error: "device_limit_reached",
            message: `Device limit reached (${record.devices.length}/${record.max_devices}). Contact admin to reset.`,
            bound_devices: record.devices.length,
            max_devices: record.max_devices,
          };
        }
        if (alreadyBound) {
          return { save: false, status: 200, record };
        }
        const updated = {
          ...record,
          devices: [...record.devices, deviceHash],
          updated_at: nowSec,
          last_activated_at: nowSec,
          ...(appVersion ? { last_app_version: appVersion } : {}),
        };
        return { save: true, status: 200, record: updated };
      });
    } catch (err) {
      return jsonResponse(
        { ok: false, error: "store_unavailable", message: sanitizeError(err, env) },
        503
      );
    }

    if (!outcome || outcome.status !== 200 || !outcome.record) {
      const errPayload = {
        ok: false,
        error: (outcome && outcome.error) || "activation_failed",
        message: (outcome && outcome.message) || "Activation failed.",
      };
      if (outcome && outcome.bound_devices !== undefined) {
        errPayload.bound_devices = outcome.bound_devices;
        errPayload.max_devices = outcome.max_devices;
      }
      return jsonResponse(errPayload, (outcome && outcome.status) || 500);
    }

    const rec = outcome.record;
    let signed;
    try {
      signed = await signLicenseToken(
        env,
        {
          licenseKey: rec.key,
          tier: rec.tier || "pro",
          deviceHash,
          issuedAt: nowSec,
          expiresAt: rec.expires_at || 0,
          maxDevices: rec.max_devices,
        },
        signingKey
      );
    } catch {
      return jsonResponse(
        { ok: false, error: "signing_failed", message: "Failed to sign offline license token." },
        503
      );
    }

    return jsonResponse(
      {
        ok: true,
        token: signed.token,
        tier: rec.tier || "pro",
        key_masked: maskLicenseKey(rec.key),
        bound_devices: rec.devices.length,
        max_devices: rec.max_devices,
        issued_at: nowSec,
        expires_at: rec.expires_at || 0,
      },
      200
    );
  }

  async function handleVerify(request, env, nowMs) {
    if (request.method !== "POST") {
      return jsonResponse({ ok: false, error: "method_not_allowed", message: "Use POST." }, 405);
    }
    const parsedBody = await readJsonObject(request);
    if (parsedBody.errorResponse) return parsedBody.errorResponse;
    const body = parsedBody.body;

    const ip = extractClientIp(request);
    const rawKeyField = safeString(body.license_key);
    const rawTokenField = safeString(body.token);
    const licenseKey = rawKeyField.trim()
      ? normalizeLicenseKey(rawKeyField)
      : extractLicenseKeyFromToken(rawTokenField);
    const rate = checkRateLimit("verify", ip, licenseKey, nowMs);
    if (!rate.allowed) {
      return jsonResponse(
        {
          ok: false,
          error: "rate_limited",
          message: "Too many verification requests. Please wait and retry.",
          retry_after: rate.retryAfterSec,
        },
        429,
        { "Retry-After": String(rate.retryAfterSec) }
      );
    }

    if (!licenseKey) {
      return jsonResponse(
        {
          ok: false,
          error: "invalid_key_format",
          message: "Provide a valid license_key (KLAB-XXXX-XXXX-XXXX-XXXX) or KLAB1 offline token.",
        },
        400
      );
    }
    const deviceHash = normalizeDeviceHash(safeString(body.device_hash));
    if (!deviceHash) {
      return jsonResponse(
        { ok: false, error: "invalid_device_hash", message: "device_hash must be a 64-character lowercase SHA-256 hex string." },
        400
      );
    }

    let record;
    try {
      record = await storeGetKey(env, licenseKey);
    } catch (err) {
      return jsonResponse(
        { ok: false, error: "store_unavailable", message: sanitizeError(err, env) },
        503
      );
    }

    if (!record) {
      return jsonResponse(
        {
          ok: true,
          active: false,
          revoked: false,
          bound: false,
          bound_devices: 0,
          max_devices: 0,
          reason: "not_found",
        },
        200
      );
    }
    const nowSec = Math.floor(nowMs / 1000);
    const expired = record.expires_at > 0 && nowSec > record.expires_at;
    const bound = record.devices.includes(deviceHash);
    const active = !record.revoked && !expired && bound;
    const reason = record.revoked
      ? record.revoked_reason || "revoked"
      : expired
        ? "expired"
        : !bound
          ? "device_mismatch"
          : "ok";
    return jsonResponse(
      {
        ok: true,
        active,
        revoked: Boolean(record.revoked),
        bound,
        bound_devices: record.devices.length,
        max_devices: record.max_devices,
        reason,
        ...(expired ? { expired: true } : {}),
      },
      200
    );
  }

  async function handleLicenseApiRequest(request, env, nowMs = Date.now()) {
    const url = new URL(request.url);
    const pathname = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type",
          "Access-Control-Max-Age": "86400",
        },
      });
    }

    if (pathname === "/api/license/config") {
      if (request.method !== "GET") {
        return jsonResponse({ ok: false, error: "method_not_allowed", message: "Use GET." }, 405);
      }
      return jsonResponse(getLicenseConfig(env), 200);
    }

    if (pathname === "/api/license/activate") {
      return handleActivate(request, env, nowMs);
    }

    if (pathname === "/api/license/verify") {
      return handleVerify(request, env, nowMs);
    }

    return jsonResponse({ ok: false, error: "not_found", message: "Unknown license API endpoint." }, 404);
  }

  // --- Telegram Admin Commands ---

  async function handleLicenseCommand(cmd, rest, env, nowMs = Date.now()) {
    const cleanCmd = String(cmd || "").trim().toLowerCase();
    if (!LICENSE_COMMANDS.has(cleanCmd)) return null;
    const nowSec = Math.floor(nowMs / 1000);

    if (cleanCmd === "genkey") {
      const parsed = parseGenKeyCommand(rest);
      if (parsed.error) {
        return { text: `Error: ${escapeHtml(parsed.error)}`, parse_mode: "HTML" };
      }
      const record = await storeCreateUniqueKey(env, (key) => ({
        key,
        tier: "pro",
        note: parsed.note,
        max_devices: parsed.maxDevices,
        devices: [],
        created_at: nowSec,
        updated_at: nowSec,
        expires_at: 0,
        revoked: false,
        revoked_at: 0,
        revoked_reason: "",
        last_app_version: "",
        last_activated_at: 0,
      }));
      const lines = [
        "<b>KerneLab Pro License Generated</b>",
        "",
        `Key: <code>${escapeHtml(record.key)}</code>`,
        `Tier: <code>${escapeHtml(record.tier)}</code> | Device Quota: <code>0/${record.max_devices}</code>`,
        `Note: ${record.note ? escapeHtml(record.note) : "(none)"}`,
        `Created: <code>${escapeHtml(fmtUnixUtc(record.created_at))}</code>`,
        `Store: <code>${escapeHtml(storageBackendLabel(env))}</code>`,
      ];
      return { text: lines.join("\n"), parse_mode: "HTML" };
    }

    if (cleanCmd === "signkey") {
      const parsed = parseSignKeyCommand(rest);
      if (parsed.error) {
        return { text: `Error: ${escapeHtml(parsed.error)}`, parse_mode: "HTML" };
      }
      // Import and verify signing key before mutating store.
      let signingKey;
      try {
        signingKey = await importEd25519SigningKey(env);
      } catch (err) {
        return { text: `Error: ${escapeHtml(sanitizeError(err, env))}`, parse_mode: "HTML" };
      }
      const record = await storeCreateUniqueKey(env, (key) => ({
        key,
        tier: "pro",
        note: parsed.note,
        max_devices: parsed.maxDevices,
        devices: [parsed.deviceHash],
        created_at: nowSec,
        updated_at: nowSec,
        expires_at: 0,
        revoked: false,
        revoked_at: 0,
        revoked_reason: "",
        last_app_version: "offline-sign",
        last_activated_at: nowSec,
      }));
      const signed = await signLicenseToken(
        env,
        {
          licenseKey: record.key,
          tier: record.tier,
          deviceHash: parsed.deviceHash,
          issuedAt: nowSec,
          expiresAt: 0,
          maxDevices: record.max_devices,
        },
        signingKey
      );
      const lines = [
        "<b>KerneLab Pro Offline Token Signed</b>",
        "",
        `Key: <code>${escapeHtml(record.key)}</code>`,
        `Device: <code>${escapeHtml(fmtDevicePrefix(parsed.deviceHash))}</code>`,
        `Quota: <code>1/${record.max_devices}</code> | Note: ${record.note ? escapeHtml(record.note) : "(none)"}`,
        `Store: <code>${escapeHtml(storageBackendLabel(env))}</code>`,
        "",
        "Offline Token (tap to copy):",
        `<code>${escapeHtml(signed.token)}</code>`,
      ];
      return { text: lines.join("\n"), parse_mode: "HTML" };
    }

    if (cleanCmd === "keyinfo") {
      const parsed = parseKeyArgCommand(rest, "keyinfo");
      if (parsed.error) {
        return { text: `Error: ${escapeHtml(parsed.error)}`, parse_mode: "HTML" };
      }
      const record = await storeGetKey(env, parsed.key);
      if (!record) {
        return { text: `License key not found: <code>${escapeHtml(parsed.key)}</code>`, parse_mode: "HTML" };
      }
      const status = licenseStatusLabel(record, nowSec);
      const lines = [
        "<b>KerneLab Pro License Info</b>",
        "",
        `Key: <code>${escapeHtml(record.key)}</code>`,
        `Status: <b>${escapeHtml(status)}</b> | Tier: <code>${escapeHtml(record.tier)}</code>`,
        `Note: ${record.note ? escapeHtml(record.note) : "(none)"}`,
        `Bound Devices: <code>${record.devices.length}/${record.max_devices}</code>`,
      ];
      if (record.devices.length > 0) {
        for (let i = 0; i < record.devices.length; i += 1) {
          lines.push(`- Device ${i + 1}: <code>${escapeHtml(fmtDevicePrefix(record.devices[i]))}</code>`);
        }
      }
      lines.push(`Created: <code>${escapeHtml(fmtUnixUtc(record.created_at))}</code>`);
      lines.push(`Expires: <code>${record.expires_at > 0 ? escapeHtml(fmtUnixUtc(record.expires_at)) : "Lifetime"}</code>`);
      if (record.last_activated_at > 0) {
        const verSuffix = record.last_app_version ? ` (${escapeHtml(record.last_app_version)})` : "";
        lines.push(`Last Activated: <code>${escapeHtml(fmtUnixUtc(record.last_activated_at))}</code>${verSuffix}`);
      }
      if (record.revoked) {
        lines.push(`Revoked At: <code>${escapeHtml(fmtUnixUtc(record.revoked_at))}</code>`);
        lines.push(`Revoked Reason: ${record.revoked_reason ? escapeHtml(record.revoked_reason) : "(none)"}`);
      }
      lines.push(`Store: <code>${escapeHtml(storageBackendLabel(env))}</code>`);
      return { text: lines.join("\n"), parse_mode: "HTML" };
    }

    if (cleanCmd === "resetkey") {
      const parsed = parseKeyArgCommand(rest, "resetkey");
      if (parsed.error) {
        return { text: `Error: ${escapeHtml(parsed.error)}`, parse_mode: "HTML" };
      }
      let prevCount = 0;
      const outcome = await storeMutateKey(env, parsed.key, (record) => {
        if (!record) return { save: false, found: false };
        prevCount = record.devices.length;
        const updated = { ...record, devices: [], updated_at: nowSec };
        return { save: true, found: true, record: updated };
      });
      if (!outcome || !outcome.found) {
        return { text: `License key not found: <code>${escapeHtml(parsed.key)}</code>`, parse_mode: "HTML" };
      }
      const rec = outcome.record;
      const lines = [
        "<b>KerneLab Pro License Reset</b>",
        "",
        `Key: <code>${escapeHtml(rec.key)}</code>`,
        `Cleared Bound Devices: <code>${prevCount} -&gt; 0/${rec.max_devices}</code>`,
        `Note: ${rec.note ? escapeHtml(rec.note) : "(none)"}`,
      ];
      if (rec.revoked) {
        lines.push("Warning: this key is currently REVOKED and cannot be activated.");
      } else {
        lines.push("Buyer can now activate this license on a new device.");
      }
      return { text: lines.join("\n"), parse_mode: "HTML" };
    }

    if (cleanCmd === "revokekey") {
      const parsed = parseRevokeKeyCommand(rest);
      if (parsed.error) {
        return { text: `Error: ${escapeHtml(parsed.error)}`, parse_mode: "HTML" };
      }
      const outcome = await storeMutateKey(env, parsed.key, (record) => {
        if (!record) return { save: false, found: false };
        const updated = {
          ...record,
          revoked: true,
          revoked_at: nowSec,
          revoked_reason: parsed.reason,
          updated_at: nowSec,
        };
        return { save: true, found: true, record: updated };
      });
      if (!outcome || !outcome.found) {
        return { text: `License key not found: <code>${escapeHtml(parsed.key)}</code>`, parse_mode: "HTML" };
      }
      const rec = outcome.record;
      const lines = [
        "<b>KerneLab Pro License Revoked</b>",
        "",
        `Key: <code>${escapeHtml(rec.key)}</code>`,
        `Revoked At: <code>${escapeHtml(fmtUnixUtc(rec.revoked_at))}</code>`,
        `Reason: ${rec.revoked_reason ? escapeHtml(rec.revoked_reason) : "(none)"}`,
        `Bound Devices: <code>${rec.devices.length}/${rec.max_devices}</code>`,
      ];
      return { text: lines.join("\n"), parse_mode: "HTML" };
    }

    if (cleanCmd === "listkeys") {
      const all = await storeListKeys(env);
      let activeCount = 0;
      let boundCount = 0;
      let revokedCount = 0;
      for (const rec of all) {
        const st = licenseStatusLabel(rec, nowSec);
        if (st === "REVOKED") revokedCount += 1;
        else if (st === "ACTIVE") activeCount += 1;
        if (rec.devices.length > 0) boundCount += 1;
      }
      const lines = [
        "<b>KerneLab Pro Licenses</b>",
        `Total: <code>${all.length}</code> | Active: <code>${activeCount}</code> | Bound: <code>${boundCount}</code> | Revoked: <code>${revokedCount}</code>`,
        `Store: <code>${escapeHtml(storageBackendLabel(env))}</code>`,
        "",
      ];
      if (all.length === 0) {
        lines.push("No license keys issued yet. Run /genkey [note] [max_devices] to create one.");
      } else {
        const latest = all.slice(0, 15);
        lines.push(`Latest ${latest.length}${all.length > 15 ? ` of ${all.length}` : ""}:`);
        for (const rec of latest) {
          const st = licenseStatusLabel(rec, nowSec);
          const tag = st === "REVOKED" ? "[REVOKED]" : st === "EXPIRED" ? "[EXP]" : "[OK]";
          const notePart = rec.note ? ` | ${escapeHtml(rec.note.slice(0, 28))}` : "";
          lines.push(
            `- ${tag} <code>${escapeHtml(rec.key)}</code> (${rec.devices.length}/${rec.max_devices}, ${escapeHtml(fmtUnixDate(rec.created_at))})${notePart}`
          );
        }
      }
      return { text: truncateTelegramLines(lines), parse_mode: "HTML" };
    }

    return null;
  }

  return {
    handleLicenseApiRequest,
    handleLicenseCommand,
    resetRateLimits: () => rateBuckets.clear(),
  };
}
