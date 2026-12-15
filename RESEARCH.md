# Molly&Cody app — reverse engineering dell'API mobile Tuya

App: `and.mollycody.app01` v1.2.0 (versionCode 8), white-label Tuya ("Thing"/ThingClips SDK).
Credenziali dell'app: `secrets.env` (non versionato). Fonte: `com/thingclips/sample/BuildConfig.java` (classes12.dex) — appKey, secret, ttid in chiaro; `_DIALY` vuoti.

## Richieste
- Endpoint: `https://<host>/api.json` (host da `assets/thing_domains_v1/regions`, cifrato; EU atteso tipo `a1.tuyaeu.com`).
- Parametri (ThingApiParams, classes3): `a` (api), `v`, `clientId`, `ttid`, `lang`, `os`, `deviceId`, `appVersion`, `time`, `requestId`, `sid`, `et`, `chKey`, `sp`, `postData`, `sign`, ...
- `postData` cifrato AES-GCM (nonce appeso, base64) con chiave `JNICLibrary.getEncryptoKey(requestId, ecode|null)` quando `et` lo richiede.

## Firma (ThingApiSignManager.generateSignatureSdk, classes13)
1. Chiavi in whitelist: a, v, lat, lon, lang, deviceId, appVersion, ttid, isH5, h5Token, os, clientId, postData, time, requestId, et, n4h5, sid, chKey, sp.
2. Ordinate alfabeticamente, solo valori non vuoti; `postData` sostituito da `postDataMD5Hex(...)` (MD5 rimescolato, vedi sorgente).
3. Stringa `k=v||k=v||...`.
4. `ThingNetworkSecurity.doCommandNative(ctx, 1, bytes, null, mD)` → firma (nativa, libthing_security.so).

## Nativo (libthing_security.so, arm64)
- Init: `doCommandNative(ctx, 0, appSecret, appId, mD)`.
- Riferimenti a `assets/t_s.bmp` (presente, 22554 B) e `t_s_daily.bmp`; `getChKey`; `SignFileDecoder`; SHA256 del certificato dell'APK; mbedTLS. JNI registrate in `JNI_OnLoad` (RegisterNatives).
- Ipotesi (ricerche pubbliche sullo schema Tuya): HMAC-SHA256 con chiave `<certSHA256>_<bmpKey>_<appSecret>`. Da confermare.

## Protezioni dell'app (aggirate con Frida, `frida/hooks.js`)
- Licenza Google Play (PairIP, solo licensecheck): `com.pairip.licensecheck.LicenseClient.checkLicense/initializeLicenseCheck` → no-op. Avviato da un ContentProvider: serve spawn (`-f`).
- Anti-root/emulatore/hook: `com.thingclips.app.Dead` (ActivityLifecycleCallbacks.onActivityResumed) usa `com.thingclips.su.reverse.Su.c()`, `com.thingclips.emulator.reverse.Emulator.a()`, `com.thingclips.hook.reverse.Hook.a()`; dialog in `Dead.m()`. Config `is_root_exit_app` (PackConfig) = uscita forzata.
- Frida 17.32 rompe il bridge Java su questo AVD (API 30 x86_64): usare Frida 16.7.19 (`.venv16`, `/data/local/tmp/frida-server16`). Con `-q` serve `-t` per restare agganciati.
- Avvio completo: `frida/start.sh <nome-cattura>`.

## Prossimo passo (fase 1)
Emulatore con root + Frida: hook di `JNICLibrary.doCommandNative` (cmd 1: input/output firma), `getChKey`, `getEncryptoKey`; ricavare la chiave HMAC e confermare offline in Python. Poi login con account di test e lista case.

## Fase 1 — risultati (2026-12-15)
Verificato contro 122 firme e 200 chiavi catturate, e dal vivo con `mc_client.py selftest`:
- **Chiave di firma**: `and.mollycody.app01_<SHA256 cert AA:BB:..>_<bmpKey>_<appSecret>` (valori in `secrets.env`: MC_CERT_SHA256, MC_BMP_KEY). Trovata con scansione memoria del processo.
- **sign** = HMAC-SHA256(chiave, `k=v||...`) su parametri whitelisted, non vuoti, ordinati; `postData` sostituito da MD5 hex *del postData cifrato* rimescolato `[8:16]+[0:8]+[24:32]+[16:24]`.
- `ttid` effettivo nella firma = `sdk_international@<clientId>` (non quello di BuildConfig). `chKey` costante (MC_CHKEY), derivato nativamente dal clientId.
- **Chiave AES** = HMAC-SHA256(key=requestId, msg=chiave_firma[+"_"+ecode]).hex[:16] (ecode solo per richieste di sessione).
- **postData** (et=3) = base64(nonce12 || AES-128-GCM). **Risposta** = `{result: base64(nonce12||GCM), t, sign}`, sign = md5hex(`result=..||t=..||<chiaveAES>`), plaintext a volte gzip.
- Host: `https://a1-eu.mollycody.tech/api.json` (mobileApiUrl dal login). MQTT: `m1-eu.mollycody.tech`.
- Login email: `smartlife.m.user.username.token.get@2.0` → `smartlife.m.user.email.password.login@3.0`, passwd = hex(RSA-PKCS1v15(md5hex(password))) con publicKey/exponent del token.
- Case: `m.life.home.space.list@1.0`; dispositivi: `m.life.my.group.device.list@2.2 {gid}`.
- Protezioni app: PairIP licensecheck, anti-root `com.thingclips.app.Dead`, processo `:monitor` separato (serve `frida/runner.py` con spawn gating).
- **Login dal vivo OK** (`python3 mc_client.py login --email ...`): il login restituisce `mobileApiUrl=https://a1.tuyaeu.com`; le chiamate di sessione (case, dispositivi, cifrate con ecode) funzionano anche lì. → Fase 1 conclusa: GO tecnico.

## Integrazione (in questo repo privato)
L'integrazione HA basata sull'account vive qui: `custom_components/mollycody_feeder/`
(repo privato → le chiavi stanno in `app_keys.json`). La variante Tuya+locale è nel
repo **pubblico** `ha-mollycody-feeder`; i due sono separati apposta.
- `mc_api.py`: client async del protocollo (porta di `mc_client.py`); `app_keys.json` con l'identità dell'app.
- `meal_plan.py` + servizio `set_meal_plan` (DP 207), `feed` async con fallback cloud (`smartlife.m.device.dp.publish`).
- config flow (login account, reauth, scelta dispositivo).
- `tools/extract_keys/` (run.sh + extract.py + hooks.js): one-click per riestrarre e **verificare** le chiavi se un aggiornamento dell'app le cambia. Testato: riproduce le chiavi attuali.
- 13 test verdi (incl. vettori reali di firma/cifratura). Camera via account = da fare (P2P, serve il feeder reale).
- Vedi [README.md](README.md) per installazione, configurazione e uso.
