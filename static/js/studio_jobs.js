/**
 * PercfectStudioJobs — job polling + progress helpers for Percfect Studios.
 *
 * Used by the photos/videos/extend/batch generate flows in percfectstudios.html.
 *
 * API:
 *   PercfectStudioJobs.resolveGenerationResponse(fetchResponse, opts)
 *     → Promise<data>  (polls until done/failed, calls opts.onProgress along the way)
 *
 *   PercfectStudioJobs.makeStageProgress({ bar, label })
 *     → fn(data, label)  that maps status strings to honest bar widths
 *       fn.reset()  resets bar to 0
 *       fn.done(label)  snaps bar to 100%
 */
(function () {
  'use strict';

  var POLL_URL = '/percfectstudios/generation-job/';
  var POLL_INTERVAL_MS = 1800;
  var DEFAULT_DEADLINE_MS = 300000;

  function resolveGenerationResponse(res, opts) {
    opts = opts || {};
    var deadline = opts.deadlineMs || DEFAULT_DEADLINE_MS;
    var onProgress = opts.onProgress || function () {};

    return res.json().then(function (body) {
      if (body.error && !body.job_id) {
        throw new Error(body.error);
      }
      if (!body.job_id && !body.async) {
        return body;
      }
      var jobId = body.job_id;
      if (!jobId) {
        throw new Error('No job_id returned — generation may not have started.');
      }

      var startedAt = Date.now();

      return new Promise(function (resolve, reject) {
        function poll() {
          if (Date.now() - startedAt > deadline) {
            reject(new Error(
              'Generation timed out after ' + Math.round(deadline / 1000) + 's. ' +
              'Check your library — the result may still arrive.'
            ));
            return;
          }

          fetch(POLL_URL + jobId, { credentials: 'same-origin' })
            .then(function (r) {
              if (!r.ok) {
                if (r.status === 401 || r.status === 403) {
                  reject(new Error('Not logged in — please sign in and try again.'));
                  return;
                }
                setTimeout(poll, POLL_INTERVAL_MS);
                return;
              }
              return r.json();
            })
            .then(function (data) {
              if (!data) return;

              var status = (data.status || '').toLowerCase();

              if (status === 'done') {
                resolve(data);
                return;
              }

              if (status === 'failed') {
                reject(new Error(data.error || 'Generation failed.'));
                return;
              }

              var label = data.message || null;
              if (!label) {
                if (status === 'pending')    label = 'Starting…';
                else if (status === 'queued') label = 'In queue…';
                else if (status === 'processing' || status === 'running') label = 'Rendering…';
                else if (status === 'saving') label = 'Saving…';
              }

              try { onProgress(data, label); } catch (_e) {}

              setTimeout(poll, POLL_INTERVAL_MS);
            })
            .catch(function () {
              setTimeout(poll, POLL_INTERVAL_MS * 2);
            });
        }

        setTimeout(poll, 600);
      });
    });
  }

  function makeStageProgress(opts) {
    opts = opts || {};
    var barId = opts.bar;
    var labelId = opts.label;
    var lastPct = 0;

    function paint(pct, text) {
      pct = Math.max(lastPct, Math.min(100, Math.round(pct)));
      lastPct = pct;
      var bar = barId ? document.getElementById(barId) : null;
      var lab = labelId ? document.getElementById(labelId) : null;
      if (bar) bar.style.width = pct + '%';
      if (lab && text) lab.textContent = text;
    }

    function handler(data, label) {
      var status = ((data && data.status) || '').toLowerCase();

      var serverPct = null;
      if (data && data.progress != null) serverPct = Number(data.progress);
      else if (data && data.percent != null) serverPct = Number(data.percent);
      else if (data && data.pct != null) serverPct = Number(data.pct);

      if (serverPct != null && isFinite(serverPct)) {
        var p = serverPct > 0 && serverPct <= 1 ? serverPct * 100 : serverPct;
        paint(p, label || 'Rendering…');
        return;
      }

      if (status === 'pending')                           paint(5, label || 'Starting…');
      else if (status === 'queued')                       paint(12, label || 'In queue…');
      else if (status === 'processing' || status === 'running') paint(55, label || 'Rendering…');
      else if (status === 'saving')                       paint(90, label || 'Saving…');
      else if (status === 'done')                         paint(100, label || 'Done');
      else if (label)                                     paint(lastPct, label);
    }

    handler.reset = function () { lastPct = 0; paint(0, ''); };
    handler.done = function (label) { paint(100, label || 'Done'); };

    return handler;
  }

  window.PercfectStudioJobs = {
    resolveGenerationResponse: resolveGenerationResponse,
    makeStageProgress: makeStageProgress,
  };
})();
