// Logs the inputs/outputs of the Thing/Tuya security JNI layer and the
// decrypted API responses of the Molly&Cody app (research only).

function hex(arr) {
  if (arr === null || arr === undefined) return null;
  var out = [];
  for (var i = 0; i < arr.length; i++) out.push(('0' + (arr[i] & 0xff).toString(16)).slice(-2));
  return out.join('');
}
function str(arr) {
  if (arr === null || arr === undefined) return null;
  try { return Java.use('java.lang.String').$new(arr, 'UTF-8').toString(); } catch (e) { return null; }
}
function show(v) {
  if (v === null || v === undefined) return null;
  if (typeof v === 'object' && v.length !== undefined && typeof v !== 'string') return { hex: hex(v), utf8: str(v) };
  return '' + v;
}
function log(kind, data) {
  console.log(JSON.stringify({ t: Date.now(), kind: kind, data: data }));
}

function safe(name, fn) {
  try { fn(); log('hooked', { name: name }); } catch (e) { log('hook_error', { name: name, error: '' + e }); }
}

Java.perform(function () {
  // Google Play license check (PairIP): the app is sideloaded in the emulator.
  safe('pairip', function () {
    var L = Java.use('com.pairip.licensecheck.LicenseClient');
    L.checkLicense.implementation = function (ctx) { log('pairip_skipped', {}); };
    L.initializeLicenseCheck.implementation = function () { log('pairip_skipped', {}); };
  });

  // Root / emulator / hook detection (com.thingclips.app.Dead and its detectors).
  safe('anti_root', function () {
    Java.use('com.thingclips.app.Dead').m.implementation = function (act, z) { log('root_dialog_skipped', {}); };
    Java.use('com.thingclips.su.reverse.Su').c.implementation = function () { return false; };
    Java.use('com.thingclips.emulator.reverse.Emulator').a.implementation = function () { return false; };
    Java.use('com.thingclips.hook.reverse.Hook').a.implementation = function () { return false; };
  });

  // Diagnostic: who shows the "rooted device" warning?
  safe('root_text_trace', function () {
    var Res = Java.use('android.content.res.Resources');
    var Log = Java.use('android.util.Log');
    var Ex = Java.use('java.lang.Exception');
    Res.getString.overload('int').implementation = function (id) {
      var r = this.getString(id);
      if (r && r.indexOf('rooted') >= 0) {
        log('root_text', { text: r, stack: Log.getStackTraceString(Ex.$new()) });
      }
      return r;
    };
  });
});

Java.perform(function () {
  var J = Java.use('com.thingclips.smart.security.jni.JNICLibrary');

  J.doCommandNative.implementation = function (ctx, cmd, a, b, flag) {
    var r = this.doCommandNative(ctx, cmd, a, b, flag);
    log('doCommandNative', { cmd: cmd, a: show(a), b: show(b), flag: flag, ret: show(r) });
    return r;
  };
  J.getEncryptoKey.implementation = function (a, b) {
    var r = this.getEncryptoKey(a, b);
    log('getEncryptoKey', { requestId: a, ecode: b, ret: show(r) });
    return r;
  };
  J.getChKey.implementation = function (ctx, a) {
    var r = this.getChKey(ctx, a);
    log('getChKey', { a: show(a), ret: show(r) });
    return r;
  };
  J.genKey.implementation = function (a, b, c) {
    var r = this.genKey(a, b, c);
    log('genKey', { a: a, b: b, c: c, ret: show(r) });
    return r;
  };
  J.computeDigest.implementation = function (a, b) {
    var r = this.computeDigest(a, b);
    log('computeDigest', { a: a, b: b, ret: show(r) });
    return r;
  };
  J.decryptResponseData.implementation = function (a, b) {
    var r = this.decryptResponseData(a, b);
    log('decryptResponseData', { a: a, b: b, ret: show(r) });
    return r;
  };

  var S = Java.use('com.thingclips.sdk.network.ThingApiSignManager');
  S.generateSignatureSdk.implementation = function (map) {
    var before = map.toString();
    var r = this.generateSignatureSdk(map);
    log('sign', { params: before, sign: r });
    return r;
  };

  var B = Java.use('com.thingclips.smart.android.network.Business');
  B.decryptResponse.implementation = function (params, body, headers) {
    var r = this.decryptResponse(params, body, headers);
    var api = null;
    try { api = params.getApiName() + '@' + params.getApiVersion(); } catch (e) {}
    log('response', { api: api, plain: r });
    return r;
  };

  var P = Java.use('com.thingclips.smart.android.network.ThingApiParams');
  P.getEncryptPostDataString.implementation = function () {
    var r = this.getEncryptPostDataString();
    var plain = null;
    try { plain = this.getPostData() ? this.getPostData().toJSONString() : null; } catch (e) {}
    log('request', { api: this.getApiName() + '@' + this.getApiVersion(), postData: plain });
    return r;
  };

  log('ready', {});
});
