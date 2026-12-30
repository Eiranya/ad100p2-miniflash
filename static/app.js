/* AD100 Pro II Mini Flash — front-end logic
   No dependencies. All heavy lifting stays in the local Python server; this UI
   only drives the three-step bench flow: drag original → set parameters → flash. */

(function () {
  'use strict';

  var els = {};
  var state = {
    config: null,
    original: null,
    uploadId: '',
    sourceError: '',
    sourceBusy: false,
    key: {
      text: '',
      valid: false,
      hex: '',
      sync1: '',
      sync0: '',
      feedback: '正在获取随机密钥…',
      feedbackClass: '',
      timer: null,
      seq: 0
    },
    arSecret: '',
    options: {},
    defaults: {},
    build: null,
    buildSig: '',
    buildError: '',
    generating: false,
    genStarted: 0,
    genTimer: null,
    devices: [],
    deviceError: '',
    scanning: false,
    hidAvailable: true,
    confirmed: false,
    flashJob: null,
    flashError: '',
    flashing: false,
    flashPollTimer: null,
    flashPollBusy: false,
    flashPollFails: 0,
    flashStart: 0,
    toastTimer: null
  };

  function $(id) {
    return document.getElementById(id);
  }

  function cacheEls() {
    [
      'led-firmware', 'status-firmware', 'led-build', 'status-build', 'led-usb', 'status-usb',
      'source-tag', 'dropzone', 'file-input', 'drop-idle', 'drop-loaded', 'file-name', 'file-meta',
      'source-error', 'params-tag', 'key-input', 'btn-key-random', 'key-feedback', 'key-sync',
      'passphrase-input', 'btn-key-derive', 'ar-secret-input', 'btn-ar-random', 'btn-ar-file',
      'btn-ar-clear', 'ar-file-input', 'ar-badge', 'ar-feedback', 'options-hint', 'options-grid',
      'build-tag', 'btn-generate', 'btn-generate-label', 'generate-hint', 'generate-status',
      'generate-elapsed', 'build-error', 'build-result', 'build-name', 'build-download',
      'build-size', 'build-patches', 'build-verify', 'build-ar', 'build-sha', 'btn-copy-sha',
      'build-stale', 'flash-tag', 'device-led', 'device-title', 'device-sub', 'btn-scan',
      'scan-icon', 'device-detail', 'device-error', 'confirm-model', 'btn-flash',
      'flash-gate-hint', 'flash-error', 'flash-progress', 'flash-progress-label', 'flash-percent',
      'progress-bar', 'progress-fill', 'flash-message', 'flash-meta', 'toast'
    ].forEach(function (id) {
      var el = $(id);
      els[id] = el;
      els[id.replace(/-([a-z])/g, function (_m, ch) {
        return ch.toUpperCase();
      })] = el;
    });
  }

  /* ------------------------------------------------------------ small helpers */

  function fmtBytes(n) {
    var num = Number(n) || 0;
    return num.toLocaleString('en-US') + ' B';
  }

  function fmtSec(sec) {
    var v = Number(sec) || 0;
    return v.toFixed(1) + 's';
  }

  function showToast(message, tone) {
    if (state.toastTimer) clearTimeout(state.toastTimer);
    els.toast.textContent = message;
    els.toast.className = 'toast is-show' + (tone ? ' is-' + tone : '');
    state.toastTimer = setTimeout(function () {
      els.toast.className = 'toast';
    }, 3600);
  }

  function setLed(el, on, warn, bad) {
    if (!el) return;
    el.setAttribute('data-on', on ? 'true' : 'false');
    el.classList.toggle('led-warn', !!warn);
    el.classList.toggle('led-bad', !!bad);
  }

  function setTag(el, text, tone) {
    if (!el) return;
    el.textContent = text;
    el.className = 'panel-tag' + (tone ? ' is-' + tone : '');
  }

  function api(path, init) {
    return fetch(path, init).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok || !data || data.ok === false) {
          var err = new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
          err.status = res.status;
          err.data = data || {};
          throw err;
        }
        return data;
      });
    }, function (netErr) {
      throw new Error('无法连接本机刷机服务：' + (netErr && netErr.message ? netErr.message : '网络错误'));
    });
  }

  function jsonPost(path, body) {
    return api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
  }

  /* ------------------------------------------------------------ parameter state */

  function normalizeKeyText(raw) {
    var text = String(raw || '').toUpperCase();
    // 粘贴带 "0x" 前缀的密钥时先去掉前缀，再过滤并截到 4 位十六进制。
    if (text.indexOf('0X') === 0) text = text.slice(2);
    return text.replace(/[^0-9A-F]/g, '').slice(0, 4);
  }

  function optionsSnapshot() {
    var out = {};
    var specs = (state.config && state.config.options) || [];
    specs.forEach(function (opt) {
      out[opt.id] = state.options[opt.id];
    });
    return out;
  }

  function currentSignature() {
    return JSON.stringify({
      upload_id: state.uploadId,
      key: state.key.text,
      ar_secret: state.arSecret,
      options: optionsSnapshot()
    });
  }

  function isBuildFresh() {
    return !!(state.build && state.buildSig && state.buildSig === currentSignature());
  }

  function countChangedOptions() {
    var specs = (state.config && state.config.options) || [];
    var n = 0;
    specs.forEach(function (opt) {
      if (String(state.options[opt.id]) !== String(state.defaults[opt.id])) n += 1;
    });
    return n;
  }

  function classifyAr(value) {
    var s = String(value || '').trim();
    if (!s) return { level: 'legacy16', label: '兼容模式 (16-bit)', cls: 'is-legacy', note: '留空则沿用旧版 16-bit 派生' };
    if (/^[0-9A-Fa-f]{32}$/.test(s)) {
      return { level: 'hex128', label: '128-bit 独立加密', cls: 'is-hex128', note: '32 位 HEX · 将参与 K128 与频偏派生' };
    }
    if (s.length >= 8) {
      return { level: 'passphrase', label: 'PBKDF2 口令加密', cls: 'is-passphrase', note: 'PBKDF2-HMAC-SHA256 · 100,000 轮' };
    }
    return { level: 'weak_passphrase', label: '短口令（建议 ≥8 位）', cls: 'is-weak', note: '口令过短，建议 ≥ 8 位或随机 128-bit' };
  }

  function normalizeArInputValue(raw) {
    var s = String(raw || '');
    if (/^[0-9A-Fa-f]{32}$/.test(s)) s = s.toUpperCase();
    return s;
  }

  /* ------------------------------------------------------------ options rendering */

  function buildOptions(config) {
    state.defaults = Object.assign({}, config.default_options || {});
    state.options = Object.assign({}, state.defaults);
    els.optionsGrid.textContent = '';
    (config.options || []).forEach(function (opt) {
      var oid = opt.id;
      var isEnum = opt.type === 'enum' && Array.isArray(opt.choices) && opt.choices.length > 0;
      var card = document.createElement('div');
      card.className = 'option-card' + (isEnum ? ' is-enum' : '');
      card.setAttribute('data-option-card', oid);

      if (isEnum) {
        var head = document.createElement('div');
        head.className = 'option-enum-head';
        var strong = document.createElement('strong');
        strong.textContent = opt.label || oid;
        var code = document.createElement('code');
        code.textContent = oid;
        head.appendChild(strong);
        head.appendChild(code);

        var seg = document.createElement('div');
        seg.className = 'segmented';
        seg.setAttribute('role', 'radiogroup');
        seg.setAttribute('aria-label', opt.label || oid);
        opt.choices.forEach(function (choice) {
          var value = (choice && typeof choice === 'object') ? choice.value : choice;
          var label = (choice && typeof choice === 'object' && choice.label) ? choice.label : String(value);
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'seg-btn';
          btn.setAttribute('role', 'radio');
          btn.setAttribute('data-option-id', oid);
          btn.setAttribute('data-value', String(value));
          btn.textContent = label;
          btn.addEventListener('click', function () {
            setOptionValue(oid, String(value));
          });
          seg.appendChild(btn);
        });

        card.appendChild(head);
        card.appendChild(seg);
        var desc = document.createElement('p');
        desc.className = 'option-desc';
        desc.textContent = opt.desc || opt.description || '';
        card.appendChild(desc);
      } else {
        var labelEl = document.createElement('label');
        labelEl.className = 'option-toggle';
        labelEl.htmlFor = 'opt-' + oid;
        var sw = document.createElement('span');
        sw.className = 'switch';
        var input = document.createElement('input');
        input.type = 'checkbox';
        input.id = 'opt-' + oid;
        input.setAttribute('data-option-id', oid);
        input.checked = !!state.options[oid];
        input.addEventListener('change', function () {
          setOptionValue(oid, input.checked);
        });
        var track = document.createElement('span');
        track.className = 'switch-track';
        sw.appendChild(input);
        sw.appendChild(track);

        var copy = document.createElement('span');
        copy.className = 'option-copy';
        var title = document.createElement('strong');
        title.textContent = opt.label || oid;
        var optCode = document.createElement('code');
        optCode.textContent = oid;
        copy.appendChild(title);
        copy.appendChild(optCode);
        labelEl.appendChild(sw);
        labelEl.appendChild(copy);

        var optDesc = document.createElement('p');
        optDesc.className = 'option-desc';
        optDesc.textContent = opt.desc || opt.description || '';

        card.appendChild(labelEl);
        card.appendChild(optDesc);
      }
      els.optionsGrid.appendChild(card);
    });
  }

  function setOptionValue(oid, value) {
    if (state.options[oid] === value) return;
    state.options[oid] = value;
    afterParamsChanged();
  }

  function renderOptionsState() {
    if (!state.config) return;
    var inputs = els.optionsGrid.querySelectorAll('input[type="checkbox"][data-option-id]');
    Array.prototype.forEach.call(inputs, function (input) {
      input.checked = !!state.options[input.getAttribute('data-option-id')];
    });
    var segBtns = els.optionsGrid.querySelectorAll('.seg-btn');
    Array.prototype.forEach.call(segBtns, function (btn) {
      var oid = btn.getAttribute('data-option-id');
      var active = String(state.options[oid]) === btn.getAttribute('data-value');
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    var total = (state.config.options || []).length;
    var changed = countChangedOptions();
    els.optionsHint.textContent = changed
      ? (changed + ' 项已调整 / 共 ' + total + ' 项')
      : ('全部默认值 · 共 ' + total + ' 项');
    setTag(els.paramsTag, changed ? (changed + ' 项已调整') : '默认值', changed ? 'warn' : '');
  }

  /* ------------------------------------------------------------ key / AR validation */

  function updateKeyUI() {
    var invalid = state.key.feedbackClass === 'is-err';
    els.keyInput.setAttribute('aria-invalid', invalid ? 'true' : 'false');
    els.keyFeedback.textContent = state.key.feedback || '';
    els.keyFeedback.className = 'field-feedback' + (state.key.feedbackClass ? ' ' + state.key.feedbackClass : '');
    els.keySync.textContent = state.key.valid
      ? ('SYNC1 ' + state.key.sync1 + ' / SYNC0 ' + state.key.sync0)
      : 'SYNC1 — / SYNC0 —';
  }

  function scheduleKeyValidation() {
    if (state.key.timer) clearTimeout(state.key.timer);
    state.key.timer = setTimeout(function () {
      state.key.timer = null;
      validateKey();
    }, 180);
  }

  function validateKey() {
    var raw = normalizeKeyText(els.keyInput.value);
    if (els.keyInput.value !== raw) els.keyInput.value = raw;
    state.key.text = raw;
    if (state.key.timer) {
      clearTimeout(state.key.timer);
      state.key.timer = null;
    }
    if (!raw) {
      state.key.seq += 1;
      state.key.valid = false;
      state.key.hex = '';
      state.key.sync1 = '';
      state.key.sync0 = '';
      state.key.feedback = '请输入 1–4 位十六进制密钥';
      state.key.feedbackClass = 'is-err';
      updateKeyUI();
      afterParamsChanged();
      return Promise.resolve();
    }
    var seq = ++state.key.seq;
    state.key.valid = false;
    state.key.feedback = '校验中…';
    state.key.feedbackClass = '';
    updateKeyUI();
    afterParamsChanged();
    return jsonPost('/api/key/validate', { text: raw }).then(function (data) {
      if (seq !== state.key.seq) return;
      state.key.valid = true;
      state.key.hex = data.key.hex;
      state.key.sync1 = data.key.sync1;
      state.key.sync0 = data.key.sync0;
      state.key.feedback = '密钥合法 · 可用于 AD100 Pro II';
      state.key.feedbackClass = 'is-ok';
      updateKeyUI();
      afterParamsChanged();
    }).catch(function (err) {
      if (seq !== state.key.seq) return;
      state.key.valid = false;
      state.key.hex = '';
      state.key.sync1 = '';
      state.key.sync0 = '';
      state.key.feedback = err.message;
      state.key.feedbackClass = 'is-err';
      updateKeyUI();
      afterParamsChanged();
    });
  }

  function setKeyFromServer(keyObj) {
    if (state.key.timer) {
      clearTimeout(state.key.timer);
      state.key.timer = null;
    }
    state.key.seq += 1;
    state.key.text = String(keyObj.hex || '').replace(/^0x/i, '').toUpperCase();
    state.key.valid = true;
    state.key.hex = keyObj.hex;
    state.key.sync1 = keyObj.sync1;
    state.key.sync0 = keyObj.sync0;
    state.key.feedback = '密钥合法 · 可用于 AD100 Pro II';
    state.key.feedbackClass = 'is-ok';
    els.keyInput.value = state.key.text;
    updateKeyUI();
    afterParamsChanged();
  }

  function ensureInitialKey() {
    return jsonPost('/api/key/random', {}).then(function (data) {
      if (!state.key.text && data && data.key) {
        // 只取随机私有密钥；初始 AR 密钥保持为空（兼容模式），不自动开启独立加密。
        setKeyFromServer(data.key);
      }
    }).catch(function (err) {
      if (!state.key.text) {
        state.key.feedback = '随机密钥获取失败，请手动输入或点击随机';
        state.key.feedbackClass = 'is-err';
        updateKeyUI();
        afterParamsChanged();
        showToast((err && err.message) || '随机密钥获取失败', 'err');
      }
    });
  }

  function setArSecret(raw, opts) {
    opts = opts || {};
    var value = String(raw || '').trim();
    if (/^[0-9A-Fa-f]{32}$/.test(value)) value = value.toUpperCase();
    state.arSecret = value;
    els.arSecretInput.value = value;
    renderAr();
    if (!opts.silent) afterParamsChanged();
  }

  function renderAr() {
    var info = classifyAr(state.arSecret);
    els.arBadge.className = 'ar-badge mono ' + info.cls;
    els.arBadge.textContent = info.label;
    els.arFeedback.textContent = info.note;
    els.arFeedback.className = 'field-feedback' + (info.cls === 'is-weak' ? ' is-warn' : '');
  }

  /* ------------------------------------------------------------ source / build rendering */

  function renderOriginal() {
    var info = state.original;
    els.sourceError.hidden = !state.sourceError;
    els.sourceError.textContent = state.sourceError || '';
    els.dropzone.classList.toggle('has-file', !!info);
    els.dropzone.classList.toggle('is-busy', state.sourceBusy || state.generating || state.flashing);
    els.dropIdle.hidden = !!info;
    els.dropLoaded.hidden = !info;
    if (info) {
      els.fileName.textContent = info.filename;
      els.fileMeta.textContent = fmtBytes(info.size) + ' · SHA-256 ' + String(info.sha256 || '').slice(0, 16) + '… · AD100 Pro II V1.07';
      setTag(els.sourceTag, 'V1.07 已校验', 'ok');
    } else {
      setTag(els.sourceTag, state.sourceBusy ? '校验中…' : '等待拖入', state.sourceBusy ? 'live' : '');
    }
  }

  function renderBuild() {
    var b = state.build;
    var fresh = isBuildFresh();
    els.buildError.hidden = !state.buildError;
    els.buildError.textContent = state.buildError || '';

    if (state.generating) {
      setTag(els.buildTag, '生成中', 'live');
    } else if (b && fresh) {
      setTag(els.buildTag, '可刷写', 'ok');
    } else if (b) {
      setTag(els.buildTag, '已过期', 'warn');
    } else if (state.buildError) {
      setTag(els.buildTag, '生成失败', 'bad');
    } else {
      setTag(els.buildTag, '待生成', '');
    }

    els.buildResult.hidden = !b || state.generating;
    els.buildStale.hidden = !b || fresh;
    if (!b) return;

    els.buildName.textContent = b.filename;
    els.buildSize.textContent = fmtBytes(b.size);
    els.buildPatches.textContent = (b.patch_count || 0) + ' 项';
    if (b.verify && b.verify.ran) {
      els.buildVerify.textContent = (b.verify.passed || 0) + ' / ' + (b.verify.total || 0) + ' 通过';
    } else {
      els.buildVerify.textContent = '未执行';
    }
    var ar = b.ar_security || {};
    els.buildAr.textContent = (ar.label || '—') + (ar.fingerprint ? ' · ' + ar.fingerprint : '');
    els.buildSha.textContent = b.sha256 || '—';
    els.buildDownload.href = b.download || '#';
    els.buildDownload.setAttribute('download', b.filename || 'AD100ProII_patched.bin');
  }

  function renderGenerate() {
    els.generateStatus.hidden = !state.generating;
    els.btnGenerateLabel.textContent = state.generating ? '正在生成并校验…' : '生成并校验补丁固件';
    var hint;
    if (state.generating) {
      hint = '完整离线校验进行中，约需 1–2 分钟…';
    } else if (!state.original) {
      hint = '先拖入原厂固件';
    } else if (!state.key.valid) {
      hint = '输入合法的 16-bit 密钥';
    } else if (isBuildFresh()) {
      hint = '已生成且校验通过，可下载或直接刷入';
    } else if (state.build) {
      hint = '参数已改动，旧补丁已过期，请重新生成';
    } else {
      hint = '将按当前参数生成并完整离线校验（约 1–2 分钟）';
    }
    els.generateHint.textContent = hint;
  }

  function renderDevice() {
    els.deviceError.hidden = !state.deviceError;
    els.deviceError.textContent = state.deviceError || '';
    els.scanIcon.classList.toggle('is-spinning', state.scanning);
    var devices = state.devices || [];
    var title, sub, detail = '';
    var ledOn = false, ledWarn = false, ledBad = false;

    if (state.scanning) {
      title = '正在扫描 USB…';
      sub = '只查找 0483:572B 升级模式设备';
    } else if (state.deviceError) {
      title = '无法扫描设备';
      sub = '请检查 USB 连接与 hidapi 依赖';
      ledBad = true;
    } else if (devices.length === 0) {
      title = '未发现升级模式设备';
      sub = '让 AD100 Pro II 进入升级模式并连接 USB 后点击扫描';
    } else if (devices.length === 1) {
      title = '1 台 0483:572B 设备';
      sub = '已就绪 · 还需勾选下方机型确认';
      detail = '序列号：' + (devices[0].serial || '（无）') + '\n路径：' + devices[0].path;
      ledOn = true;
    } else {
      title = '检测到 ' + devices.length + ' 台 0483:572B 设备';
      sub = '为避免误刷，只保留 AD100 Pro II 一台后重新扫描';
      detail = devices.map(function (d, i) {
        return '[' + (i + 1) + '] 序列号：' + (d.serial || '（无）') + '  路径：' + d.path;
      }).join('\n');
      ledOn = true;
      ledWarn = true;
    }

    els.deviceTitle.textContent = title;
    els.deviceSub.textContent = sub;
    els.deviceDetail.hidden = !detail;
    els.deviceDetail.textContent = detail;
    setLed(els.deviceLed, ledOn, ledWarn, ledBad);
  }

  function renderFlash() {
    var job = state.flashJob;
    var status = job ? job.status : '';
    var running = state.flashing;

    if (running || status === 'running') {
      setTag(els.flashTag, '刷写中', 'live');
    } else if (status === 'done') {
      setTag(els.flashTag, '完成', 'ok');
    } else if (status === 'failed') {
      setTag(els.flashTag, '失败', 'bad');
    } else {
      setTag(els.flashTag, '待机', '');
    }

    els.flashError.hidden = !state.flashError;
    els.flashError.textContent = state.flashError || '';

    var showProgress = running || !!job;
    els.flashProgress.hidden = !showProgress;
    els.flashProgress.classList.toggle('is-done', status === 'done');
    els.flashProgress.classList.toggle('is-failed', status === 'failed');

    var percent = 0;
    var label = 'WRITING';
    var message = '正在建立刷写任务…';
    var meta = '';
    var done = 0, total = 0, elapsed = 0;

    if (job) {
      done = Number(job.done) || 0;
      total = Number(job.total) || 0;
      percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
      elapsed = state.flashStart ? (performance.now() - state.flashStart) / 1000 : (Number(job.elapsed_sec) || 0);
      if (job.status === 'done') {
        label = 'COMPLETE';
        percent = 100;
        message = job.message || '刷写完成，请断电重启设备检查';
        var stats = job.stats || {};
        meta = (stats.blocks || total) + ' 块 · ' + (stats.payload_len ? fmtBytes(stats.payload_len) : fmtBytes(state.build ? state.build.size : 0)) + ' · ' + fmtSec(job.elapsed_sec || elapsed);
      } else if (job.status === 'failed') {
        label = 'FAILED';
        message = job.error ? ('刷写失败：' + job.error) : (job.message || '刷写失败');
        meta = done + ' / ' + total + ' 块 · ' + fmtSec(job.elapsed_sec || elapsed);
      } else {
        label = 'WRITING';
        message = job.message || '写入中…';
        meta = done + ' / ' + total + ' 块 · ' + fmtSec(elapsed);
      }
    }

    els.flashProgressLabel.textContent = label;
    els.flashPercent.textContent = percent.toFixed(0) + '%';
    els.progressFill.style.width = percent + '%';
    els.progressBar.setAttribute('aria-valuenow', String(Math.round(percent)));
    els.flashMessage.textContent = message;
    els.flashMeta.textContent = meta;
  }

  function renderHeader() {
    var fresh = isBuildFresh();
    var changed = countChangedOptions();

    els.statusFirmware.textContent = state.original ? 'V1.07' : '未载入';
    setLed(els.ledFirmware, !!state.original);

    els.statusBuild.textContent = state.generating ? '生成中' : fresh ? '可刷写' : (state.build ? '已过期' : '未生成');
    setLed(els.ledBuild, fresh && !state.generating, !fresh && !!state.build && !state.generating, false);

    var usbText = '未发现';
    var usbOn = false, usbWarn = false, usbBad = false;
    if (state.scanning) {
      usbText = '扫描中';
    } else if (state.deviceError) {
      usbText = '不可用';
      usbBad = true;
    } else if (state.devices.length === 1) {
      usbText = '1 台就绪';
      usbOn = true;
    } else if (state.devices.length > 1) {
      usbText = state.devices.length + ' 台';
      usbOn = true;
      usbWarn = true;
    }
    els.statusUsb.textContent = usbText;
    setLed(els.ledUsb, usbOn, usbWarn, usbBad);

    if (state.config) {
      setTag(els.paramsTag, changed ? (changed + ' 项已调整') : '默认值', changed ? 'warn' : '');
    }
  }

  function canFlash() {
    return !!(
      isBuildFresh() &&
      state.original &&
      state.key.valid &&
      !state.sourceBusy &&
      state.devices &&
      state.devices.length === 1 &&
      state.confirmed &&
      !state.scanning &&
      !state.generating &&
      !state.flashing
    );
  }

  function renderGateHint() {
    var text;
    var cls = '';
    if (state.flashing) {
      text = '正在刷写，请保持连接并等待完成';
    } else if (!state.original) {
      text = '等待原厂固件与补丁固件';
    } else if (state.generating) {
      text = '正在生成并校验补丁…';
    } else if (!state.build || !isBuildFresh()) {
      text = '请先生成补丁固件（参数改动后需重新生成）';
    } else if (state.scanning) {
      text = '正在扫描 USB…';
    } else if (state.deviceError) {
      text = '设备不可用：请查看上方扫描错误';
    } else if (!state.devices || state.devices.length === 0) {
      text = '请连接 1 台处于升级模式的 AD100 Pro II 并扫描';
    } else if (state.devices.length > 1) {
      text = '检测到多台设备，请只保留 AD100 Pro II 一台';
    } else if (!state.confirmed) {
      text = '请勾选「我已确认当前设备是 AD100 Pro II」';
    } else {
      text = '已就绪：点击写入，刷写中不要断电/拔线';
      cls = 'is-ready';
    }
    els.flashGateHint.textContent = text;
    els.flashGateHint.className = 'gate-hint' + (cls ? ' ' + cls : '');
  }

  function syncControls() {
    var locked = state.generating || state.flashing;
    var flashLocked = state.flashing;

    els.keyInput.disabled = locked;
    els.btnKeyRandom.disabled = locked;
    els.passphraseInput.disabled = locked;
    els.btnKeyDerive.disabled = locked;
    els.arSecretInput.disabled = locked;
    els.btnArRandom.disabled = locked;
    els.btnArClear.disabled = locked;
    els.btnArFile.disabled = locked;

    var controls = els.optionsGrid.querySelectorAll('input[data-option-id], button[data-option-id]');
    Array.prototype.forEach.call(controls, function (el) {
      el.disabled = locked;
    });

    els.dropzone.classList.toggle('is-busy', locked || state.sourceBusy);
    els.dropzone.setAttribute('aria-disabled', locked ? 'true' : 'false');

    els.btnGenerate.disabled = !(state.original && state.key.valid && !locked && !state.sourceBusy);
    els.btnScan.disabled = state.scanning || flashLocked;
    els.confirmModel.disabled = flashLocked;
    els.btnFlash.disabled = !canFlash();
    els.btnCopySha.disabled = !state.build;
  }

  function renderAll() {
    document.body.classList.toggle('is-flashing', state.flashing);
    renderOriginal();
    renderOptionsState();
    renderKeyAndAr();
    renderBuild();
    renderGenerate();
    renderDevice();
    renderFlash();
    renderHeader();
    renderGateHint();
    syncControls();
  }

  function renderKeyAndAr() {
    updateKeyUI();
    renderAr();
  }

  function afterParamsChanged() {
    state.buildError = '';
    renderOptionsState();
    renderKeyAndAr();
    renderBuild();
    renderGenerate();
    renderHeader();
    renderGateHint();
    syncControls();
  }

  /* ------------------------------------------------------------ uploading original */

  function setSourceError(msg) {
    state.sourceError = msg || '';
    renderOriginal();
  }

  function uploadFile(file) {
    if (!file || state.generating || state.flashing || state.sourceBusy) return;
    if (!state.config) {
      setSourceError('本机服务尚未就绪，请稍后再试');
      return;
    }
    state.sourceError = '';
    var expectedSize = state.config.device.original_size;
    if (file.size !== expectedSize) {
      setSourceError('文件大小 ' + file.size + ' B，不是 AD100 Pro II V1.07 原厂固件（应为 ' + expectedSize.toLocaleString('en-US') + ' B）。');
      showToast('固件大小不符，未载入', 'err');
      return;
    }
    state.sourceBusy = true;
    renderOriginal();
    syncControls();
    fetch('/api/firmware', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Filename': encodeURIComponent(file.name || 'AD100ProII_RF433V1_07.bin')
      },
      body: file
    }).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok || !data || data.ok === false) {
          var err = new Error((data && data.error) || ('载入失败（HTTP ' + res.status + '）'));
          err.data = data || {};
          throw err;
        }
        return data;
      });
    }).then(function (data) {
      state.original = data.firmware;
      state.uploadId = data.firmware.upload_id;
      state.build = null;
      state.buildSig = '';
      state.buildError = '';
      state.flashJob = null;
      state.flashError = '';
      state.sourceError = '';
      showToast('原厂固件已通过校验', 'ok');
    }).catch(function (err) {
      state.sourceError = err.message;
      showToast('原厂固件校验失败', 'err');
    }).then(function () {
      state.sourceBusy = false;
      renderAll();
    });
  }

  /* ------------------------------------------------------------ generation */

  function stopGenTimer() {
    if (state.genTimer) {
      clearInterval(state.genTimer);
      state.genTimer = null;
    }
  }

  function startGenTimer() {
    stopGenTimer();
    state.genStarted = performance.now();
    els.generateElapsed.textContent = '0.0s';
    state.genTimer = setInterval(function () {
      var sec = (performance.now() - state.genStarted) / 1000;
      els.generateElapsed.textContent = sec.toFixed(1) + 's';
    }, 100);
  }

  function generateBuild() {
    if (state.generating || state.flashing || state.sourceBusy || !state.original || !state.key.valid) return;
    state.buildError = '';
    var capturedSig = currentSignature();
    var capturedUpload = state.uploadId;
    state.generating = true;
    startGenTimer();
    renderAll();

    jsonPost('/api/generate', {
      upload_id: capturedUpload,
      key: state.key.text,
      ar_secret: state.arSecret,
      options: optionsSnapshot(),
      verify: true
    }).then(function (data) {
      state.build = data.build;
      state.buildSig = capturedSig;
      state.buildError = '';
      state.flashJob = null;
      state.flashError = '';
      showToast('固件已生成，完整离线校验通过', 'ok');
    }).catch(function (err) {
      var detail = err.message || '生成失败';
      if (err.data && err.data.verify && Array.isArray(err.data.verify.failures) && err.data.verify.failures.length > 1) {
        detail += '\n' + err.data.verify.failures.slice(0, 3).map(function (m) { return '· ' + m; }).join('\n');
      }
      state.buildError = detail;
      showToast('生成失败', 'err');
    }).then(function () {
      state.generating = false;
      stopGenTimer();
      renderAll();
    });
  }

  /* ------------------------------------------------------------ device scan */

  function scanDevices(showToastOnResult) {
    if (state.scanning || state.flashing) return;
    state.scanning = true;
    renderDevice();
    renderHeader();
    renderGateHint();
    syncControls();
    api('/api/device').then(function (data) {
      state.hidAvailable = true;
      state.devices = data.devices || [];
      state.deviceError = '';
      if (showToastOnResult) {
        if (state.devices.length === 1) showToast('已发现 1 台 0483:572B 设备', 'ok');
        else if (state.devices.length > 1) showToast('发现多台设备，请只保留 AD100 Pro II', 'warn');
        else showToast('未发现升级模式设备', 'warn');
      }
    }).catch(function (err) {
      state.devices = [];
      state.deviceError = err.message;
      if (err.data && err.data.hid_available === false) state.hidAvailable = false;
      if (showToastOnResult) showToast('扫描失败：' + err.message, 'err');
    }).then(function () {
      state.scanning = false;
      renderAll();
    });
  }

  /* ------------------------------------------------------------ flash */

  function stopFlashPolling() {
    if (state.flashPollTimer) {
      clearInterval(state.flashPollTimer);
      state.flashPollTimer = null;
    }
    state.flashPollBusy = false;
  }

  function startFlashPolling() {
    stopFlashPolling();
    state.flashPollFails = 0;
    state.flashPollTimer = setInterval(pollFlash, 350);
    pollFlash();
  }

  function pollFlash() {
    if (state.flashPollBusy) return;
    state.flashPollBusy = true;
    api('/api/flash/status').then(function (data) {
      state.flashPollFails = 0;
      if (data.job) {
        state.flashJob = data.job;
      }
      if (data.job && (data.job.status === 'done' || data.job.status === 'failed')) {
        finishFlash(data.job);
      } else if (!data.job && state.flashing) {
        // 服务重启或任务丢失：连续几次都取不到任务时结束轮询，避免页面永久停在“刷写中”。
        state.flashPollFails += 1;
        if (state.flashPollFails >= 3) {
          stopFlashPolling();
          state.flashing = false;
          state.flashJob = {
            status: 'failed', error: '刷写任务已丢失（本机服务可能已重启）',
            done: 0, total: 0, percent: 0
          };
          state.flashError = '无法获取刷写任务，请检查本机服务与设备状态。';
          renderAll();
          showToast('刷写任务已丢失，请检查设备状态', 'err');
          return;
        }
        renderFlash();
      } else {
        renderFlash();
      }
    }).catch(function (err) {
      state.flashPollFails += 1;
      state.flashError = '状态查询失败：' + err.message;
      renderFlash();
      if (state.flashPollFails >= 20 && state.flashing) {
        stopFlashPolling();
        state.flashing = false;
        state.flashJob = state.flashJob || { status: 'failed', error: '无法获取刷写状态', done: 0, total: 0, percent: 0 };
        state.flashError = '无法获取刷写状态，请检查本机服务是否仍在运行。';
        renderAll();
        showToast('刷写状态丢失，请检查设备状态', 'err');
      }
    }).then(function () {
      state.flashPollBusy = false;
    });
  }

  function finishFlash(job) {
    stopFlashPolling();
    state.flashing = false;
    state.flashJob = job;
    if (job.status === 'done') {
      state.flashError = '';
      state.devices = [];
      showToast('刷写完成，请断电重启设备', 'ok');
      setTimeout(function () {
        if (!state.flashing) scanDevices(false);
      }, 900);
    } else {
      state.flashError = job.error || job.message || '刷写失败';
      showToast('刷写失败，请查看错误信息', 'err');
    }
    renderAll();
  }

  function startFlash() {
    if (!canFlash()) return;
    state.flashError = '';
    state.flashJob = null;
    state.flashing = true;
    state.flashStart = performance.now();
    renderAll();

    jsonPost('/api/flash', {
      build_id: state.build.id,
      user_confirmed_model: true
    }).then(function (data) {
      state.flashJob = data.job;
      state.flashStart = performance.now();
      renderAll();
      startFlashPolling();
    }).catch(function (err) {
      state.flashing = false;
      state.flashError = err.message || '刷写启动失败';
      state.flashJob = null;
      renderAll();
      showToast('刷写未启动：' + state.flashError, 'err');
    });
  }

  /* ------------------------------------------------------------ copy / AR file / restore */

  function copySha() {
    if (!state.build) return;
    var text = state.build.sha256 || '';
    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      showToast(ok ? 'SHA-256 已复制' : '复制失败，请手动选择', ok ? 'ok' : 'err');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        showToast('SHA-256 已复制', 'ok');
      }, fallback);
    } else {
      fallback();
    }
  }

  function deriveArFromFile(file) {
    if (!file || state.generating || state.flashing) return;
    if (!file.size) {
      showToast('文件为空，无法派生 AR 密钥', 'err');
      return;
    }
    if (!window.crypto || !window.crypto.subtle) {
      showToast('当前浏览器不支持 WebCrypto，无法从文件派生', 'err');
      return;
    }
    file.arrayBuffer().then(function (buf) {
      return window.crypto.subtle.digest('SHA-256', buf);
    }).then(function (hash) {
      var bytes = new Uint8Array(hash);
      var hex = Array.prototype.slice.call(bytes, 0, 16).map(function (b) {
        return ('0' + b.toString(16)).slice(-2);
      }).join('').toUpperCase();
      setArSecret(hex);
      showToast('已从文件派生 128-bit AR 密钥', 'ok');
    }).catch(function (err) {
      showToast('文件派生失败：' + (err && err.message ? err.message : '未知错误'), 'err');
    });
  }

  function restoreFlashIfRunning() {
    return api('/api/flash/status').then(function (data) {
      if (data.job && data.job.status === 'running') {
        state.flashJob = data.job;
        state.flashing = true;
        var elapsed = Number(data.job.elapsed_sec) || 0;
        state.flashStart = performance.now() - elapsed * 1000;
        renderAll();
        startFlashPolling();
      }
    }).catch(function () { /* 状态接口不可用时忽略，不影响其余流程 */ });
  }

  /* ------------------------------------------------------------ event wiring */

  function bindEvents() {
    // Original firmware: click / keyboard / drag & drop.
    els.dropzone.addEventListener('click', function (e) {
      if (e.target === els.fileInput) return;
      if (state.generating || state.flashing || state.sourceBusy) return;
      els.fileInput.click();
    });
    els.dropzone.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      e.preventDefault();
      if (state.generating || state.flashing || state.sourceBusy) return;
      els.fileInput.click();
    });
    els.fileInput.addEventListener('click', function (e) {
      e.stopPropagation();
    });
    els.fileInput.addEventListener('change', function () {
      var f = els.fileInput.files && els.fileInput.files[0];
      uploadFile(f);
      els.fileInput.value = '';
    });
    els.dropzone.addEventListener('dragover', function (e) {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
      if (!(state.generating || state.flashing || state.sourceBusy)) {
        els.dropzone.classList.add('is-dragging');
      }
    });
    els.dropzone.addEventListener('dragleave', function (e) {
      if (!e.relatedTarget || !els.dropzone.contains(e.relatedTarget)) {
        els.dropzone.classList.remove('is-dragging');
      }
    });
    els.dropzone.addEventListener('drop', function (e) {
      e.preventDefault();
      els.dropzone.classList.remove('is-dragging');
      if (state.generating || state.flashing || state.sourceBusy) return;
      var files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length) uploadFile(files[0]);
    });

    // Key field.
    els.keyInput.addEventListener('input', function () {
      var raw = normalizeKeyText(els.keyInput.value);
      if (els.keyInput.value !== raw) els.keyInput.value = raw;
      state.key.text = raw;
      state.key.valid = false;
      state.key.hex = '';
      state.key.sync1 = '';
      state.key.sync0 = '';
      state.key.feedback = '校验中…';
      state.key.feedbackClass = '';
      updateKeyUI();
      afterParamsChanged();
      scheduleKeyValidation();
    });
    els.keyInput.addEventListener('blur', function () {
      if (!state.key.valid && state.key.text) validateKey();
    });
    els.btnKeyRandom.addEventListener('click', function () {
      if (state.generating || state.flashing) return;
      jsonPost('/api/key/random', {}).then(function (data) {
        setKeyFromServer(data.key);
        // 只随机私有密钥；AR 独立密钥保持默认留空（兼容模式），不自动写入。
        showToast('已生成随机 16-bit 密钥', 'ok');
      }).catch(function (err) {
        showToast(err.message, 'err');
      });
    });
    els.btnKeyDerive.addEventListener('click', function () {
      if (state.generating || state.flashing) return;
      var pass = els.passphraseInput.value.trim();
      if (!pass) {
        showToast('请先输入口令', 'warn');
        els.passphraseInput.focus();
        return;
      }
      jsonPost('/api/key/derive', { passphrase: pass }).then(function (data) {
        setKeyFromServer(data.key);
        showToast('已由口令派生 16-bit 密钥', 'ok');
      }).catch(function (err) {
        showToast(err.message, 'err');
      });
    });
    els.passphraseInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        els.btnKeyDerive.click();
      }
    });

    // AR secret.
    els.arSecretInput.addEventListener('input', function () {
      var raw = els.arSecretInput.value;
      var normalized = normalizeArInputValue(raw);
      if (normalized !== raw) els.arSecretInput.value = normalized;
      state.arSecret = normalized.trim();
      renderAr();
      afterParamsChanged();
    });
    els.btnArRandom.addEventListener('click', function () {
      if (state.generating || state.flashing) return;
      jsonPost('/api/key/random-ar', {}).then(function (data) {
        setArSecret(data.ar_secret);
        showToast('已生成随机 128-bit AR 密钥', 'ok');
      }).catch(function (err) {
        showToast(err.message, 'err');
      });
    });
    els.btnArClear.addEventListener('click', function () {
      if (state.generating || state.flashing) return;
      setArSecret('');
      showToast('已清空 AR 密钥，回到 16-bit 兼容模式');
    });
    els.btnArFile.addEventListener('click', function () {
      if (state.generating || state.flashing) return;
      els.arFileInput.click();
    });
    els.arFileInput.addEventListener('change', function () {
      var f = els.arFileInput.files && els.arFileInput.files[0];
      deriveArFromFile(f);
      els.arFileInput.value = '';
    });

    // Build actions.
    els.btnGenerate.addEventListener('click', generateBuild);
    els.btnCopySha.addEventListener('click', copySha);

    // Device.
    els.btnScan.addEventListener('click', function () {
      scanDevices(true);
    });
    els.confirmModel.addEventListener('change', function () {
      state.confirmed = els.confirmModel.checked;
      renderGateHint();
      syncControls();
    });
    els.btnFlash.addEventListener('click', startFlash);

    window.addEventListener('beforeunload', function (e) {
      if (state.flashing) {
        e.preventDefault();
        e.returnValue = '';
      }
    });
  }

  /* ------------------------------------------------------------ start-up */

  function init() {
    cacheEls();
    bindEvents();
    renderAll();

    api('/api/config').then(function (config) {
      state.config = config;
      state.hidAvailable = !!config.hid_available;
      buildOptions(config);
      renderAll();
      return ensureInitialKey();
    }).then(function () {
      return restoreFlashIfRunning();
    }).then(function () {
      if (!state.flashing) scanDevices(false);
      return null;
    }).catch(function (err) {
      state.sourceError = '无法连接本机刷机服务：' + (err && err.message ? err.message : '未知错误') + '。请在项目目录运行 python server.py --open（或双击 start_windows.bat / start_macos.command）';
      state.buildError = '';
      els.generateHint.textContent = '本机服务未连接';
      renderOriginal();
      showToast('无法连接本机刷机服务', 'err');
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
