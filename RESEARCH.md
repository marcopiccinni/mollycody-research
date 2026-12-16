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

## Camera (audio/video + talk-back) — traccia di reversing per la fase 2

Scoperta chiave: il feeder NON usa un P2P proprietario da ricostruire da zero. Le
camere Tuya "IPC" usano **WebRTC con signalling su MQTT** (lo stack "jarvis"), e
questo protocollo è **già implementato, open source, in go2rtc** (`pkg/tuya`,
`internal/tuya`). go2rtc è anche il motore che fornisce il **talk-back nativo di
Home Assistant** (go2rtc è integrato in HA dal 2024.11; l'audio bidirezionale passa
da WebRTC con backchannel). Quindi l'obiettivo "talk-back compatibile con la feature
nativa di HA" = **rendere il feeder una sorgente go2rtc**.

### Cosa fa go2rtc per le camere Tuya (riferimento verificato dal codice)
Flusso "Smart API" (host `*.ismartlife.me`, quello che go2rtc raccomanda):
1. `POST /api/login/token` → `{token, publicKey, exponent, pbKey}`; password cifrata RSA con `pbKey`.
2. `POST /api/private/email/login` (o `/phone/login`) → `result.domain.{mobileMqttsUrl, mqttsPort}` (broker `ssl://host:port`).
3. `POST /api/jarvis/config` `{devId, clientTraceId}` → `skill` (codec), `auth`, `motoId`, `localKey`, `p2pConfig.ices` (ICE/TURN), `supportsWebrtc`, `audioAttributes` (`call_mode` 1=one-way/2=two-way, `hardware_capability` 1=mic/2=speaker).
4. `POST /api/jarvis/mqtt` → `{msid, password}`. clientId/username = `web_<msid>`; publish `/av/moto/moto_id/u/{deviceId}` (sostituendo `motoId`), subscribe `/av/u/<msid>`.
5. **WebRTC su MQTT** (envelope `{protocol, pv:"2.2", t, data:{header:{type,from,to,sessionid,moto_id}, msg}}`):
   - `offer` (protocol 302): audio `sendrecv` PRIMA del video `recvonly` (altrimenti Tuya manda SDP corrotto), righe `a=extmap` rimosse (il device accetta ≤8 KB di JSON), `token`=ICE servers.
   - `candidate` (302), `answer` in arrivo, `resolution` (312) per HD, `disconnect` (302).
   - H.264 → RTP sulle track normali. H.265 → DataChannel `fmp4Stream` (handshake `codec`/`start`/`recv`/`complete`, pacchetti RTP instradati per SSRC).
6. **Talk-back**: RTP sulla stessa m-line audio `sendrecv` dell'offer (nessun DataChannel in H.264). Packetizer Tuya specifico: payload fissi da **240 byte** (30 ms G.711), `Marker:true`; frame da 20 ms danno ~4 s di ritardo, ≥320 byte non funzionano. Codec audio dallo `skill` (`codecType`: 101 PCML, 105 PCMU, 106 PCMA, 102-104 AAC, 109 MP3).

### Perché l'account Molly&Cody non funziona con go2rtc così com'è
go2rtc supporta solo gli host `*.ismartlife.me` e il login `/api/private/*/login` (nessun appKey/sign): è il flusso dell'app **Tuya Smart**, non quello degli account **Smart Life / white-label**. Il nostro è white-label (host `a1.tuyaeu.com`, firma HMAC + AES-GCM, già reversati). **Differisce solo il layer di account/allocazione**; tutto ciò che viene dopo (config webrtc, MQTT, signalling WebRTC, talk-back) è identico.

### Cosa catturare col feeder reale (Frida, aprendo la camera live nell'app)
Trovare, sulla **nostra** API mobile (azioni `a=...` su `api.json`), gli equivalenti di:
- `/api/jarvis/config` → l'azione che restituisce `skill`/`motoId`/`auth`/`p2pConfig.ices`/`localKey` (candidati: `*.ipc.*`, `*.webrtc.*`, config IPC);
- `/api/jarvis/mqtt` → l'azione che restituisce `msid`/`password` MQTT, più broker MQTT (`mobileMqttsUrl`) e topic;
- l'envelope di signalling pubblicato/ricevuto su MQTT (confermare `protocol` 302/312 e `pv`), e i `codecType` audio/video dello `skill`.
Verificare `audioAttributes.call_mode==2` e `hardware_capability` (mic+speaker) per il talk-back.

### Architettura d'integrazione proposta (per la fase 2)
Massimo riuso: **estendere/forkare `pkg/tuya` di go2rtc** aggiungendo il login white-label (nostri host + HMAC/AES) e mappando le nostre azioni su `config`/`mqtt`; da lì go2rtc fa già WebRTC + backchannel. HA punta a quella sorgente go2rtc → la camera entity ha **audio, video e talk-back nativo** senza plumbing audio custom. Verificare la licenza di go2rtc (MIT) prima di riusarne il codice. Alternativa: implementare il signalling in Python nell'integrazione e passare a go2rtc una sorgente pronta — più codice e duplica ciò che go2rtc già fa.

### Riferimenti
- go2rtc `pkg/tuya` (`client.go`, `smart_api.go`, `cloud_api.go`, `mqtt.go`): implementazione WebRTC/MQTT Tuya.
- go2rtc README → sezione sorgente **Tuya** (host per regione, due-vie, limitazione Smart Life).
- `tuya/webrtc-demo-go` (demo ufficiale WebRTC Tuya, citata dal README di `pkg/tuya`).
- aventproxy (camere Philips Avent su Tuya): bridge RTSP da reversing della SDK mobile, metodologia in `WHITEPAPER.md`.

## Verifica sul dispositivo reale (2026-12-16)

Feeder reale associato all'app Molly&Cody (account dell'utente), **online**
(`cloudOnline: true`, MQTT `pv 2.2`). `productId yv8xga2javjxtqdc`.

Snapshot DP (`dataPointInfo.dps`):
`{101:true,103:false,104:true,106:"0",108:"0",134:false,201:1,202:10,203:0,204:0,205:1,206:65792,207:"",208:"0",255:1}` (DP 212 = foto, presente in `dpsTime`).

Riscontri:

- **Erogazione** — `smartlife.m.device.dp.publish {"201":N}` accettato → nuovo
  report **DP 206**, cibo erogato (confermato a vista). `206 = 0xSSPPRR`; un feed
  manuale (app **o** cloud/HA) riporta `SS=0x01`, `RR=0x00` (ok). Il mapping
  `0=schedule, 3=button, else→remote` + correlazione col comando HA resta corretto.
- **Max porzioni** — DP 202 = 10.
- **Programmazione = DP 207** (non un timer cloud). Salvando un pasto nell'app,
  DP 207 = `000212011000000` (02:12, 1 porzione, *Once* = giorni `00`); un pasto
  "tutti i giorni" usa `7f`. Scrittura dal client **accettata**, riletta identica e
  **mostrata nell'app** (schermata *Schedule* → *Add timing*). Formato
  `DD HH MM PP E XXXXXX` confermato (giorni hex, ora/min/porzioni decimali).
- **Pulsante fisico** — è un tasto di **reset/pairing** (pressione lunga → bip +
  LED lampeggiante → modalità accoppiamento; il device lascia il WiFi e rientra da
  solo). Non eroga; l'erogazione manuale è solo da app/cloud.
- **Child lock** — non presente nell'app per questo modello.
- **Camera** — `skills.p2pType = 4` → **WebRTC**, conferma la traccia
  go2rtc/MQTT. L'app mostra video live, *listen* e microfono (talk-back): audio
  bidirezionale lato OEM presente.
