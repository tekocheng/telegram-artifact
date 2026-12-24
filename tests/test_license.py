import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "bot" / "worker.js"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is required to test bot/src/license.js")
class LicenseBackendTests(unittest.TestCase):
    def run_node(self, script: str) -> dict:
        proc = subprocess.run(
            [NODE, "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            self.fail(f"node failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_ed25519_signing_wire_protocol_and_secret_redaction(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import {{
              signLicenseToken,
              buildCanonicalPayload,
              parseEd25519PrivateKeyToPkcs8,
              generateLicenseKey,
              maskLicenseKey,
              isProtectedInternalTag,
            }} from {json.dumps(WORKER.as_uri())};
            import {{ sanitizeError }} from './bot/src/core.js';

            const {{ privateKey, publicKey }} = crypto.generateKeyPairSync('ed25519');
            const pkcs8Der = privateKey.export({{ type: 'pkcs8', format: 'der' }});
            const pkcs8B64 = pkcs8Der.toString('base64');
            const pkcs8Pem = privateKey.export({{ type: 'pkcs8', format: 'pem' }});
            const seedHex = pkcs8Der.subarray(16).toString('hex');
            const seedB64 = pkcs8Der.subarray(16).toString('base64');

            const deviceHash = 'a1b2c3d4'.repeat(8);
            const licenseKey = generateLicenseKey();
            const fields = {{
              licenseKey,
              tier: 'pro',
              deviceHash,
              issuedAt: 1766022000,
              expiresAt: 0,
              maxDevices: 2,
            }};

            const signedFromPkcs8 = await signLicenseToken({{ LICENSE_ED25519_PRIVATE_KEY: pkcs8B64 }}, fields);
            const signedFromHex = await signLicenseToken({{ LICENSE_ED25519_PRIVATE_KEY: seedHex }}, fields);
            const signedFromPem = await signLicenseToken({{ LICENSE_ED25519_PRIVATE_KEY: pkcs8Pem }}, fields);
            const signedFromSeedB64 = await signLicenseToken({{ LICENSE_ED25519_PRIVATE_KEY: seedB64 }}, fields);

            const parts = signedFromPkcs8.token.split('.');
            const b64urlDecode = (s) => {{
              const std = s.replace(/-/g, '+').replace(/_/g, '/');
              const pad = std.length % 4 === 0 ? '' : '='.repeat(4 - (std.length % 4));
              return Buffer.from(std + pad, 'base64');
            }};
            const decodedPayload = b64urlDecode(parts[1]).toString('utf8');
            const decodedSig = b64urlDecode(parts[2]);

            const verifiedValid = crypto.verify(null, Buffer.from(decodedPayload, 'utf8'), publicKey, decodedSig);
            const tamperedPayload = decodedPayload.replace('|pro|', '|vip|');
            const verifiedTampered = crypto.verify(null, Buffer.from(tamperedPayload, 'utf8'), publicKey, decodedSig);

            let badKeyErr = '';
            try {{
              parseEd25519PrivateKeyToPkcs8('not-a-valid-key-secret-xyz');
            }} catch (e) {{
              badKeyErr = e.message;
            }}

            const redacted = sanitizeError(
              new Error(`boom ${{seedHex}} failed`),
              {{ LICENSE_ED25519_PRIVATE_KEY: seedHex }}
            );

            console.log(JSON.stringify({{
              licenseKey,
              masked: maskLicenseKey(licenseKey),
              expectedPayload: buildCanonicalPayload(fields),
              decodedPayload,
              prefix: parts[0],
              partsCount: parts.length,
              hasNoPadOrStdChars: !/[=+/]/.test(parts[1]) && !/[=+/]/.test(parts[2]),
              sigLen: decodedSig.length,
              deterministicAllFormats:
                signedFromPkcs8.token === signedFromHex.token &&
                signedFromPkcs8.token === signedFromPem.token &&
                signedFromPkcs8.token === signedFromSeedB64.token,
              verifiedValid,
              verifiedTampered,
              badKeyErr,
              badKeyLeaksInput: badKeyErr.includes('not-a-valid-key-secret-xyz'),
              redacted,
              redactedLeaksSecret: redacted.includes(seedHex),
              protectedTag: isProtectedInternalTag('kernelab-pro-licenses'),
            }}));
            """
        )

        self.assertRegex(out["licenseKey"], r"^KLAB-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")
        self.assertEqual(out["masked"], f"KLAB-****-****-****-{out['licenseKey'][-4:]}")
        self.assertEqual(out["prefix"], "KLAB1")
        self.assertEqual(out["partsCount"], 3)
        self.assertTrue(out["hasNoPadOrStdChars"])
        self.assertEqual(out["sigLen"], 64)
        self.assertEqual(out["decodedPayload"], out["expectedPayload"])
        self.assertEqual(
            out["decodedPayload"],
            f"v1|{out['licenseKey']}|pro|{'a1b2c3d4' * 8}|1766022000|0|2",
        )
        self.assertTrue(out["deterministicAllFormats"])
        self.assertTrue(out["verifiedValid"])
        self.assertFalse(out["verifiedTampered"])
        self.assertTrue(out["badKeyErr"])
        self.assertFalse(out["badKeyLeaksInput"])
        self.assertIn("[redacted]", out["redacted"])
        self.assertFalse(out["redactedLeaksSecret"])
        self.assertTrue(out["protectedTag"])

    def test_license_config_endpoint_and_routing(self) -> None:
        out = self.run_node(
            f"""
            import worker from {json.dumps(WORKER.as_uri())};

            const defaultRes = await worker.fetch(new Request('https://w.example/api/license/config', {{ method: 'GET' }}), {{}});
            const defaultBody = await defaultRes.json();

            const customRes = await worker.fetch(new Request('https://w.example/api/license/config/', {{ method: 'GET' }}), {{
              PRO_CONTACT_LABEL: 'admin-custom',
              PRO_PURCHASE_URL: 'https://example.com/pay',
              PRO_PRICE_HINT: 'IDR 25k',
            }});
            const customBody = await customRes.json();

            const optRes = await worker.fetch(new Request('https://w.example/api/license/activate', {{ method: 'OPTIONS' }}), {{}});
            const postCfgRes = await worker.fetch(new Request('https://w.example/api/license/config', {{ method: 'POST' }}), {{}});
            const unknownRes = await worker.fetch(new Request('https://w.example/api/license/does-not-exist', {{ method: 'GET' }}), {{}});

            console.log(JSON.stringify({{
              defaultStatus: defaultRes.status,
              defaultBody,
              customStatus: customRes.status,
              customBody,
              optStatus: optRes.status,
              optCors: optRes.headers.get('Access-Control-Allow-Origin'),
              postCfgStatus: postCfgRes.status,
              unknownStatus: unknownRes.status,
            }}));
            """
        )

        self.assertEqual(out["defaultStatus"], 200)
        self.assertEqual(
            out["defaultBody"],
            {
                "ok": True,
                "contact_label": "617373686f6c65",
                "purchase_url": "https://github.com/tekocheng/kernelab-releases",
                "price_hint": "",
                "max_devices_default": 2,
            },
        )
        self.assertEqual(out["customStatus"], 200)
        self.assertEqual(out["customBody"]["contact_label"], "admin-custom")
        self.assertEqual(out["customBody"]["purchase_url"], "https://example.com/pay")
        self.assertEqual(out["customBody"]["price_hint"], "IDR 25k")
        self.assertEqual(out["optStatus"], 204)
        self.assertEqual(out["optCors"], "*")
        self.assertEqual(out["postCfgStatus"], 405)
        self.assertEqual(out["unknownStatus"], 404)

    def test_activate_verify_and_rate_limit_with_kv(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import {{ createLicenseManager }} from {json.dumps(WORKER.as_uri())};

            const {{ privateKey, publicKey }} = crypto.generateKeyPairSync('ed25519');
            const seedHex = privateKey.export({{ type: 'pkcs8', format: 'der' }}).subarray(16).toString('hex');

            function makeKv(withList = true) {{
              const map = new Map();
              const kv = {{
                async get(k) {{ return map.has(k) ? map.get(k) : null; }},
                async put(k, v) {{ map.set(k, String(v)); }},
                async delete(k) {{ map.delete(k); }},
                _map: map,
              }};
              if (withList) {{
                kv.list = async ({{ prefix = '' }} = {{}}) => ({{
                  keys: [...map.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({{ name }})),
                  list_complete: true,
                }});
              }}
              return kv;
            }}

            const kv = makeKv(true);
            const env = {{
              KERNELAB_LICENSES: kv,
              LICENSE_ED25519_PRIVATE_KEY: seedHex,
            }};
            const mgr = createLicenseManager({{ rateLimitMaxPerIp: 50, rateLimitMaxPerKey: 50 }});
            const nowMs = 1766022000 * 1000;

            const genView = await mgr.handleLicenseCommand('genkey', 'buyer-kv 2', env, nowMs);
            const keyMatch = genView.text.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/);
            const key = keyMatch[0];

            const dev1 = '1'.repeat(64);
            const dev2 = '2'.repeat(64);
            const dev3 = '3'.repeat(64);

            const postJson = (path, body, ip = '1.2.3.4', t = nowMs, e = env, m = mgr) =>
              m.handleLicenseApiRequest(
                new Request(`https://w.example${{path}}`, {{
                  method: 'POST',
                  headers: {{ 'Content-Type': 'application/json', 'CF-Connecting-IP': ip }},
                  body: typeof body === 'string' ? body : JSON.stringify(body),
                }}),
                e,
                t
              );

            // Invalid inputs
            const badJson = await postJson('/api/license/activate', '{{not-json');
            const badKey = await postJson('/api/license/activate', {{ license_key: 'WRONG', device_hash: dev1 }});
            const badHash = await postJson('/api/license/activate', {{ license_key: key, device_hash: 'short' }});
            const notFound = await postJson('/api/license/activate', {{ license_key: 'KLAB-AAAA-BBBB-CCCC-DDDD', device_hash: dev1 }});
            const verifyMissing = await postJson('/api/license/verify', {{ license_key: 'KLAB-AAAA-BBBB-CCCC-DDDD', device_hash: dev1 }});

            // Missing signing key must fail fast without binding device
            const noSign = await postJson('/api/license/activate', {{ license_key: key, device_hash: dev1 }}, '1.2.3.4', nowMs, {{ KERNELAB_LICENSES: kv }});
            const verifyBeforeBind = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }});

            // Happy path device 1
            const act1 = await postJson('/api/license/activate', {{ license_key: key.toLowerCase(), device_hash: dev1.toUpperCase(), app_version: '1.2.0' }});
            const act1Body = await act1.json();

            // Verify Ed25519 signature of returned token
            const b64uDecode = (s) => {{
              const std = s.replace(/-/g, '+').replace(/_/g, '/');
              return Buffer.from(std + (std.length % 4 ? '='.repeat(4 - (std.length % 4)) : ''), 'base64');
            }};
            const tokParts = act1Body.token.split('.');
            const sigOk = crypto.verify(null, b64uDecode(tokParts[1]), publicKey, b64uDecode(tokParts[2]));

            const verifyDev1 = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }});
            const verifyDev2Before = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev2 }});

            // Idempotent same device
            const act1Again = await postJson('/api/license/activate', {{ license_key: key, device_hash: dev1, app_version: '1.2.1' }});
            const act1AgainBody = await act1Again.json();

            // Second device succeeds (reaches 2/2)
            const act2 = await postJson('/api/license/activate', {{ license_key: key, device_hash: dev2 }});
            const act2Body = await act2.json();

            // Third device hits limit (409)
            const act3 = await postJson('/api/license/activate', {{ license_key: key, device_hash: dev3 }});
            const act3Body = await act3.json();

            // Expired key check
            const expKey = 'KLAB-EXPP-EXPP-EXPP-EXPP';
            await kv.put(`lic:${{expKey}}`, JSON.stringify({{
              key: expKey,
              tier: 'pro',
              note: 'trial',
              max_devices: 2,
              devices: [dev1],
              created_at: 1766000000,
              updated_at: 1766000000,
              expires_at: 1766021000,
              revoked: false,
            }}));
            const actExpired = await postJson('/api/license/activate', {{ license_key: expKey, device_hash: dev1 }});
            const verExpired = await postJson('/api/license/verify', {{ license_key: expKey, device_hash: dev1 }});

            // Revoked key check
            await mgr.handleLicenseCommand('revokekey', `${{key}} fraud`, env, nowMs + 5000);
            const actRevoked = await postJson('/api/license/activate', {{ license_key: key, device_hash: dev1 }});
            const verRevoked = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }});

            // Rate limit check (isolated manager with small limit)
            const rlMgr = createLicenseManager({{ rateLimitWindowMs: 10000, rateLimitMaxPerIp: 2, rateLimitMaxPerKey: 2 }});
            const rl1 = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }}, '9.9.9.9', nowMs, env, rlMgr);
            const rl2 = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }}, '9.9.9.9', nowMs + 100, env, rlMgr);
            const rl3 = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }}, '9.9.9.9', nowMs + 200, env, rlMgr);
            const rlAfterWindow = await postJson('/api/license/verify', {{ license_key: key, device_hash: dev1 }}, '9.9.9.9', nowMs + 11000, env, rlMgr);

            // Minimal KV without .list() fallback index check
            const kvNoList = makeKv(false);
            const envNoList = {{ KERNELAB_LICENSES: kvNoList, LICENSE_ED25519_PRIVATE_KEY: seedHex }};
            await mgr.handleLicenseCommand('genkey', 'nolist-a', envNoList, nowMs);
            await mgr.handleLicenseCommand('genkey', 'nolist-b', envNoList, nowMs + 1000);
            const listNoList = await mgr.handleLicenseCommand('listkeys', '', envNoList, nowMs + 2000);

            console.log(JSON.stringify({{
              badJsonStatus: badJson.status,
              badKeyStatus: badKey.status,
              badHashStatus: badHash.status,
              notFoundStatus: notFound.status,
              verifyMissingBody: await verifyMissing.json(),
              noSignStatus: noSign.status,
              verifyBeforeBindBody: await verifyBeforeBind.json(),
              act1Status: act1.status,
              act1Body,
              sigOk,
              verifyDev1Body: await verifyDev1.json(),
              verifyDev2BeforeBody: await verifyDev2Before.json(),
              act1AgainStatus: act1Again.status,
              act1AgainBound: act1AgainBody.bound_devices,
              act2Status: act2.status,
              act2Bound: act2Body.bound_devices,
              act3Status: act3.status,
              act3Body,
              actExpiredStatus: actExpired.status,
              actExpiredBody: await actExpired.json(),
              verExpiredBody: await verExpired.json(),
              actRevokedStatus: actRevoked.status,
              actRevokedBody: await actRevoked.json(),
              verRevokedBody: await verRevoked.json(),
              rlStatuses: [rl1.status, rl2.status, rl3.status, rlAfterWindow.status],
              rlRetryAfter: rl3.headers.get('Retry-After'),
              listNoListText: listNoList.text,
            }}));
            """
        )

        self.assertEqual(out["badJsonStatus"], 400)
        self.assertEqual(out["badKeyStatus"], 400)
        self.assertEqual(out["badHashStatus"], 400)
        self.assertEqual(out["notFoundStatus"], 404)
        self.assertEqual(
            out["verifyMissingBody"],
            {
                "ok": True,
                "active": False,
                "revoked": False,
                "bound": False,
                "bound_devices": 0,
                "max_devices": 0,
                "reason": "not_found",
            },
        )
        self.assertEqual(out["noSignStatus"], 503)
        self.assertFalse(out["verifyBeforeBindBody"]["bound"])
        self.assertEqual(out["act1Status"], 200)
        self.assertTrue(out["act1Body"]["ok"])
        self.assertEqual(out["act1Body"]["tier"], "pro")
        self.assertEqual(out["act1Body"]["bound_devices"], 1)
        self.assertEqual(out["act1Body"]["max_devices"], 2)
        self.assertEqual(out["act1Body"]["expires_at"], 0)
        self.assertTrue(out["sigOk"])
        self.assertEqual(
            out["verifyDev1Body"],
            {
                "ok": True,
                "active": True,
                "revoked": False,
                "bound": True,
                "bound_devices": 1,
                "max_devices": 2,
                "reason": "ok",
            },
        )
        self.assertEqual(
            out["verifyDev2BeforeBody"],
            {
                "ok": True,
                "active": False,
                "revoked": False,
                "bound": False,
                "bound_devices": 1,
                "max_devices": 2,
                "reason": "device_mismatch",
            },
        )
        self.assertEqual(out["act1AgainStatus"], 200)
        self.assertEqual(out["act1AgainBound"], 1)
        self.assertEqual(out["act2Status"], 200)
        self.assertEqual(out["act2Bound"], 2)
        self.assertEqual(out["act3Status"], 409)
        self.assertEqual(out["act3Body"]["error"], "device_limit_reached")
        self.assertEqual(out["act3Body"]["bound_devices"], 2)
        self.assertEqual(out["actExpiredStatus"], 403)
        self.assertEqual(out["actExpiredBody"]["error"], "license_expired")
        self.assertFalse(out["verExpiredBody"]["active"])
        self.assertTrue(out["verExpiredBody"]["expired"])
        self.assertEqual(out["verExpiredBody"]["reason"], "expired")
        self.assertEqual(out["actRevokedStatus"], 403)
        self.assertEqual(out["actRevokedBody"]["error"], "license_revoked")
        self.assertIn("fraud", out["actRevokedBody"]["message"])
        self.assertEqual(
            out["verRevokedBody"],
            {
                "ok": True,
                "active": False,
                "revoked": True,
                "bound": True,
                "bound_devices": 2,
                "max_devices": 2,
                "reason": "fraud",
            },
        )
        self.assertEqual(out["rlStatuses"], [200, 200, 429, 200])
        self.assertIsNotNone(out["rlRetryAfter"])
        self.assertIn("Total: <code>2</code>", out["listNoListText"])
        self.assertIn("nolist-a", out["listNoListText"])
        self.assertIn("nolist-b", out["listNoListText"])

    def test_github_draft_release_fallback_e2e_and_corrupt_fail_closed(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import {{ createLicenseManager }} from {json.dumps(WORKER.as_uri())};

            const {{ privateKey, publicKey }} = crypto.generateKeyPairSync('ed25519');
            const pkcs8B64 = privateKey.export({{ type: 'pkcs8', format: 'der' }}).toString('base64');

            // In-memory mock of GitHub Releases + Assets API
            let release = null;
            let nextAssetId = 100;
            const assetContents = new Map();
            const ghCalls = [];

            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = (init.method || 'GET').toUpperCase();
              ghCalls.push({{ method, url: u }});

              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases?per_page=100')) {{
                return new Response(JSON.stringify(release ? [release] : []), {{ status: 200 }});
              }}
              if (method === 'POST' && u.endsWith('/repos/tekocheng/telegram-artifact/releases')) {{
                const payload = JSON.parse(init.body);
                release = {{
                  id: 501,
                  tag_name: payload.tag_name,
                  draft: payload.draft,
                  upload_url: 'https://uploads.github.com/repos/tekocheng/telegram-artifact/releases/501/assets{{?name,label}}',
                  assets: [],
                }};
                return new Response(JSON.stringify(release), {{ status: 201 }});
              }}
              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/')) {{
                const id = Number(u.split('/').pop());
                return new Response(assetContents.get(id) || '', {{ status: 200 }});
              }}
              if (method === 'DELETE' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/')) {{
                const id = Number(u.split('/').pop());
                if (release) release.assets = release.assets.filter((a) => a.id !== id);
                assetContents.delete(id);
                return new Response(null, {{ status: 204 }});
              }}
              if (method === 'POST' && u.startsWith('https://uploads.github.com/repos/tekocheng/telegram-artifact/releases/501/assets?name=licenses')) {{
                const name = decodeURIComponent(u.split('?name=')[1]);
                nextAssetId += 1;
                assetContents.set(nextAssetId, String(init.body || ''));
                release.assets.push({{ id: nextAssetId, name }});
                return new Response(JSON.stringify({{ id: nextAssetId, name }}), {{ status: 201 }});
              }}
              return new Response('Not Found', {{ status: 404 }});
            }};

            // No KERNELAB_LICENSES binding -> uses GitHub Draft Release fallback
            const env = {{
              GH_TOKEN: 'ghp_test_token',
              LICENSE_ED25519_PRIVATE_KEY: pkcs8B64,
            }};
            const mgr = createLicenseManager();
            const nowMs = 1766022000 * 1000;
            const dev1 = 'a'.repeat(64);

            const genView = await mgr.handleLicenseCommand('genkey', 'gh-buyer', env, nowMs);
            const key = genView.text.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];

            const act1 = await mgr.handleLicenseApiRequest(
              new Request('https://w.example/api/license/activate', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{ license_key: key, device_hash: dev1, app_version: '1.2.0' }}),
              }}),
              env,
              nowMs + 1000
            );
            const act1Body = await act1.json();

            const uploadsBeforeIdempotent = ghCalls.filter((c) => c.url.includes('uploads.github.com')).length;
            const act1Repeat = await mgr.handleLicenseApiRequest(
              new Request('https://w.example/api/license/activate', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{ license_key: key, device_hash: dev1, app_version: '1.2.0' }}),
              }}),
              env,
              nowMs + 2000
            );
            const uploadsAfterIdempotent = ghCalls.filter((c) => c.url.includes('uploads.github.com')).length;

            // Corrupt JSON must fail closed (503) and NOT overwrite assetContent
            const latestId = release.assets[0].id;
            const savedGoodJson = assetContents.get(latestId);
            assetContents.set(latestId, '{{corrupt-json');
            const corruptRes = await mgr.handleLicenseApiRequest(
              new Request('https://w.example/api/license/activate', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{ license_key: key, device_hash: dev1 }}),
              }}),
              env,
              nowMs + 3000
            );
            const uploadsAfterCorrupt = ghCalls.filter((c) => c.url.includes('uploads.github.com')).length;

            console.log(JSON.stringify({{
              draftTag: release && release.tag_name,
              draftFlag: release && release.draft,
              genStoreLabel: genView.text.includes('GitHub Draft (tekocheng/telegram-artifact)'),
              act1Status: act1.status,
              act1Bound: act1Body.bound_devices,
              act1RepeatStatus: act1Repeat.status,
              uploadsBeforeIdempotent,
              uploadsAfterIdempotent,
              corruptStatus: corruptRes.status,
              uploadsAfterCorrupt,
              savedHasKey: savedGoodJson.includes(key),
            }}));
            """
        )

        self.assertEqual(out["draftTag"], "kernelab-pro-licenses")
        self.assertTrue(out["draftFlag"])
        self.assertTrue(out["genStoreLabel"])
        self.assertEqual(out["act1Status"], 200)
        self.assertEqual(out["act1Bound"], 1)
        self.assertEqual(out["act1RepeatStatus"], 200)
        self.assertEqual(out["uploadsBeforeIdempotent"], out["uploadsAfterIdempotent"])
        self.assertEqual(out["corruptStatus"], 503)
        self.assertEqual(out["uploadsAfterCorrupt"], out["uploadsAfterIdempotent"])
        self.assertTrue(out["savedHasKey"])

    def test_github_draft_upload_failure_preserves_existing_keys_and_kv_list_uses_metadata(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import {{ createLicenseManager }} from {json.dumps(WORKER.as_uri())};

            const {{ privateKey }} = crypto.generateKeyPairSync('ed25519');
            const pkcs8B64 = privateKey.export({{ type: 'pkcs8', format: 'der' }}).toString('base64');

            // 1. GitHub Draft upload 503 failure must NOT delete existing licenses asset
            let release = {{
              id: 601,
              tag_name: 'kernelab-pro-licenses',
              draft: true,
              upload_url: 'https://uploads.github.com/repos/tekocheng/telegram-artifact/releases/601/assets{{?name,label}}',
              assets: [],
            }};
            let nextAssetId = 200;
            const assetContents = new Map();
            let failUploads = false;

            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = (init.method || 'GET').toUpperCase();
              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases?per_page=100')) {{
                return new Response(JSON.stringify([release]), {{ status: 200 }});
              }}
              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/')) {{
                const id = Number(u.split('/').pop());
                return new Response(assetContents.get(id) || '', {{ status: 200 }});
              }}
              if (method === 'DELETE' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/')) {{
                const id = Number(u.split('/').pop());
                release.assets = release.assets.filter((a) => a.id !== id);
                assetContents.delete(id);
                return new Response(null, {{ status: 204 }});
              }}
              if (method === 'POST' && u.startsWith('https://uploads.github.com/')) {{
                if (failUploads) {{
                  return new Response('Service Unavailable', {{ status: 503 }});
                }}
                const name = decodeURIComponent(u.split('?name=')[1]);
                nextAssetId += 1;
                assetContents.set(nextAssetId, String(init.body || ''));
                release.assets.push({{ id: nextAssetId, name }});
                return new Response(JSON.stringify({{ id: nextAssetId, name }}), {{ status: 201 }});
              }}
              return new Response('Not Found', {{ status: 404 }});
            }};

            const ghEnv = {{ GH_TOKEN: 'ghp_test', LICENSE_ED25519_PRIVATE_KEY: pkcs8B64 }};
            const mgr = createLicenseManager();
            const nowMs = 1766022000 * 1000;
            const gen1 = await mgr.handleLicenseCommand('genkey', 'buyer-1', ghEnv, nowMs);
            const key1 = gen1.text.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];

            // Now fail all uploads -> genkey 2 fails, but key1 is still intact in store!
            failUploads = true;
            let gen2Err = '';
            try {{
              await mgr.handleLicenseCommand('genkey', 'buyer-2', ghEnv, nowMs + 1000);
            }} catch (err) {{
              gen2Err = String(err && err.message ? err.message : err);
            }}
            const infoAfterFail = await mgr.handleLicenseCommand('keyinfo', key1, ghEnv, nowMs + 2000);

            // 2. KV listkeys uses metadata and makes 0 kv.get() calls
            const kvMap = new Map();
            const kvMeta = new Map();
            let kvGetCalls = 0;
            const kv = {{
              async get(k) {{ kvGetCalls += 1; return kvMap.has(k) ? kvMap.get(k) : null; }},
              async put(k, v, opts) {{ kvMap.set(k, v); if (opts && opts.metadata) kvMeta.set(k, opts.metadata); }},
              async list({{ prefix = '' }} = {{}}) {{
                return {{
                  keys: [...kvMap.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({{ name, metadata: kvMeta.get(name) }})),
                  list_complete: true,
                }};
              }},
            }};
            const kvEnv = {{ KERNELAB_LICENSES: kv, LICENSE_ED25519_PRIVATE_KEY: pkcs8B64 }};
            await mgr.handleLicenseCommand('genkey', 'meta-a', kvEnv, nowMs);
            await mgr.handleLicenseCommand('genkey', 'meta-b', kvEnv, nowMs + 1000);
            kvGetCalls = 0;
            const listView = await mgr.handleLicenseCommand('listkeys', '', kvEnv, nowMs + 2000);

            console.log(JSON.stringify({{
              gen2Failed: gen2Err.includes('503') || gen2Err.includes('Failed'),
              key1StillReadable: infoAfterFail.text.includes(key1) && infoAfterFail.text.includes('buyer-1'),
              remainingAssetCount: release.assets.length,
              kvGetCallsDuringList: kvGetCalls,
              listHasBoth: listView.text.includes('meta-a') && listView.text.includes('meta-b'),
            }}));
            """
        )
        self.assertTrue(out["gen2Failed"])
        self.assertTrue(out["key1StillReadable"])
        self.assertEqual(out["remainingAssetCount"], 1)
        self.assertEqual(out["kvGetCallsDuringList"], 0)
        self.assertTrue(out["listHasBoth"])

    def test_telegram_admin_license_commands_auth_and_lifecycle(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import worker from {json.dumps(WORKER.as_uri())};

            const {{ privateKey, publicKey }} = crypto.generateKeyPairSync('ed25519');
            const pkcs8B64 = privateKey.export({{ type: 'pkcs8', format: 'der' }}).toString('base64');

            const map = new Map();
            const kv = {{
              async get(k) {{ return map.has(k) ? map.get(k) : null; }},
              async put(k, v) {{ map.set(k, String(v)); }},
              async delete(k) {{ map.delete(k); }},
              async list({{ prefix = '' }} = {{}}) {{
                return {{
                  keys: [...map.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({{ name }})),
                  list_complete: true,
                }};
              }},
            }};

            const tgSent = [];
            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              if (u.includes('/sendMessage')) {{
                tgSent.push(JSON.parse(init.body));
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec_lic',
              ALLOWED_USER_IDS: '777',
              KERNELAB_LICENSES: kv,
              LICENSE_ED25519_PRIVATE_KEY: pkcs8B64,
            }};

            const sendCmd = (userId, text) =>
              worker.fetch(
                new Request('https://w.example/', {{
                  method: 'POST',
                  headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec_lic' }},
                  body: JSON.stringify({{ message: {{ from: {{ id: userId }}, chat: {{ id: userId }}, text }} }}),
                }}),
                env
              );

            // Unauthorized user gets zero replies and zero KV writes
            await sendCmd(999, '/genkey hacker');
            await sendCmd(999, `/signkey ${{'f'.repeat(64)}} hacker`);
            await sendCmd(999, '/listkeys');
            const sentAfterUnauth = tgSent.length;
            const kvSizeAfterUnauth = map.size;

            // /help mentions license admin commands
            await sendCmd(777, '/help');
            const helpMsg = tgSent[tgSent.length - 1].text;

            // /genkey with note and quota
            await sendCmd(777, '/genkey budi order-42 3');
            const genMsg = tgSent[tgSent.length - 1].text;
            const genKey = genMsg.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];

            // /signkey issues key + signed offline token directly
            const devHash = 'c3d4e5f6'.repeat(8);
            await sendCmd(777, `/signkey ${{devHash}} offline-user`);
            const signMsg = tgSent[tgSent.length - 1].text;
            const signedKey = signMsg.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];
            const tokenMatch = signMsg.match(/KLAB1\\.[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+/);
            const offlineToken = tokenMatch ? tokenMatch[0] : '';

            const b64uDecode = (s) => {{
              const std = s.replace(/-/g, '+').replace(/_/g, '/');
              return Buffer.from(std + (std.length % 4 ? '='.repeat(4 - (std.length % 4)) : ''), 'base64');
            }};
            const tParts = offlineToken.split('.');
            const offlinePayload = b64uDecode(tParts[1]).toString('utf8');
            const offlineSigValid = crypto.verify(null, Buffer.from(offlinePayload, 'utf8'), publicKey, b64uDecode(tParts[2]));

            // /keyinfo on signedKey
            await sendCmd(777, `/keyinfo ${{signedKey}}`);
            const infoBeforeReset = tgSent[tgSent.length - 1].text;

            // /resetkey clears bound device and lets buyer re-activate on a new phone
            await sendCmd(777, `/resetkey ${{signedKey}}`);
            const resetMsg = tgSent[tgSent.length - 1].text;

            await sendCmd(777, `/keyinfo ${{signedKey}}`);
            const infoAfterReset = tgSent[tgSent.length - 1].text;

            const newPhoneHash = '99887766'.repeat(8);
            const reactRes = await worker.fetch(
              new Request('https://w.example/api/license/activate', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{ license_key: signedKey, device_hash: newPhoneHash, app_version: '1.2.0' }}),
              }}),
              env
            );
            const reactBody = await reactRes.json();

            // /revokekey marks revoked with reason
            await sendCmd(777, `/revokekey ${{genKey}} refunded buyer`);
            const revokeMsg = tgSent[tgSent.length - 1].text;

            await sendCmd(777, `/keyinfo ${{genKey}}`);
            const infoAfterRevoke = tgSent[tgSent.length - 1].text;

            // /listkeys summary
            await sendCmd(777, '/listkeys');
            const listMsg = tgSent[tgSent.length - 1].text;

            // Seed 16 more keys to verify latest-15 cap in /listkeys
            for (let i = 0; i < 16; i += 1) {{
              await sendCmd(777, `/genkey bulk-${{i}}`);
            }}
            await sendCmd(777, '/listkeys');
            const listCappedMsg = tgSent[tgSent.length - 1].text;

            // Bad argument error handling
            await sendCmd(777, '/signkey bad-hash');
            const badSignMsg = tgSent[tgSent.length - 1].text;
            await sendCmd(777, '/keyinfo KLAB-AAAA-BBBB-CCCC-DDDD');
            const missingInfoMsg = tgSent[tgSent.length - 1].text;

            console.log(JSON.stringify({{
              sentAfterUnauth,
              kvSizeAfterUnauth,
              helpMsg,
              genMsg,
              genKey,
              signMsg,
              signedKey,
              offlinePayload,
              offlineSigValid,
              infoBeforeReset,
              resetMsg,
              infoAfterReset,
              reactStatus: reactRes.status,
              reactBound: reactBody.bound_devices,
              revokeMsg,
              infoAfterRevoke,
              listMsg,
              listCappedMsg,
              badSignMsg,
              missingInfoMsg,
            }}));
            """
        )

        self.assertEqual(out["sentAfterUnauth"], 0)
        self.assertEqual(out["kvSizeAfterUnauth"], 0)
        for cmd in ("/genkey", "/signkey", "/keyinfo", "/resetkey", "/revokekey", "/listkeys"):
            self.assertIn(cmd, out["helpMsg"])
        self.assertIn("0/3", out["genMsg"])
        self.assertIn("budi order-42", out["genMsg"])
        self.assertTrue(out["offlineSigValid"])
        self.assertIn(f"|{out['signedKey']}|pro|{'c3d4e5f6' * 8}|", out["offlinePayload"])
        self.assertIn("1/2", out["infoBeforeReset"])
        self.assertIn("c3d4e5f6c3...d4e5f6", out["infoBeforeReset"])
        self.assertIn("1 -&gt; 0/2", out["resetMsg"])
        self.assertIn("0/2", out["infoAfterReset"])
        self.assertEqual(out["reactStatus"], 200)
        self.assertEqual(out["reactBound"], 1)
        self.assertIn("refunded buyer", out["revokeMsg"])
        self.assertIn("REVOKED", out["infoAfterRevoke"])
        self.assertIn("refunded buyer", out["infoAfterRevoke"])
        self.assertIn("Total: <code>2</code>", out["listMsg"])
        self.assertIn("Active: <code>1</code>", out["listMsg"])
        self.assertIn("Bound: <code>1</code>", out["listMsg"])
        self.assertIn("Revoked: <code>1</code>", out["listMsg"])
        self.assertIn("Total: <code>18</code>", out["listCappedMsg"])
        self.assertIn("Latest 15 of 18:", out["listCappedMsg"])
        self.assertIn("Invalid device_hash", out["badSignMsg"])
        self.assertIn("not found", out["missingInfoMsg"])

    def test_android_token_verify_edge_cases_rfc8032_and_gh_redirects(self) -> None:
        out = self.run_node(
            f"""
            import crypto from 'node:crypto';
            import {{
              createLicenseManager,
              buildCanonicalPayload,
              parseEd25519PrivateKeyToPkcs8,
              extractLicenseKeyFromToken,
            }} from {json.dumps(WORKER.as_uri())};

            // 1. RFC 8032 Section 7.1 TEST 1 byte-for-byte Ed25519 parity
            const rfcSeedHex = '9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60';
            const rfcExpectedSig =
              'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155' +
              '5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b';
            const rfcPkcs8 = parseEd25519PrivateKeyToPkcs8(rfcSeedHex);
            const rfcKey = await globalThis.crypto.subtle.importKey('pkcs8', rfcPkcs8, {{ name: 'Ed25519' }}, false, ['sign']);
            const rfcSigHex = Buffer.from(
              await globalThis.crypto.subtle.sign('Ed25519', rfcKey, new Uint8Array(0))
            ).toString('hex');

            // 2. issuedAt = 0 falls back to positive Unix timestamp (Rust requires > 0)
            const dev1 = 'a'.repeat(64);
            const dev2 = 'b'.repeat(64);
            const payloadIssuedZero = buildCanonicalPayload({{
              licenseKey: 'KLAB-AAAA-BBBB-CCCC-DDDD',
              deviceHash: dev1,
              issuedAt: 0,
            }});
            const issuedZeroVal = Number(payloadIssuedZero.split('|')[4]);

            // 3. KV setup for Android /verify token flow + non-string JSON + 48-byte garbage key + boundary expiry
            const {{ privateKey }} = crypto.generateKeyPairSync('ed25519');
            const seedHex = privateKey.export({{ type: 'pkcs8', format: 'der' }}).subarray(16).toString('hex');
            const map = new Map();
            const kv = {{
              async get(k) {{ return map.has(k) ? map.get(k) : null; }},
              async put(k, v) {{ map.set(k, String(v)); }},
              async list({{ prefix = '' }} = {{}}) {{
                return {{ keys: [...map.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({{ name }})), list_complete: true }};
              }},
            }};
            const env = {{ KERNELAB_LICENSES: kv, LICENSE_ED25519_PRIVATE_KEY: seedHex }};
            const mgr = createLicenseManager({{ rateLimitMaxPerIp: 100, rateLimitMaxPerKey: 100 }});
            const nowMs = 1766003600 * 1000;

            const gen = await mgr.handleLicenseCommand('genkey', 'android-client', env, nowMs);
            const key = gen.text.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];

            const post = (path, body, e = env, t = nowMs) =>
              mgr.handleLicenseApiRequest(
                new Request(`https://w.example${{path}}`, {{
                  method: 'POST',
                  headers: {{ 'Content-Type': 'application/json' }},
                  body: typeof body === 'string' ? body : JSON.stringify(body),
                }}),
                e,
                t
              );

            const actRes = await post('/api/license/activate', {{ license_key: key, device_hash: dev1, app_version: '1.2.0' }});
            const actBody = await actRes.json();

            // Android LicenseManager.kt sends {{ token, device_hash, app_version }} without license_key
            const verTokenOk = await post('/api/license/verify', {{ token: actBody.token, device_hash: dev1, app_version: '1.2.0' }});
            const verTokenOkBody = await verTokenOk.json();

            // Malformed token rejected with 400
            const verTokenBad = await post('/api/license/verify', {{ token: 'KLAB1.not-valid.sig', device_hash: dev1 }});

            // After revoke, Android {{ token, device_hash }} receives revoked: true + reason
            await mgr.handleLicenseCommand('revokekey', `${{key}} chargeback`, env, nowMs + 1000);
            const verTokenRevoked = await post('/api/license/verify', {{ token: actBody.token, device_hash: dev1, app_version: '1.2.0' }});
            const verTokenRevokedBody = await verTokenRevoked.json();

            // Non-string JSON objects with non-callable toString must NOT throw (return clean 400)
            const weirdAct1 = await post('/api/license/activate', {{ license_key: {{ toString: 1 }}, device_hash: dev1 }});
            const weirdAct2 = await post('/api/license/activate', {{ license_key: key, device_hash: {{ toString: 1 }} }});
            const weirdAct3 = await post('/api/license/activate', {{ license_key: key, device_hash: dev1, app_version: {{ toString: 1 }} }});
            const weirdVer1 = await post('/api/license/verify', {{ token: {{ toString: 1 }}, device_hash: dev1 }});
            const oversized = await post('/api/license/activate', JSON.stringify({{ license_key: key, device_hash: dev1, pad: 'x'.repeat(20000) }}));

            // 48-byte garbage base64 key must fail BEFORE mutating KV in both /activate and /signkey
            const bad48B64 = Buffer.alloc(48, 0xaa).toString('base64');
            const badEnv = {{ KERNELAB_LICENSES: kv, LICENSE_ED25519_PRIVATE_KEY: bad48B64 }};
            const genClean = await mgr.handleLicenseCommand('genkey', 'clean-slot', env, nowMs);
            const cleanKey = genClean.text.match(/KLAB-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}-[A-Z0-9]{{4}}/)[0];
            const badSignAct = await post('/api/license/activate', {{ license_key: cleanKey, device_hash: dev2 }}, badEnv, nowMs);
            const recAfterBadAct = JSON.parse(await kv.get(`lic:${{cleanKey}}`));
            const mapSizeBeforeBadSignCmd = map.size;
            const badSignCmd = await mgr.handleLicenseCommand('signkey', `${{dev2}} nope`, badEnv, nowMs);
            const mapSizeAfterBadSignCmd = map.size;

            // Exact expiration boundary: nowSec === expires_at is VALID (matches rust-core), nowSec === expires_at + 1 is EXPIRED
            const bndKey = 'KLAB-BNDY-TEST-0001-0002';
            await kv.put(`lic:${{bndKey}}`, JSON.stringify({{
              key: bndKey, tier: 'pro', note: '', max_devices: 2, devices: [dev1],
              created_at: 1766000000, updated_at: 1766000000, expires_at: 1766003600, revoked: false,
            }}));
            const verAtExact = await (await post('/api/license/verify', {{ license_key: bndKey, device_hash: dev1 }}, env, 1766003600 * 1000)).json();
            const verOneSecAfter = await (await post('/api/license/verify', {{ license_key: bndKey, device_hash: dev1 }}, env, 1766003601 * 1000)).json();

            // 4. GitHub Draft Release asset 302 redirect strips Authorization, blocks SSRF, and retries transient 502 upload
            let ghRelease = {{
              id: 700,
              tag_name: 'kernelab-pro-licenses',
              draft: true,
              upload_url: 'https://uploads.github.com/repos/tekocheng/telegram-artifact/releases/700/assets{{?name,label}}',
              assets: [{{ id: 701, name: 'licenses.json' }}],
            }};
            let redirectAuthHeader = 'UNSET';
            let uploadAttempts = 0;
            let redirectTarget = 'https://objects.githubusercontent.com/pre-signed-blob?sig=abc';
            const seededAsset = JSON.stringify({{
              v: 1,
              updated_at: '2026-01-01T00:00:00Z',
              keys: {{
                [cleanKey]: {{
                  key: cleanKey, tier: 'pro', note: 'gh-redir', max_devices: 2, devices: [],
                  created_at: 1766000000, updated_at: 1766000000, expires_at: 0, revoked: false,
                }},
              }},
            }});

            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = (init.method || 'GET').toUpperCase();
              const hdrs = new Headers(init.headers || {{}});
              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases?per_page=100')) {{
                return new Response(JSON.stringify([ghRelease]), {{ status: 200 }});
              }}
              if (method === 'GET' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/701')) {{
                return new Response(null, {{ status: 302, headers: {{ Location: redirectTarget }} }});
              }}
              if (method === 'GET' && u.startsWith('https://objects.githubusercontent.com/')) {{
                redirectAuthHeader = hdrs.get('Authorization');
                return new Response(seededAsset, {{ status: 200 }});
              }}
              if (method === 'DELETE' && u.includes('/repos/tekocheng/telegram-artifact/releases/assets/')) {{
                return new Response(null, {{ status: 204 }});
              }}
              if (method === 'POST' && u.startsWith('https://uploads.github.com/')) {{
                uploadAttempts += 1;
                if (uploadAttempts === 1) {{
                  return new Response('Bad Gateway', {{ status: 502 }});
                }}
                return new Response(JSON.stringify({{ id: 702, name: 'licenses.json' }}), {{ status: 201 }});
              }}
              return new Response('Not Found', {{ status: 404 }});
            }};

            const ghEnv = {{ GH_TOKEN: 'ghp_secret_redirect_test', LICENSE_ED25519_PRIVATE_KEY: seedHex }};
            const ghAct = await post('/api/license/activate', {{ license_key: cleanKey, device_hash: dev1 }}, ghEnv, nowMs);

            // SSRF redirect must be blocked (returns 503 store_unavailable)
            redirectTarget = 'http://127.0.0.1/secret';
            const ssrfRes = await post('/api/license/verify', {{ license_key: cleanKey, device_hash: dev1 }}, ghEnv, nowMs);

            console.log(JSON.stringify({{
              rfcMatch: rfcSigHex === rfcExpectedSig,
              issuedZeroPositive: issuedZeroVal > 0,
              extractedKey: extractLicenseKeyFromToken(actBody.token),
              expectedKey: key,
              verTokenOkStatus: verTokenOk.status,
              verTokenOkBody,
              verTokenBadStatus: verTokenBad.status,
              verTokenRevokedStatus: verTokenRevoked.status,
              verTokenRevokedBody,
              weirdStatuses: [weirdAct1.status, weirdAct2.status, weirdAct3.status, weirdVer1.status, oversized.status],
              badSignActStatus: badSignAct.status,
              dev2Leaked: recAfterBadAct.devices.includes(dev2),
              badSignCmdError: badSignCmd.text.startsWith('Error:'),
              signCmdLeakedKey: mapSizeAfterBadSignCmd !== mapSizeBeforeBadSignCmd,
              verAtExact,
              verOneSecAfter,
              ghActStatus: ghAct.status,
              redirectAuthHeader,
              uploadAttempts,
              ssrfStatus: ssrfRes.status,
            }}));
            """
        )

        self.assertTrue(out["rfcMatch"])
        self.assertTrue(out["issuedZeroPositive"])
        self.assertEqual(out["extractedKey"], out["expectedKey"])
        self.assertEqual(out["verTokenOkStatus"], 200)
        self.assertTrue(out["verTokenOkBody"]["active"])
        self.assertFalse(out["verTokenOkBody"]["revoked"])
        self.assertEqual(out["verTokenOkBody"]["bound_devices"], 1)
        self.assertEqual(out["verTokenOkBody"]["reason"], "ok")
        self.assertEqual(out["verTokenBadStatus"], 400)
        self.assertEqual(out["verTokenRevokedStatus"], 200)
        self.assertTrue(out["verTokenRevokedBody"]["revoked"])
        self.assertFalse(out["verTokenRevokedBody"]["active"])
        self.assertEqual(out["verTokenRevokedBody"]["reason"], "chargeback")
        self.assertEqual(out["weirdStatuses"], [400, 400, 403, 400, 413])
        self.assertEqual(out["badSignActStatus"], 503)
        self.assertFalse(out["dev2Leaked"])
        self.assertTrue(out["badSignCmdError"])
        self.assertFalse(out["signCmdLeakedKey"])
        self.assertTrue(out["verAtExact"]["active"])
        self.assertEqual(out["verAtExact"]["reason"], "ok")
        self.assertFalse(out["verOneSecAfter"]["active"])
        self.assertTrue(out["verOneSecAfter"]["expired"])
        self.assertEqual(out["verOneSecAfter"]["reason"], "expired")
        self.assertEqual(out["ghActStatus"], 200)
        self.assertIsNone(out["redirectAuthHeader"])
        self.assertEqual(out["uploadAttempts"], 2)
        self.assertEqual(out["ssrfStatus"], 503)

    def test_license_repo_resolution_defaults_to_telegram_repo(self) -> None:
        out = self.run_node(
            f"""
            import {{
              DEFAULT_LICENSE_REPO,
              licenseRepoFromEnv,
            }} from {json.dumps(str(ROOT / "bot" / "src" / "license.js"))};

            console.log(JSON.stringify({{
              defaultRepo: DEFAULT_LICENSE_REPO,
              emptyEnv: licenseRepoFromEnv({{}}),
              telegramEnv: licenseRepoFromEnv({{ TELEGRAM_REPO: 'tekocheng/custom-tg' }}),
              explicitOverride: licenseRepoFromEnv({{
                TELEGRAM_REPO: 'tekocheng/custom-tg',
                KERNELAB_LICENSE_REPO: 'tekocheng/custom-lic',
              }}),
              normalizedUrl: licenseRepoFromEnv({{
                KERNELAB_LICENSE_REPO: 'https://github.com/tekocheng/custom-lic.git',
              }}),
            }}));
            """
        )

        self.assertEqual(out["defaultRepo"], "tekocheng/telegram-artifact")
        self.assertEqual(out["emptyEnv"], "tekocheng/telegram-artifact")
        self.assertEqual(out["telegramEnv"], "tekocheng/custom-tg")
        self.assertEqual(out["explicitOverride"], "tekocheng/custom-lic")
        self.assertEqual(out["normalizedUrl"], "tekocheng/custom-lic")


if __name__ == "__main__":
    unittest.main()
