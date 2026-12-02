# Gemini fix bot: read this first

You are the free coding bot for Percfectai/v2. The live site is https://percfectai.com (Flask on Render, deploys from `main`).

1. Read `README.md` and `AGENTS.md` and obey them. They win over anything else.
2. Skills: before working on GitHub Actions, issues, or PRs, read the matching `.claude/skills/<name>/SKILL.md`.
3. Your task is in `.gemini-task/issue.md`. Meet every acceptance criterion and do nothing beyond it.

## House rules for every page
- Every public page shows the PercfectAI **logo top-left** (links to `/`), the **Library button bottom-right**
  (the corner FAB, class `libfab`; logged-out click → `/login?next=...`), and the **music player bottom-left**
  (`templates/partials/site_music.html`). Jinja pages get these by extending `templates/base.html`.
- Professional and polished: dark theme, consistent fonts and spacing, works on a phone at 375px wide
  with no horizontal scroll, every button does something real, no console errors.
- Hub page pattern: one HTML file under `static/layouts/percfect-site/<name>/`, real images, short names (see README "How to write a hub").

## 3D (three.js)
- Pages use three.js `0.160.0` from jsDelivr via an import map (`templates/percfect_3d.html`). Keep that version.
- Prefer `.glb` (GLTFLoader) over `.fbx`. Play clips with `THREE.AnimationMixer`; crossfade with `action.crossFadeTo`.
- Free, commercially usable (CC0) animated models: three.js `examples/models/gltf/RobotExpressive/RobotExpressive.glb`,
  `Soldier.glb`, `Xbot.glb`; Quaternius (quaternius.com, CC0). Mixamo is free, but it needs a person to log in, so the bot can't use it.
- Put new 3D assets in `static/3d/` and keep each file under 10 MB.

## Never
- Edit prompts (`*_PROMPT`), unless the issue says the owner approved that exact prompt change. `CHARACTER_SPIN_PROMPT` is always locked.
- Add keys or secrets, edit `.github/`, or run git commands.
