/**
 * Async studio jobs — instant ack, background render, poll for result.
 * Website uses SESSION cookies only (never X-API-Key / "API key required").
 */
(function (global) {
  // Generation optimization: snappier browser poll so UI notices "done" ASAP
  const POLL_MS_IMAGE = 400;
  const POLL_MS_VIDEO = 800;
  const POLL_MS = POLL_MS_IMAGE;
  // 3 min allows ref rehost + edit path under load after batch runs
  const DEADLINE_IMAGE_MS = 180000;
  // xAI video often 2–6+ min; 120s made the UI quit while the job still ran
  const DEADLINE_VIDEO_MS = 480000;
  const DEADLINE_MOTION_MS = 600000;

  function deadlineForKind(kind) {
    // Character restyle rebuilds 4 angles — needs video-length budget
    if (
      kind === 'image' ||
      kind === 'batch' ||
      kind === 'character_one' ||
      kind === 'character_precision_seed' ||
      kind === 'character_pack' ||
      kind === 'character_finalize' ||
      kind === 'character_refine' ||
      kind === 'api_image' ||
      kind === 'picture_logo' ||
      kind === 'trading_card' ||
      kind === 'princess_image' ||
      kind === 'motion_save_background'
    ) {
      // batch / multi-angle builds can take longer than a single image
      if (kind === 'batch' || kind === 'character_finalize' || kind === 'character_restyle') {
        return Math.max(DEADLINE_IMAGE_MS, 240000);
      }
      if (kind === 'character_pack') {
        // 360 video + frame extract
        return Math.max(DEADLINE_VIDEO_MS, 300000);
      }
      return DEADLINE_IMAGE_MS;
    }
    // Studio video / arena / extend — up to DEADLINE_VIDEO_MS (8 min)
    if (
      kind === 'video' ||
      kind === 'extend' ||
      kind === 'spin' ||
      kind === 'character_pack' ||
      kind === 'arena' ||
      kind === 'fight' ||
      kind === 'api_video'
    ) {
      return kind === 'character_pack' ? Math.max(DEADLINE_VIDEO_MS, 300000) : DEADLINE_VIDEO_MS;
    }
    // Motion extract / retarget can be long (local MediaPipe + optional gen)
    if (
      kind === 'motion_retarget' ||
      kind === 'motion_build_character' ||
      kind === 'motion_build_character_preview'
    ) {
      return DEADLINE_MOTION_MS;
    }
    return DEADLINE_VIDEO_MS;
  }

  function pollIntervalForKind(kind) {
    if (
      kind === 'video' ||
      kind === 'extend' ||
      kind === 'spin' ||
      kind === 'arena' ||
      kind === 'fight' ||
      kind === 'api_video' ||
      kind === 'character_restyle' ||
      kind === 'character_split_version' ||
      kind === 'character_finalize' ||
      kind === 'motion_retarget' ||
      kind === 'motion_build_character' ||
      kind === 'motion_build_character_preview' ||
      kind === 'motion_save_background'
    ) {
      return POLL_MS_VIDEO;
    }
    return POLL_MS_IMAGE;
  }

  /** Flatten job.result onto the poll payload so callers can use data.character / data.url. */
  function flattenDone(data) {
    if (!data || typeof data !== 'object') return data;
    const r = data.result;
    if (!r || typeof r !== 'object') return data;
    // Always merge result fields (restyle returns character/ok, not url)
    return Object.assign({}, data, r);
  }

  function queueLabel(data) {
    if (data.status === 'queued' && data.queue_ahead > 0) {
      return `In queue — ${data.queue_ahead} ahead of you…`;
    }
    if (data.status === 'queued' || data.status === 'pending') {
      return 'Starting…';
    }
    if (data.status === 'processing') {
      return 'Rendering…';
    }
    return 'Working…';
  }

  const api = {};

  api.pollStudioJob = async function pollStudioJob(jobId, opts) {
    let interval = (opts && opts.intervalMs) || POLL_MS;
    const onProgress = opts && opts.onProgress;
    const startMs = Date.now();
    let deadline = startMs + ((opts && opts.deadlineMs) || DEADLINE_VIDEO_MS);
    let deadlineSet = !!(opts && opts.deadlineMs);

    // Session-only paths (login cookie). Never /api/generation-job (that is for API keys).
    const pollUrls = [
      '/percfectstudios/generation-job/' + encodeURIComponent(jobId),
      '/studios/generation-job/' + encodeURIComponent(jobId),
    ];
    let urlIdx = 0;
    let serverErrorStreak = 0;

    while (Date.now() < deadline) {
      let res;
      let data = {};
      try {
        // Never hang forever on a single poll — 15s fetch cap
        const ac = (typeof AbortController !== 'undefined') ? new AbortController() : null;
        const fetchTimer = ac ? setTimeout(() => { try { ac.abort(); } catch (_e) {} }, 15000) : null;
        res = await fetch(pollUrls[urlIdx], {
          credentials: 'same-origin',
          headers: { Accept: 'application/json' },
          signal: ac ? ac.signal : undefined,
        });
        if (fetchTimer) clearTimeout(fetchTimer);
        try {
          data = await res.json();
        } catch (_e) {
          data = {};
        }
      } catch (_net) {
        await new Promise((r) => setTimeout(r, interval));
        continue;
      }

      // Job not stored yet — normal; keep waiting (do not switch endpoints).
      // Exception: body may already say failed (older servers returned 404 for any
      // payload with an error field — surface that immediately, don't spin forever).
      if (res.status === 404) {
        const st404 = String((data && data.status) || '').toLowerCase();
        if (st404 === 'failed' || st404 === 'error') {
          const errMsg =
            (data && data.error) ||
            (data && data.result && (data.result.error || data.result.message)) ||
            'Generation failed.';
          throw new Error(errMsg);
        }
        serverErrorStreak = 0;
        if (onProgress) onProgress({ status: 'queued' }, 'Starting…');
        await new Promise((r) => setTimeout(r, interval));
        continue;
      }

      if (res.status === 401 || res.status === 403) {
        const msg = String((data && data.error) || '');
        // Never show "API key required" in the website UI
        if (/api key/i.test(msg)) {
          if (urlIdx < pollUrls.length - 1) {
            urlIdx += 1;
            continue;
          }
          throw new Error('Session expired — refresh the page and log in again.');
        }
        throw new Error(msg || 'Log in to continue.');
      }

      if (res.status >= 500) {
        serverErrorStreak += 1;
        if (serverErrorStreak > 3 && urlIdx < pollUrls.length - 1) {
          urlIdx += 1;
          serverErrorStreak = 0;
        }
        await new Promise((r) => setTimeout(r, interval));
        continue;
      }

      if (!res.ok) {
        throw new Error((data && data.error) || ('Job poll failed (' + res.status + ').'));
      }

      serverErrorStreak = 0;
      if (!deadlineSet && data.kind) {
        deadline = Date.now() + deadlineForKind(data.kind);
        deadlineSet = true;
        if (!(opts && opts.intervalMs)) {
          interval = pollIntervalForKind(data.kind);
        }
      }
      if (onProgress) onProgress(data, queueLabel(data));
      // Accept common terminal statuses
      const st = String(data.status || '').toLowerCase();
      if (st === 'failed' || st === 'error') {
        const errMsg =
          data.error ||
          (data.result && (data.result.error || data.result.message)) ||
          'Generation failed.';
        throw new Error(errMsg);
      }
      if (st === 'done' || st === 'completed' || st === 'success') {
        return flattenDone(data);
      }
      // Media payload without a running status → treat as done (proxy edge cases)
      const hasMedia =
        !!(data.url ||
          (Array.isArray(data.urls) && data.urls.length) ||
          (data.result && (data.result.url || (Array.isArray(data.result.urls) && data.result.urls.length))));
      const stillRunning = !st || st === 'queued' || st === 'pending' || st === 'processing' || st === 'running';
      if (hasMedia && !stillRunning) {
        return flattenDone(data);
      }
      await new Promise((r) => setTimeout(r, interval));
    }

    // Deadline hit — surface as our hang (caller maps to error 69069 + retry).
    const waitedSec = Math.round((Date.now() - startMs) / 1000);
    const err = new Error(
      'Error 69069 — no finish after long wait (our side). You were not charged if it never completed. Check last 6 — it may still land.'
    );
    err.code = '69069';
    err.reason = 'timeout';
    err.waitedSec = waitedSec;
    throw err;
  };

  api.resolveGenerationResponse = async function resolveGenerationResponse(res, opts) {
    let data;
    try {
      data = await res.json();
    } catch (_e) {
      data = {};
    }
    if (!res.ok) {
      const err = new Error(data.error || 'Generation failed.');
      err.data = data;
      throw err;
    }
    // Support a few ack shapes (async + job_id, or job only)
    const jobId = data.job_id || data.id || (data.job && data.job.id);
    const isAsync = data.async || data.status === 'queued' || data.status === 'pending' || !!data.job_id;
    if (jobId && isAsync) {
      const pollOpts = Object.assign({}, opts || {});
      if (opts && opts.kind && !pollOpts.deadlineMs) {
        pollOpts.deadlineMs = deadlineForKind(opts.kind);
      }
      return api.pollStudioJob(jobId, pollOpts);
    }
    return data;
  };

  api.postQueued = async function postQueued(url, body, opts) {
    const res = await fetch(url, {
      method: 'POST',
      body,
      credentials: 'same-origin',
      headers:
        body instanceof FormData
          ? undefined
          : { 'Content-Type': 'application/json', Accept: 'application/json' },
    });
    return api.resolveGenerationResponse(res, opts);
  };

  api.queueLabel = queueLabel;

  /**
   * Honest stage progress — bar only moves when the job status actually changes.
   * Never invents % from elapsed time or poll ticks.
   * If the server sends progress / percent / pct (0–100 or 0–1), that wins.
   * Otherwise:
   *   queued/pending → 12%
   *   processing/running → 55% (holds until done — no creep)
   *   saving → 90%
   *   done → 100%
   */
  api.makeStageProgress = function makeStageProgress(opts) {
    opts = opts || {};
    const $ = (x) => (typeof x === 'string' ? document.getElementById(x) : x || null);
    let pct = 0;
    function paint(p, text) {
      pct = Math.max(pct, Math.min(100, p));
      const bar = $(opts.bar);
      const lab = $(opts.label);
      if (bar) bar.style.width = pct + '%';
      if (lab && text) lab.textContent = (opts.prefix || '') + text;
    }
    function readServerPct(data) {
      if (!data || typeof data !== 'object') return null;
      const raw =
        data.progress != null ? data.progress :
        data.percent != null ? data.percent :
        data.pct != null ? data.pct :
        (data.result && (data.result.progress != null ? data.result.progress :
          data.result.percent != null ? data.result.percent : null));
      if (raw == null || raw === '') return null;
      let n = Number(raw);
      if (!isFinite(n)) return null;
      if (n > 0 && n <= 1) n = n * 100; // 0–1 → 0–100
      return Math.max(0, Math.min(100, n));
    }
    function onProgress(data, label) {
      const serverPct = readServerPct(data);
      if (serverPct != null) {
        paint(serverPct, label || queueLabel(data || {}));
        return;
      }
      const st = String((data && data.status) || '').toLowerCase();
      if (st === 'queued' || st === 'pending' || !st) {
        paint(12, label || queueLabel(data || {}));
      } else if (st === 'processing' || st === 'running') {
        // Floor only — live server progress (data.progress) wins above.
        // Never park forever at 55 if progress never arrives; floor is 20.
        paint(Math.max(pct, 20), label || 'Rendering…');
      } else if (st === 'saving') {
        paint(90, 'Saving…');
      } else if (st === 'done' || st === 'completed' || st === 'success') {
        paint(100, 'Done');
      } else {
        paint(Math.max(pct, 12), label || 'Working…');
      }
    }
    onProgress.done = function (text) { paint(100, text || 'Done'); };
    onProgress.reset = function () {
      pct = 0;
      const bar = $(opts.bar);
      if (bar) bar.style.width = '0%';
    };
    return onProgress;
  };

  global.PercfectStudioJobs = api;
})(window);

