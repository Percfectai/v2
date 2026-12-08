/**
 * Universal Saved Prompts — works on Photos, Videos, Character, Arena, Posts, etc.
 * Uses Supabase backend for user-specific storage.
 * Add to any page with prompt textareas and call: initSavedPromptsUniversal()
 */

(function (global) {
  const API_BASE = '/api/saved-prompts';
  let cachedPrompts = null;
  let isLoadingPrompts = false;

  async function fetchPrompts() {
    if (cachedPrompts !== null && !isLoadingPrompts) return cachedPrompts;
    if (isLoadingPrompts) return null;

    isLoadingPrompts = true;
    try {
      const res = await fetch(`${API_BASE}/list`, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
      });
      const data = await res.json();
      cachedPrompts = (data.status === 'ok' ? data.prompts : []) || [];
      isLoadingPrompts = false;
      return cachedPrompts;
    } catch (e) {
      console.error('Failed to fetch prompts:', e);
      isLoadingPrompts = false;
      return [];
    }
  }

  async function savePrompt(promptText, promptType) {
    if (!promptText || !promptText.trim()) {
      showNotification('Please enter a prompt to save', 'warning');
      return false;
    }

    try {
      const res = await fetch(`${API_BASE}/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          prompt_text: promptText.trim(),
          prompt_type: promptType || null,
        }),
      });
      const data = await res.json();

      if (data.status === 'ok') {
        showNotification(`Prompt saved!`, 'success');
        cachedPrompts = null; // invalidate cache
        return true;
      } else if (res.status === 409) {
        showNotification('This prompt is already saved', 'info');
        return false;
      } else {
        showNotification(data.message || 'Failed to save prompt', 'error');
        return false;
      }
    } catch (e) {
      console.error('Save error:', e);
      showNotification('Error saving prompt', 'error');
      return false;
    }
  }

  async function deletePrompt(promptId) {
    try {
      const res = await fetch(`${API_BASE}/delete/${promptId}`, {
        method: 'DELETE',
        credentials: 'same-origin',
      });
      if (res.ok) {
        showNotification('Prompt deleted', 'success');
        cachedPrompts = null; // invalidate cache
        return true;
      }
    } catch (e) {
      console.error('Delete error:', e);
      showNotification('Error deleting prompt', 'error');
    }
    return false;
  }

  function showNotification(message, type = 'info') {
    const existing = document.getElementById('prompt-notification');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.id = 'prompt-notification';
    const bgColor =
      type === 'success'
        ? '#10b981'
        : type === 'error'
          ? '#ef4444'
          : type === 'warning'
            ? '#f59e0b'
            : '#3b82f6';
    toast.style.cssText = `
      position: fixed;
      bottom: 2rem;
      right: 2rem;
      background: ${bgColor};
      color: white;
      padding: 0.75rem 1.5rem;
      border-radius: 4px;
      z-index: 10000;
      font-size: 0.85rem;
      animation: slideInPrompt 0.3s ease;
      box-shadow: 0 4px 16px rgba(0, 0, 0, 0.3);
    `;
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 2500);
  }

  function attachToTextarea(textarea, promptType) {
    if (textarea.dataset.promptsAttached) return;
    textarea.dataset.promptsAttached = 'true';

    // Wrap in a container to position buttons
    const wrapper = document.createElement('div');
    wrapper.style.cssText = 'position: relative; display: inline-block; width: 100%;';
    textarea.parentNode.insertBefore(wrapper, textarea);
    wrapper.appendChild(textarea);

    // Buttons container (bottom-right of textarea)
    const buttonContainer = document.createElement('div');
    buttonContainer.className = 'prompt-controls-universal';
    buttonContainer.style.cssText = `
      display: flex;
      gap: 0.5rem;
      margin-top: 0.5rem;
      align-items: center;
      justify-content: flex-end;
    `;

    const saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.textContent = '💾 Save';
    saveBtn.className = 'prompt-save-btn-universal';
    saveBtn.style.cssText = `
      padding: 0.4rem 0.8rem;
      border: 1px solid var(--border, #444);
      background: var(--bg-2, #222);
      color: var(--text, #fff);
      border-radius: 4px;
      cursor: pointer;
      font-size: 0.85rem;
      transition: all 0.2s;
    `;
    saveBtn.onmouseover = () => {
      saveBtn.style.background = 'var(--bg-3, #333)';
      saveBtn.style.boxShadow = '0 0 8px rgba(255, 255, 255, 0.1)';
    };
    saveBtn.onmouseout = () => {
      saveBtn.style.background = 'var(--bg-2, #222)';
      saveBtn.style.boxShadow = 'none';
    };
    saveBtn.onclick = () => {
      const text = (textarea.value || '').trim();
      if (text) savePrompt(text, promptType);
    };

    const listBtn = document.createElement('button');
    listBtn.type = 'button';
    listBtn.textContent = '📋 Saved';
    listBtn.className = 'prompt-list-btn-universal';
    listBtn.style.cssText = `
      padding: 0.4rem 0.8rem;
      border: 1px solid var(--border, #444);
      background: var(--bg-2, #222);
      color: var(--text, #fff);
      border-radius: 4px;
      cursor: pointer;
      font-size: 0.85rem;
      transition: all 0.2s;
    `;
    listBtn.onmouseover = () => {
      listBtn.style.background = 'var(--bg-3, #333)';
      listBtn.style.boxShadow = '0 0 8px rgba(255, 255, 255, 0.1)';
    };
    listBtn.onmouseout = () => {
      listBtn.style.background = 'var(--bg-2, #222)';
      listBtn.style.boxShadow = 'none';
    };
    listBtn.onclick = async () => {
      await showPromptList(textarea, listBtn, promptType);
    };

    buttonContainer.appendChild(saveBtn);
    buttonContainer.appendChild(listBtn);
    wrapper.appendChild(buttonContainer);
  }

  async function showPromptList(textarea, toggleBtn, promptType) {
    // Check if list already exists
    let list = toggleBtn.nextElementSibling;
    if (list && list.classList.contains('prompt-list-dropdown-universal')) {
      if (list.style.display !== 'none') {
        list.style.display = 'none';
        toggleBtn.textContent = '📋 Saved';
        return;
      }
      list.style.display = 'block';
      toggleBtn.textContent = '📋 Saved ▲';
      return;
    }

    // Create new list
    list = document.createElement('div');
    list.classList.add('prompt-list-dropdown-universal');
    list.style.cssText = `
      position: absolute;
      top: 100%;
      right: 0;
      max-height: 300px;
      width: 400px;
      max-width: 100%;
      overflow-y: auto;
      margin-top: 0.5rem;
      border: 1px solid var(--border, #444);
      border-radius: 4px;
      background: var(--bg-2, #222);
      z-index: 1000;
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
    `;

    list.innerHTML = '<div style="padding: 1rem; text-align: center; color: var(--text-muted, #888);">Loading…</div>';
    toggleBtn.parentNode.insertBefore(list, toggleBtn.nextSibling);
    toggleBtn.textContent = '📋 Saved ▲';

    const prompts = await fetchPrompts();
    const filtered = promptType ? prompts.filter(p => !p.prompt_type || p.prompt_type === promptType) : prompts;

    list.innerHTML = '';
    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.style.cssText = 'padding: 1rem; text-align: center; color: var(--text-muted, #888); font-size: 0.85rem;';
      empty.textContent = 'No saved prompts yet';
      list.appendChild(empty);
      return;
    }

    filtered.forEach((prompt) => {
      const item = document.createElement('div');
      item.style.cssText = `
        display: flex;
        gap: 0.5rem;
        align-items: flex-start;
        padding: 0.75rem;
        border-bottom: 1px solid var(--border, #444);
        cursor: pointer;
        transition: background 0.2s;
      `;
      item.onmouseover = () => {
        item.style.background = 'var(--bg-3, rgba(255,255,255,0.05))';
      };
      item.onmouseout = () => {
        item.style.background = '';
      };

      const preview = document.createElement('button');
      preview.type = 'button';
      preview.style.cssText = `
        flex: 1;
        text-align: left;
        border: none;
        background: none;
        color: var(--text, #fff);
        cursor: pointer;
        padding: 0;
        line-height: 1.3;
        word-break: break-word;
        font-size: 0.85rem;
      `;
      preview.textContent = prompt.prompt_text.substring(0, 100) + (prompt.prompt_text.length > 100 ? '…' : '');
      preview.title = prompt.prompt_text;
      preview.onclick = () => {
        textarea.value = prompt.prompt_text;
        textarea.focus();
        list.style.display = 'none';
        toggleBtn.textContent = '📋 Saved';
      };

      const deleteBtn = document.createElement('button');
      deleteBtn.type = 'button';
      deleteBtn.textContent = '✕';
      deleteBtn.style.cssText = `
        flex-shrink: 0;
        background: none;
        border: none;
        color: var(--text-muted, #888);
        cursor: pointer;
        font-size: 0.9rem;
        padding: 0;
        width: 1.5rem;
        height: 1.5rem;
        display: flex;
        align-items: center;
        justify-content: center;
        transition: color 0.2s;
      `;
      deleteBtn.onmouseover = () => {
        deleteBtn.style.color = '#ef4444';
      };
      deleteBtn.onmouseout = () => {
        deleteBtn.style.color = 'var(--text-muted, #888)';
      };
      deleteBtn.onclick = async (e) => {
        e.stopPropagation();
        if (await deletePrompt(prompt.id)) {
          item.remove();
          if (list.children.length === 0) {
            list.innerHTML = '<div style="padding: 1rem; text-align: center; color: var(--text-muted, #888); font-size: 0.85rem;">No saved prompts yet</div>';
          }
        }
      };

      item.appendChild(preview);
      item.appendChild(deleteBtn);
      list.appendChild(item);
    });
  }

  function addAnimationStyle() {
    if (document.getElementById('prompt-animation-style')) return;
    const style = document.createElement('style');
    style.id = 'prompt-animation-style';
    style.textContent = `
      @keyframes slideInPrompt {
        from {
          transform: translateX(100%);
          opacity: 0;
        }
        to {
          transform: translateX(0);
          opacity: 1;
        }
      }
    `;
    document.head.appendChild(style);
  }

  global.initSavedPromptsUniversal = function (config = {}) {
    const defaults = {
      selectors: [
        { selector: '#img-prompt', type: 'photos' },
        { selector: '#vid-prompt', type: 'videos' },
        { selector: '#desc', type: 'character' },
        { selector: '#ap-extend-prompt', type: 'arena' },
      ],
      ...config,
    };

    addAnimationStyle();

    defaults.selectors.forEach(({ selector, type }) => {
      const textareas = document.querySelectorAll(selector);
      textareas.forEach((ta) => attachToTextarea(ta, type));
    });
  };

  global.invalidateSavedPromptsCache = function () {
    cachedPrompts = null;
  };
})(window);
