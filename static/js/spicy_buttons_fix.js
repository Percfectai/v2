// Spicy button override — photos page and videos page use separate handlers
(function () {
  function postSpicy(kind, extra) {
    const form = new FormData();
    form.set('kind', kind);
    if (extra) Object.keys(extra).forEach(k => form.set(k, extra[k]));
    return fetch('/percfectstudios/generate-spicy', {
      method: 'POST',
      body: form,
      credentials: 'same-origin',
    }).then(r => r.json().then(d => ({ ok: r.ok, data: d })));
  }

  function showVault(data) {
    const url = 'https://pornvault.si';
    alert((data && data.message) || 'Sent to pornvault.si. Sign in there with the same login to view it.');
    window.open(url, '_blank');
  }

  // Photos page spicy button
  const imgBtn = document.getElementById('img-mature-btn');
  if (imgBtn) {
    imgBtn.onclick = function (e) {
      e.preventDefault();
      const prompt = (document.getElementById('img-prompt') || document.getElementById('prompt') || {}).value || '';
      // Send reference image if one is loaded
      var imgUrl = '';
      var refEl = document.getElementById('img-ref-preview') || document.querySelector('.ref-preview img');
      if (refEl && refEl.src && !refEl.src.endsWith('#')) imgUrl = refEl.src;
      imgBtn.disabled = true;
      imgBtn.textContent = 'Generating…';
      var extras = { prompt: prompt };
      if (imgUrl) extras.image_url = imgUrl;
      postSpicy('image_spicy', extras).then(res => {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy photo failed');
      }).catch(() => alert('Spicy photo failed')).finally(() => {
        imgBtn.disabled = false;
        imgBtn.textContent = 'Spicy Generate';
      });
    };
  }

  // Videos page spicy generate button
  const vidBtn = document.getElementById('vid-mature-btn');
  if (vidBtn) {
    vidBtn.onclick = function (e) {
      e.preventDefault();
      const prompt = (document.getElementById('vid-prompt') || document.getElementById('prompt') || {}).value || '';
      const dur = (document.getElementById('vid-duration') || {}).value || '6';
      // Send reference image if loaded (video gen uses image-to-video)
      var vidImgUrl = '';
      var vidRefEl = document.getElementById('vid-ref-preview') || document.querySelector('.vid-ref-preview img');
      if (vidRefEl && vidRefEl.src && !vidRefEl.src.endsWith('#')) vidImgUrl = vidRefEl.src;
      vidBtn.disabled = true;
      vidBtn.textContent = 'Generating…';
      var vidExtras = { prompt: prompt, duration_seconds: dur };
      if (vidImgUrl) vidExtras.image_url = vidImgUrl;
      postSpicy('video_spicy', vidExtras).then(res => {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy video failed');
      }).catch(() => alert('Spicy video failed')).finally(() => {
        vidBtn.disabled = false;
        vidBtn.textContent = 'Spicy Generate';
      });
    };
  }

  // Videos page spicy extend button
  const extBtn = document.getElementById('extend-mature-btn');
  if (extBtn) {
    extBtn.onclick = function (e) {
      e.preventDefault();
      const prompt = (document.getElementById('extend-prompt') || document.getElementById('prompt') || {}).value || '';
      const dur = (document.getElementById('extend-duration') || {}).value || '6';
      // Send the source video URL so SpicyAPI knows what to extend
      var vidUrl = '';
      var vidEl = document.getElementById('extend-preview-video') || document.querySelector('#extend-preview video');
      if (vidEl && vidEl.src) vidUrl = vidEl.src;
      if (!vidUrl) { var srcTag = vidEl && vidEl.querySelector && vidEl.querySelector('source'); if (srcTag) vidUrl = srcTag.src || ''; }
      if (!vidUrl) vidUrl = (document.getElementById('extend-video-url') || {}).value || '';
      if (!vidUrl) { alert('Load a video first before extending.'); return; }
      extBtn.disabled = true;
      extBtn.textContent = 'Generating…';
      postSpicy('extend_spicy', { prompt: prompt, duration_seconds: dur, video_url: vidUrl }).then(res => {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy extend failed');
      }).catch(() => alert('Spicy extend failed')).finally(() => {
        extBtn.disabled = false;
        extBtn.textContent = 'Spicy Generate';
      });
    };
  }
})();
