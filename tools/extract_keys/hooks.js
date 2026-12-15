// Frida hooks used by extract.py to read the Molly&Cody app identity.
// They only let the app start in an emulator (Google Play license check,
// root/emulator detection) and report what the app passes to its own
// security library. Nothing is changed on the app servers.

function hex(arr) {
  if (arr === null || arr === undefined) return null;
  var out = [];
  for (var i = 0; i < arr.length; i++) out.push(('0' + (arr[i] & 0xff).toString(16)).slice(-2));
  return out.join('');
}
function utf8(arr) {
  if (arr === null || arr === undefined) return null;
  try { return Java.use('java.lang.String').$new(arr, 'UTF-8').toString(); } catch (e) { return null; }
}
function send2(kind, data) { send({ kind: kind, data: data }); }
function safe(name, fn) {
  try { fn(); send2('hooked', name); } catch (e) { send2('hook_error', name + ': ' + e); }
}

Java.perform(function () {
  safe('pairip', function () {
    var L = Java.use('com.pairip.licensecheck.LicenseClient');
    L.checkLicense.implementation = function (ctx) {};
    L.initializeLicenseCheck.implementation = function () {};
  });
  safe('anti_root', function () {
    Java.use('com.thingclips.app.Dead').m.implementation = function (act, z) {};
    Java.use('com.thingclips.su.reverse.Su').c.implementation = function () { return false; };
    Java.use('com.thingclips.emulator.reverse.Emulator').a.implementation = function () { return false; };
    Java.use('com.thingclips.hook.reverse.Hook').a.implementation = function () { return false; };
  });
  safe('security', function () {
    var J = Java.use('com.thingclips.smart.security.jni.JNICLibrary');
    J.doCommandNative.implementation = function (ctx, cmd, a, b, flag) {
      var r = this.doCommandNative(ctx, cmd, a, b, flag);
      if (cmd === 0) send2('init', { app_secret: utf8(a), app_key: utf8(b) });
      if (cmd === 1) send2('sign', { input: hex(a), output: '' + r });
      return r;
    };
    J.getChKey.implementation = function (ctx, a) {
      var r = this.getChKey(ctx, a);
      send2('chkey', { app_key: utf8(a), ch_key: '' + r });
      return r;
    };
  });
});

// Called by extract.py once the package name is known: find the full sign key
// "<package>_<certSHA256>_<bmpKey>_<appSecret>" in the process memory. We scan
// for the known "<package>_" prefix and read the string forward; extract.py
// then verifies each candidate against a real signature.
rpc.exports = {
  findSignKeys: function (prefix) {
    var pattern = [];
    for (var i = 0; i < prefix.length; i++) pattern.push(('0' + prefix.charCodeAt(i).toString(16)).slice(-2));
    pattern = pattern.join(' ');
    var out = {};
    Process.enumerateRanges('r--').forEach(function (r) {
      if (r.size > 256 * 1024 * 1024) return;
      try {
        Memory.scanSync(r.base, r.size, pattern).forEach(function (m) {
          try {
            var s = m.address.readCString(400);
            if (s && s.indexOf(prefix) === 0) out[s] = 1;
          } catch (e) {}
        });
      } catch (e) {}
    });
    return Object.keys(out);
  }
};
