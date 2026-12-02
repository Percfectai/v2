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
      imgBtn.disabled = true;
      imgBtn.textContent = 'Generating…';
      postSpicy('image_spicy', { prompt: prompt }).then(res => {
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
      vidBtn.disabled = true;
      vidBtn.textContent = 'Generating…';
      postSpicy('video_spicy', { prompt: prompt, duration_seconds: dur }).then(res => {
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
      extBtn.disabled = true;
      extBtn.textContent = 'Generating…';
      postSpicy('extend_spicy', { prompt: prompt, duration_seconds: dur }).then(res => {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy extend failed');
      }).catch(() => alert('Spicy extend failed')).finally(() => {
        extBtn.disabled = false;
        extBtn.textContent = 'Spicy Generate';
      });
    };
  }
})();