/**
 * SpicyAPI Studio Controls, Dynamic Options, Credit Pricing & Moderation Redirect UI
 * - Photos (/studios/photos): dedicated "18+ Generate for Mature Audiences" button
 * - Videos (/studios/videos): dedicated "18+ Generate / Extend for Mature Audiences" buttons + quality/seconds pricing
 */
(function (global) {
  if (typeof document === 'undefined') return;

  const state = {
    maturePhotoModelId: 'bytedance/seedream-5.5',
    maturePhotoRes: '2k',
    maturePhotoCredits: 3,
    nextPhotoModel: '',
    nextPhotoRes: '',
    matureVideoModel: {
      id: 'minimax/h3-spicy',
      resolutions: ['480p', '540p', '768p', '1080p'],
      default_resolution: '480p',
      pricing: {
        unit: 'second',
        default_credits: 4,
        by_resolution: { '480p': 4, '540p': 5, '768p': 7, '1080p': 13 },
      },
    },
    vidMatureRes: '480p',
    vidDur: 6,
    nextVideoModel: '',
    nextVideoRes: '',
    extendMatureRes: '480p',
    extendDur: 6,
    nextExtendModel: '',
    nextExtendRes: '',
    activeSpicyPanels: { img: false, vid: false, extend: false },
    moderatedUntil: { img: 0, batch: 0, vid: 0, extend: 0 },
  };

  function injectStyles() {
    if (document.getElementById('spicy-studio-css')) return;
    const st = document.createElement('style');
    st.id = 'spicy-studio-css';
    st.textContent = [
      '.studio-spicy-btn{margin-top:.55rem;}',
      '.studio-spicy-note{text-align:center;margin:.28rem 0 0;font-size:.76rem;color:var(--text-muted,#9fb0c0);}',
      '.studio-spicy-chips{justify-content:center;margin-top:.35rem;}',
      '.studio-mod-banner{margin-top:.55rem;padding:.7rem .85rem;border-radius:12px;border:1px solid rgba(251,191,36,.45);background:rgba(251,191,36,.1);color:#fde68a;font-size:.82rem;line-height:1.4;}',
      '.studio-mod-banner a{color:#fbbf24;font-weight:700;text-decoration:underline;margin-left:.35rem;}',
      '.spicy-vault-backdrop{position:fixed;inset:0;z-index:99999;background:rgba(4,7,14,.78);backdrop-filter:blur(6px);display:flex;align-items:center;justify-content:center;padding:1rem;}',
      '.spicy-vault-modal{width:min(460px,95vw);border-radius:18px;border:1px solid rgba(251,191,36,.45);background:linear-gradient(180deg,#121524,#0b0d17);box-shadow:0 24px 64px rgba(0,0,0,.65);padding:1.4rem 1.35rem;color:#f1f5f9;font-family:inherit;text-align:center;}',
      '.spicy-vault-badge{display:inline-flex;align-items:center;gap:.4rem;padding:.3rem .75rem;border-radius:999px;background:rgba(16,185,129,.16);border:1px solid rgba(16,185,129,.45);color:#6ee7b7;font-size:.76rem;font-weight:700;margin-bottom:.75rem;}',
      '.spicy-vault-modal h3{margin:0 0 .5rem;font-size:1.15rem;font-weight:800;color:#fff;}',
      '.spicy-vault-modal p{margin:0 0 1rem;font-size:.9rem;line-height:1.5;color:#cbd5e1;}',
      '.spicy-vault-link{display:inline-flex;align-items:center;justify-content:center;gap:.45rem;width:100%;padding:.75rem 1rem;border-radius:12px;background:linear-gradient(135deg,#e11d48,#9333ea);color:#fff !important;font-weight:800;font-size:.95rem;text-decoration:none !important;box-shadow:0 8px 24px rgba(225,29,72,.35);}',
      '.spicy-vault-link:hover{filter:brightness(1.08);}',
      '.spicy-vault-url{display:block;margin:.6rem 0 .9rem;font-size:.8rem;color:#fbbf24;word-break:break-all;text-decoration:underline;}',
      '.spicy-vault-close{background:transparent;border:1px solid rgba(255,255,255,.18);color:#cbd5e1;border-radius:10px;padding:.45rem 1.1rem;font-size:.82rem;font-weight:600;cursor:pointer;}',
      '.spicy-vault-close:hover{background:rgba(255,255,255,.08);color:#fff;}',
    ].join('');
    document.head.appendChild(st);
  }

  function matureVideoRate(res) {
    const m = state.matureVideoModel || {};
    const p = m.pricing || {};
    const r = res || state.vidMatureRes || m.default_resolution || '480p';
    return (p.by_resolution && p.by_resolution[r]) || p.default_credits || 3;
  }

  function matureVideoCost(secs, res) {
    const m = state.matureVideoModel || {};
    const p = m.pricing || {};
    const r = res || state.vidMatureRes || m.default_resolution || '480p';
    const s = parseInt(secs || state.vidDur, 10) || 6;
    const dmap = p.by_duration && p.by_duration[r];
    if (dmap && dmap[String(s)] != null) return dmap[String(s)];
    return s * matureVideoRate(r);
  }

  function renderQualityChips(containerId, activeVal, onPick) {
    const box = document.getElementById(containerId);
    if (!box) return;
    const m = state.matureVideoModel || {};
    const list = (m.resolutions && m.resolutions.length) ? m.resolutions : ['480p', '768p', '2k'];
    box.innerHTML = '';
    list.forEach((res) => {
      const rate = matureVideoRate(res);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'style-chip' + (res === activeVal ? ' active' : '');
      btn.textContent = `${res} · ${rate}/s`;
      btn.onclick = () => onPick(res);
      box.appendChild(btn);
    });
  }

  function updateMaturePhotoLabel(busy) {
    const btn = document.getElementById('img-mature-btn');
    const note = document.getElementById('img-mature-note');
    if (btn) {
      btn.disabled = !!busy;
      btn.textContent = busy ? 'Generating…' : 'Spicy Generate';
    }
    if (note) {
      const c = state.maturePhotoCredits || 3;
      note.innerHTML = `(18+ for mature audiences · <span id="img-mature-cost">${c} credit${c === 1 ? '' : 's'}</span>)`;
    }
  }

  function updateMatureVideoLabel(busy) {
    const btn = document.getElementById('vid-mature-btn');
    const note = document.getElementById('vid-mature-note');
    if (btn) {
      btn.disabled = !!busy;
      btn.textContent = busy ? 'Generating…' : 'Spicy Generate';
    }
    if (note) {
      const total = matureVideoCost(state.vidDur, state.vidMatureRes);
      note.innerHTML = `(18+ for mature audiences · <span id="vid-mature-cost">${total}</span> credits)`;
    }
  }

  function updateMatureExtendLabel(busy) {
    const btn = document.getElementById('extend-mature-btn');
    const note = document.getElementById('extend-mature-note');
    if (btn) {
      btn.disabled = !!busy;
      btn.textContent = busy ? 'Extending…' : 'Spicy Extend';
    }
    if (note) {
      const total = matureVideoCost(state.extendDur, state.extendMatureRes);
      note.innerHTML = `(18+ for mature audiences · +<span id="extend-mature-cost">${total}</span> credits)`;
    }
  }

  function showVaultPopup(targetUrl, data) {
    const existing = document.getElementById('spicy-vault-popup');
    if (existing) existing.remove();
    const url = targetUrl || 'https://pornvault.si';
    const backdrop = document.createElement('div');
    backdrop.id = 'spicy-vault-popup';
    backdrop.className = 'spicy-vault-backdrop';
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');

    const modal = document.createElement('div');
    modal.className = 'spicy-vault-modal';

    const badge = document.createElement('div');
    badge.className = 'spicy-vault-badge';
    badge.textContent = '✓ Successfully Sent';
    modal.appendChild(badge);

    const h3 = document.createElement('h3');
    h3.textContent = 'Your generation was sent to pornvault.si';
    modal.appendChild(h3);

    const p = document.createElement('p');
    p.textContent =
      (data && data.message) ||
      'Your Spicy generation finished and was successfully sent to pornvault.si. Sign in there with your exact same PercfectAI username and password to view and download it.';
    modal.appendChild(p);

    const btnLink = document.createElement('a');
    btnLink.className = 'spicy-vault-link';
    btnLink.href = url;
    btnLink.target = '_blank';
    btnLink.rel = 'noopener noreferrer';
    btnLink.textContent = '🔒 Open Private Generations on pornvault.si ↗';
    modal.appendChild(btnLink);

    const rawLink = document.createElement('a');
    rawLink.className = 'spicy-vault-url';
    rawLink.href = url;
    rawLink.target = '_blank';
    rawLink.rel = 'noopener noreferrer';
    rawLink.textContent = url;
    modal.appendChild(rawLink);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'spicy-vault-close';
    closeBtn.textContent = 'Close';
    closeBtn.addEventListener('click', () => backdrop.remove());
    modal.appendChild(closeBtn);

    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop) backdrop.remove();
    });
    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);
  }

  function showModNotice(panel, data) {
    state.moderatedUntil[panel] = Date.now() + 3000;
    const url = (data && data.mature_site_url) ? data.mature_site_url : 'https://pornvault.si';
    if (typeof global.setLoading === 'function') {
      global.setLoading(panel === 'vid' || panel === 'extend' ? 'vid' : 'img', false);
    }
    if (panel === 'extend') {
      updateMatureExtendLabel(false);
      const wrap = document.getElementById('extend-progress-wrap');
      if (wrap) wrap.style.display = 'none';
    }
    if (panel === 'vid') {
      const wrap = document.getElementById('vid-progress-wrap');
      if (wrap) wrap.style.display = 'none';
    }
    const targetId = panel === 'img' ? 'img-toast' : (panel === 'batch' ? 'batch-toast' : (panel === 'extend' ? 'extend-error' : 'vid-error'));
    const box = document.getElementById(targetId);
    if (box) {
      box.className = 'studio-mod-banner';
      box.style.display = 'block';
      box.innerHTML = '';
      const span = document.createElement('span');
      span.textContent = (data && data.message) || 'Successfully sent to pornvault.si — sign in there with your same PercfectAI login.';
      box.appendChild(span);
      const a = document.createElement('a');
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = 'Open pornvault.si →';
      box.appendChild(a);
    }
    const crEl = document.getElementById(panel === 'vid' || panel === 'extend' ? 'vid-credits' : 'img-credits');
    if (crEl && data && data.charged != null) {
      const bal = parseInt(crEl.textContent, 10);
      if (!isNaN(bal)) crEl.textContent = String(Math.max(0, bal - Number(data.charged || 0)));
    }
    showVaultPopup(url, data);
  }

  function wrapGlobalFunctions() {
    if (typeof global.setLoading === 'function') {
      const origSetLoading = global.setLoading;
      global.setLoading = function (prefix, on) {
        origSetLoading(prefix, on);
        if (prefix === 'img') updateMaturePhotoLabel(!!on);
        if (prefix === 'vid') updateMatureVideoLabel(!!on);
      };
    }
    if (typeof global.setDuration === 'function') {
      const origSetDur = global.setDuration;
      global.setDuration = function (chip, secs) {
        const s = parseInt(secs, 10);
        state.vidDur = [6, 10, 15].includes(s) ? s : 6;
        origSetDur(chip, secs);
        updateMatureVideoLabel(false);
      };
    }
    if (typeof global.updateVidCostUI === 'function') {
      const origVidUI = global.updateVidCostUI;
      global.updateVidCostUI = function () {
        origVidUI();
        updateMatureVideoLabel(false);
      };
    }
    if (typeof global.setExtend === 'function') {
      const origSetEx = global.setExtend;
      global.setExtend = function (chip, secs) {
        const s = parseInt(secs, 10);
        state.extendDur = [6, 8, 10].includes(s) ? s : 6;
        origSetEx(chip, secs);
        updateMatureExtendLabel(false);
      };
    }
    ['showError', 'showBatchError', 'showVidError', 'showExtendError'].forEach((fnName) => {
      if (typeof global[fnName] !== 'function') return;
      const orig = global[fnName];
      global[fnName] = function () {
        const now = Date.now();
        if (fnName === 'showError') {
          const p = arguments[0];
          if (state.moderatedUntil[p] && now < state.moderatedUntil[p]) return;
        } else if (fnName === 'showBatchError' && now < state.moderatedUntil.batch) {
          return;
        } else if (fnName === 'showVidError' && now < state.moderatedUntil.vid) {
          return;
        } else if (fnName === 'showExtendError' && now < state.moderatedUntil.extend) {
          return;
        }
        return orig.apply(this, arguments);
      };
    });
  }

  function installPollAndFetchHooks() {
    const api = global.PercfectStudioJobs;
    if (api && !api.__spicyWrapped) {
      api.__spicyWrapped = true;
      const origResolve = api.resolveGenerationResponse;
      api.resolveGenerationResponse = async function (res, opts) {
        const k = (opts && opts.kind) || '';
        const panel = k === 'batch' ? 'batch' : (k === 'extend' ? 'extend' : (k === 'video' ? 'vid' : 'img'));
        const isSpicyRun = !!state.activeSpicyPanels[panel];
        const wrappedOpts = Object.assign({}, opts || {});
        if (isSpicyRun && opts && typeof opts.onProgress === 'function') {
          const origOnProg = opts.onProgress;
          wrappedOpts.onProgress = function (d, label) {
            origOnProg(d, label);
            if (panel === 'img') {
              const sub = document.getElementById('img-progress-sub');
              if (sub) sub.textContent = 'Spicy generation running — moderated results auto-send to pornvault.si';
            }
          };
        }
        try {
          const data = await origResolve.call(this, res, wrappedOpts);
          if (data && (data.moderated_redirect || (data.moderated_count > 0 && !(data.urls && data.urls.length)))) {
            showModNotice(panel, data);
          }
          return data;
        } finally {
          state.activeSpicyPanels[panel] = false;
          if (opts && opts.kind === 'extend') updateMatureExtendLabel(false);
        }
      };
    }

    if (global.__spicyFetchWrapped) return;
    global.__spicyFetchWrapped = true;
    const origFetch = global.fetch;
    global.fetch = function (input, init) {
      try {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        const method = ((init && init.method) || 'GET').toUpperCase();
        if (method === 'POST' && init && init.body instanceof FormData) {
          if (url.endsWith('/percfectstudios/generate-image')) {
            if (state.nextPhotoModel) {
              init.body.set('model', state.nextPhotoModel);
              if (state.nextPhotoRes) init.body.set('resolution', state.nextPhotoRes);
              state.nextPhotoModel = '';
              state.nextPhotoRes = '';
            } else {
              init.body.set('model', 'grok');
            }
          } else if (url.endsWith('/percfectstudios/generate-video')) {
            if (state.nextVideoModel) {
              init.body.set('model', state.nextVideoModel);
              init.body.set('duration', String(state.vidDur || 6));
              if (state.nextVideoRes) init.body.set('resolution', state.nextVideoRes);
              state.nextVideoModel = '';
              state.nextVideoRes = '';
            } else {
              init.body.set('model', 'grok');
            }
          } else if (url.endsWith('/percfectstudios/extend-video')) {
            if (state.nextExtendModel) {
              init.body.set('model', state.nextExtendModel);
              init.body.set('duration', String(state.extendDur || 6));
              if (state.nextExtendRes) init.body.set('resolution', state.nextExtendRes);
              state.nextExtendModel = '';
              state.nextExtendRes = '';
            } else {
              init.body.set('model', 'grok');
            }
          }
        }
      } catch (_e) {}
      return origFetch.apply(this, arguments);
    };
  }

  function triggerMaturePhotoGenerate() {
    const start = () => {
      state.nextPhotoModel = state.maturePhotoModelId || 'bytedance/seedream-5.5';
      state.nextPhotoRes = state.maturePhotoRes || '2k';
      state.activeSpicyPanels.img = true;
      if (typeof global._generateImage === 'function') {
        global._generateImage();
      } else if (typeof global.generateImage === 'function') {
        global.generateImage();
      }
    };
    if (typeof global.requireAuth === 'function') {
      global.requireAuth(start);
    } else {
      start();
    }
  }

  function triggerMatureVideoGenerate() {
    const start = () => {
      state.nextVideoModel = (state.matureVideoModel && state.matureVideoModel.id) || 'minimax/h3-spicy';
      state.nextVideoRes = state.vidMatureRes || '480p';
      state.activeSpicyPanels.vid = true;
      if (typeof global._generateVideo === 'function') {
        global._generateVideo();
      } else if (typeof global.generateVideo === 'function') {
        global.generateVideo();
      }
    };
    if (typeof global.requireAuth === 'function') {
      global.requireAuth(start);
    } else {
      start();
    }
  }

  function triggerMatureExtend() {
    state.nextExtendModel = (state.matureVideoModel && state.matureVideoModel.id) || 'minimax/h3-spicy';
    state.nextExtendRes = state.extendMatureRes || '480p';
    state.activeSpicyPanels.extend = true;
    updateMatureExtendLabel(true);
    if (typeof global.extendVideo === 'function') {
      Promise.resolve(global.extendVideo()).catch(() => updateMatureExtendLabel(false));
    }
  }

  async function mountStudioModels() {
    const imgBtn = document.getElementById('img-btn');
    const vidBtn = document.getElementById('vid-btn');
    const extBtn = document.getElementById('extend-btn');
    if (!imgBtn && !vidBtn && !extBtn) return;

    injectStyles();
    wrapGlobalFunctions();
    installPollAndFetchHooks();

    if (imgBtn && !document.getElementById('img-mature-btn')) {
      const mBtn = document.createElement('button');
      mBtn.type = 'button';
      mBtn.id = 'img-mature-btn';
      mBtn.className = 'generate-btn photos-gen-btn studio-spicy-btn';
      mBtn.textContent = 'Spicy Generate';
      const mNote = document.createElement('p');
      mNote.id = 'img-mature-note';
      mNote.className = 'credit-note studio-spicy-note';
      mNote.innerHTML = '(18+ for mature audiences · <span id="img-mature-cost">3 credits</span>)';
      imgBtn.insertAdjacentElement('afterend', mBtn);
      mBtn.insertAdjacentElement('afterend', mNote);
      mBtn.addEventListener('click', triggerMaturePhotoGenerate);
      try {
        const res = await fetch('/api/spicy/studio-models?modality=image&spicy=0');
        const data = await res.json();
        const m = ((data && data.models) || [])[0];
        if (m) {
          state.maturePhotoModelId = m.id;
          state.maturePhotoRes = m.default_resolution || '2k';
          const rkey = state.maturePhotoRes || 'default';
          state.maturePhotoCredits = (m.pricing && m.pricing.by_resolution && m.pricing.by_resolution[rkey]) || (m.pricing && m.pricing.default_credits) || 3;
          updateMaturePhotoLabel(false);
        }
      } catch (_e) {}
    }

    if (vidBtn && !document.getElementById('vid-mature-btn')) {
      const vBtn = document.createElement('button');
      vBtn.type = 'button';
      vBtn.id = 'vid-mature-btn';
      vBtn.className = 'generate-btn photos-gen-btn generate-btn-video studio-spicy-btn';
      vBtn.textContent = 'Spicy Generate';
      const vNote = document.createElement('p');
      vNote.id = 'vid-mature-note';
      vNote.className = 'credit-note studio-spicy-note';
      vNote.innerHTML = '(18+ for mature audiences · <span id="vid-mature-cost">18</span> credits)';
      const vChips = document.createElement('div');
      vChips.className = 'style-chips photos-split-chips studio-spicy-chips';
      vChips.id = 'vid-mature-res-chips';
      vidBtn.insertAdjacentElement('afterend', vBtn);
      vBtn.insertAdjacentElement('afterend', vNote);
      vNote.insertAdjacentElement('afterend', vChips);
      vBtn.addEventListener('click', triggerMatureVideoGenerate);

      if (extBtn && !document.getElementById('extend-mature-btn')) {
        const eBtn = document.createElement('button');
        eBtn.type = 'button';
        eBtn.id = 'extend-mature-btn';
        eBtn.className = 'generate-btn photos-gen-btn generate-btn-video studio-spicy-btn';
        eBtn.textContent = 'Spicy Extend';
        const eNote = document.createElement('p');
        eNote.id = 'extend-mature-note';
        eNote.className = 'credit-note studio-spicy-note';
        eNote.innerHTML = '(18+ for mature audiences · +<span id="extend-mature-cost">18</span> credits)';
        const eChips = document.createElement('div');
        eChips.className = 'style-chips photos-split-chips studio-spicy-chips';
        eChips.id = 'extend-mature-res-chips';
        extBtn.insertAdjacentElement('afterend', eBtn);
        eBtn.insertAdjacentElement('afterend', eNote);
        eNote.insertAdjacentElement('afterend', eChips);
        eBtn.addEventListener('click', triggerMatureExtend);
      }

      const paintVideoQualities = () => {
        renderQualityChips('vid-mature-res-chips', state.vidMatureRes, (r) => {
          state.vidMatureRes = r;
          paintVideoQualities();
          updateMatureVideoLabel(false);
        });
        updateMatureVideoLabel(false);
        renderQualityChips('extend-mature-res-chips', state.extendMatureRes, (r) => {
          state.extendMatureRes = r;
          paintVideoQualities();
          updateMatureExtendLabel(false);
        });
        updateMatureExtendLabel(false);
      };
      paintVideoQualities();

      try {
        const res = await fetch('/api/spicy/studio-models?modality=video&spicy=1');
        const data = await res.json();
        const models = (data && data.models) || [];
        const m = models.find((x) => x.id === 'minimax/h3-spicy') || models[0];
        if (m) {
          state.matureVideoModel = m;
          if (m.default_resolution) {
            state.vidMatureRes = m.default_resolution;
            state.extendMatureRes = m.default_resolution;
          }
          paintVideoQualities();
        }
      } catch (_e) {}
    }

    const gal = document.getElementById('gallery-section');
    if (gal && !document.getElementById('studio-private-gen-bar')) {
      const bar = document.createElement('div');
      bar.id = 'studio-private-gen-bar';
      bar.style.cssText = 'display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.6rem;margin:.35rem 0 .85rem;padding:.55rem .8rem;border:1px solid rgba(251,191,36,.32);border-radius:12px;background:rgba(251,191,36,.07);font-size:.8rem;color:#fde68a;';
      bar.innerHTML =
        '<span>View your off-site <strong>Private Generations</strong> (same PercfectAI login works there).</span>' +
        '<a href="/private-generations" target="_blank" rel="noopener noreferrer" style="padding:.38rem .75rem;border-radius:8px;border:1px solid rgba(251,191,36,.55);background:rgba(251,191,36,.16);color:#fef08a;font-weight:700;text-decoration:none;white-space:nowrap;">🔒 Private Generations ↗</a>';
      const hintEl = gal.querySelector('.last6-head') || gal.querySelector('.library-hint') || gal.firstElementChild;
      if (hintEl && hintEl.parentNode === gal) {
        hintEl.insertAdjacentElement('afterend', bar);
      } else {
        gal.insertBefore(bar, gal.firstChild);
      }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountStudioModels);
  } else {
    mountStudioModels();
  }
})(window);
