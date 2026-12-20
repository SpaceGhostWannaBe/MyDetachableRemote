# PlayStation 5: pairing, wake-up and rest mode (Remote Play protocol)

Reference for `tvcommander/drivers/remoteplay.py`.
The protocol isn't documented by Sony; it was read from the open-source pyremoteplay project
(github.com/ktnrg45/pyremoteplay, GPL-3.0, archived 2025), which follows chiaki. Only what's needed
for pairing, wake-up and rest mode is implemented here (no video streaming).

## Status (DDP, no login): see `ddp.py`
UDP to the console's 9302 (PS5) / 987 (PS4), sent **from port 9303** (the PS5 ignores other ports).

## 1. PSN account ID (the user signs in at Sony; we never see the password)
1. User opens, in their own browser:
   `https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/authorize?service_entity=urn:service-entity:psn&response_type=code&client_id=ba495a24-818c-472b-b12d-ff231c1b5745&redirect_uri=https://remoteplay.dl.playstation.net/remoteplay/redirect&scope=psn:clientapp&request_locale=en_US&ui=pr&service_logo=ps&layout_type=popup&smcid=remoteplay&prompt=always&PlatformPrivacyWs1=minimal&no_captcha=true&`
2. After signing in the browser lands on `https://remoteplay.dl.playstation.net/remoteplay/redirect?code=...`;
   the user pastes that URL into the app.
3. POST `https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/token`, form body
   `grant_type=authorization_code&code=<code>&redirect_uri=<redirect>&`, HTTP Basic auth with the
   Remote Play app's client id and secret (`bXZhaVprUnNBc0kxSUJrWQ==` base64-decoded) → `access_token`.
4. GET `<token url>/<access_token>` with the same Basic auth → JSON with `user_id` (decimal string).
5. Account ID = base64( user_id as 8-byte **little-endian** integer ). Keep only this; discard the token.

## 2. Pairing ("Link Device", PIN shown on the PS5)
- UDP `SRC3` to console:9295 → expect a reply starting `RES3` (console is in link mode).
- nonce = 16 random bytes.
- key0[i] = REG0[i] for i<16, then key0[12..15] ^= PIN as big-endian uint32.
- key1[i] = ((nonce[i] ^ REG1[i]) - 45 + i) mod 256.
- payload = 'A'*199 + key1[8:16] + 'A'*194 + key1[0:8] + 'A'*71   (480 bytes; 'A' = 0x41)
- cipher = SessionCipher(key0, nonce)  (see below), plaintext
  `Client-Type: dabfa2ec873de5839bee8d3f4c0239c4282c07c25c6077a2931afcf0adc0d34f\r\nNp-AccountId: <account id>\r\n`
  encrypted with counter 0 and appended to the payload.
- TCP to console:9295, send (malformed on purpose, as the official app does):
  `POST /sie/ps5/rp/sess/rgst HTTP/1.1\r\n HTTP/1.1\r\nHOST: 10.0.2.15\r\nUser-Agent: remoteplay Windows\r\nConnection: close\r\nContent-Length: <n>\r\nRP-Version: 1.0\r\n\r\n` + payload
- Reply `200 OK`: the bytes after the last `\r\n` decrypt (cipher counter 0, decrypt side) to lines
  `Key: Value`, including `PS5-RegistKey` (hex text) and `RP-Key` (32 hex chars). Store both.

## SessionCipher (AES-128-CFB, segment 128)
- IV(counter) = HMAC-SHA256(key=HMAC_PS5, msg = nonce + counter as 8-byte big-endian)[0:16]
- Each message uses a fresh CFB cipher with IV(counter); encrypt and decrypt counters start at 0
  and advance by one per message.

## 3. Wake from rest mode
UDP from port 9303 to console:9302:
`WAKEUP * HTTP/1.1\nuser-credential:<C>\nclient-type:vr\nauth-type:R\nmodel:w\napp-type:r\ndevice-discovery-protocol-version:00030010\n`
where C = decimal string of int(bytes.fromhex(RegistKey).decode(), 16).

## 4. Rest mode (needs the console on)
1. HTTP GET `/sie/ps5/rp/sess/init` on :9295, headers `Host: <ip>:9295`, `User-Agent: remoteplay Windows`,
   `Connection: close`, `Content-Length: 0`, `RP-Registkey: <RegistKey>`, `Rp-Version: 1.0`
   → header `RP-Nonce` (base64, 16 bytes). Failure reason in `RP-Application-Reason`.
2. rp_nonce[i] = ((nonce[i] - 45 - i) ^ SES0[o0*16 + i]) mod 256, o0 = nonce[0] >> 3
   aes_key[i]  = (((rp_key[i] + 24 + i) ^ nonce[i]) ^ SES1[o7*16 + i]) mod 256, o7 = nonce[7] >> 3
   cipher = SessionCipher(aes_key, rp_nonce)
3. New TCP connection, GET `/sie/ps5/rp/sess/ctrl` with headers `Host`, `User-Agent`, `Connection: keep-alive`,
   `Content-Length: 0`, `RP-Auth`, `RP-Version: 1.0`, `RP-Did`, `RP-ControllerType: 3`, `RP-ClientType: 11`,
   `RP-OSType`, `RP-ConPath: 1`, `RP-StartBitrate`, `RP-StreamingType`, where (encrypt counters 0..4, base64):
   RP-Auth = enc(bytes.fromhex(RegistKey) + 8 zero bytes); RP-Did = enc(00 18 00 00 00 07 00 40 00 80 + 16 random + 6 zero);
   RP-OSType = enc("Win10.0.0" padded to 10 bytes); RP-StartBitrate = enc(4 zero bytes);
   RP-StreamingType = enc(stream type as 4-byte little-endian; 1).
   → 200 with `RP-Server-Type`. The same connection becomes the control channel.
4. Control messages: 8-byte header (payload length uint32 BE, type uint16 BE, 2 zero bytes) + payload
   encrypted with the next encrypt counter. Console sends SESSION_ID (0x33) when ready, heartbeats 0xFE
   (answer 0x1FE with payload 00 00 00 00 01 fe 00 00).
5. Send STANDBY (0x50, no payload). The console closes the connection and goes to rest mode.

## Key material (PS5), only the bytes the formulas read
HMAC_PS5 = 464687b349ca8ce859c5270f5d7a69d6
REG0 (REG_KEY_0_PS5[i*32+1], 16 bytes)  sha256 f2965cb8077d129d6761a197da313b631a14989d6da3153fa1edeecfa34d56de
REG1 (REG_KEY_1_PS5[i*32+8], 16 bytes)  sha256 2535d5e2e06e001f0135723f3cdc9364ce4dfd3fc2118f9fabd835ed731b9db3
SES0 (SESSION_KEY_0_PS5[o*112+i], o<32, i<16; 512 bytes) sha256 5fa8c0190035851fca08dc71edee9f0ac7f3a165c190345608fcf864d5e6ae50
SES1 (SESSION_KEY_1_PS5[o*112+i]; 512 bytes)               sha256 6b0abb2b8645a603fa069eaa4f167d390f43743ada89f8c772e2c73f49d74cf1
