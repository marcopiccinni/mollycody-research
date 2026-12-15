# Refreshing the Molly&Cody app keys

The **account** source of the integration signs its requests with the identity
of the Molly&Cody app (app key, app secret, certificate fingerprint, bmp key,
chKey). These values are **the same for every user** and ship in
[`app_keys.json`](../../custom_components/mollycody_feeder/app_keys.json).

You only need this tool if a Molly&Cody **app update changes those keys** and
the account login suddenly fails with signature/`sign` errors. It reads the
values straight from the running app; it does **not** patch or repackage the
app, and it contacts no Molly&Cody server.

## One command

```bash
pip install "frida==16.7.19" "frida-tools==13.7.1"
tools/extract_keys/run.sh base.apk split_config.arm64_v8a.apk
```

`run.sh` creates a throwaway rooted Android emulator, installs the app from the
APK files you pass, starts `frida-server`, and runs `extract.py`, which rewrites
`app_keys.json`. When the app opens in the emulator, accept the terms and log in
with any Molly&Cody account if it asks — the first signed requests are enough.
Then commit the updated `app_keys.json`.

### Getting the APK files

Export them from a phone that has the Molly&Cody app installed:

```bash
adb shell pm path and.mollycody.app01
# pull every line it prints:
adb pull /data/app/.../base.apk
adb pull /data/app/.../split_config.arm64_v8a.apk
```

## How it works / verification

`extract.py` reads four things from the running app and **verifies** them before
writing anything:

1. the app secret and app key — from the native security init call;
2. the chKey — from the app's own `getChKey`;
3. the full sign key `package_certSHA256_bmpKey_appSecret` — located in process
   memory;
4. a few real `(request, signature)` pairs the app produced.

It keeps the memory candidate whose `HMAC-SHA256(sign_key, request)` reproduces a
real signature. If none matches it aborts without touching `app_keys.json`
(that would mean the app changed how it signs, and `custom_components/
mollycody_feeder/mc_api.py` would need updating too).

## Requirements

- Android command-line tools + emulator in `$ANDROID_SDK_ROOT` (or `~/Android/Sdk`)
- Python 3 with `frida` and `frida-tools`
- `curl` and `xz` (to fetch `frida-server`)
