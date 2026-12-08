// 粘到 ATK HUB 网页驱动的 DevTools Console 里，然后点一下电量/刷新电量
// 作用：把驱动与接收器之间每一帧收发都打到控制台（只读监听，不发任何数据）
(() => {
  const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join(' ');
  const log = (...a) => console.log('%c[HID]', 'color:#0a0;font-weight:700', ...a);
  const dump = (d) => hex(new Uint8Array(d.buffer ? d.buffer : d));

  ['sendReport', 'sendFeatureReport'].forEach((name) => {
    const orig = HIDDevice.prototype[name];
    if (!orig || orig.__sniffed) return;
    HIDDevice.prototype[name] = function (rid, data) {
      log('TX', name, 'rid=' + rid, dump(data));
      return orig.apply(this, arguments);
    };
    HIDDevice.prototype[name].__sniffed = true;
  });

  ['receiveFeatureReport', 'receiveReport'].forEach((name) => {
    const orig = HIDDevice.prototype[name];
    if (!orig || orig.__sniffed) return;
    HIDDevice.prototype[name] = async function (rid) {
      const r = await orig.apply(this, arguments);
      log('RX', name, 'rid=' + rid, dump(r));
      return r;
    };
    HIDDevice.prototype[name].__sniffed = true;
  });

  const add = HIDDevice.prototype.addEventListener;
  HIDDevice.prototype.addEventListener = function (t, fn, o) {
    if (t === 'inputreport') {
      const wrapped = (ev) => {
        log('RX inputreport rid=' + ev.reportId, dump(ev.data));
        return fn.call(this, ev);
      };
      return add.call(this, t, wrapped, o);
    }
    return add.call(this, t, fn, o);
  };
  log('已挂上钩子，去点一下电量刷新');
})();
