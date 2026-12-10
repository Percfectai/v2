# Spicy on two sites: how it works (read before touching anything Spicy)

Owner rule. If code disagrees with this file, the code is wrong; ask the owner before changing either.

## The two sites

| | percfectai.com (repo Percfectai/v2) | pornvault.si (repo Percfectai/pornvaultsi-site) |
|---|---|---|
| Spicy role | Preview only | The full Spicy studio |
| Spicy models shown | ONE preview model: Seedream 4.5 (SD4.5) | All Spicy photo and video models, one list each |
| Where to make more | A link: "More models on pornvault.si" | Here |

- pornvault.si has its OWN pages. It does not copy percfectai's pages and does not load leftover percfectai scripts on top.
- Each page has exactly ONE model list and ONE set of generate buttons. Two lists on one page is a bug (Dec 2026: an old picker loaded by `public/vault-shim.js` plus the new one both sent `tier_id`).

## A Spicy creation started on percfectai.com

1. The person creates on percfectai.com with the preview model (credits held as usual).
2. The result goes straight into their private vault (the vault storage pornvault.si reads) and shows in their library on pornvault.si (`private_library_items`). It is not kept on percfectai.
3. The person is told where it is: "Your creation is ready on pornvault.si", with a link.
4. The same result link is also emailed to them.
   - Status: NOT BUILT YET. Email is sent through Resend (`RESEND_API_KEY`), which today only sends password resets (`password_reset.py`).
   - The email must not contain the prompt.

## One backend, one credit balance

- Both sites call the same server (percfectai v2 on Render) for prices and creations: `/api/price` and the Spicy create routes.
- Credits are ONE number: `public.users.credits` in Supabase project `fyxofxprzffcdgbkdyax`. Only `credit_wallet.py` helpers change it.
- A customer has the same balance on both sites. Buying on either site adds to it; creating on either site spends it.
- The price on the button comes from `/api/price`, the same code the server charges with. No page has its own price table.
- Credits are held when a creation starts and given back automatically if it fails (`settle_user_tasks`).

## Never

- Never show customers dollar costs or provider/model vendor names. Credits only.
- Never store or show Spicy prompts. We only see task id, success/failure and cost.
- Never use the old v1 Supabase (`biofeygmxomcpaxqkgfe`) or `percfectstudios.onrender.com`.
- Never edit `card_shop.py`, `studio_jobs_spicy.py`, `spicy_callback.py` or `CHARACTER_SPIN_PROMPT` without the owner's OK.
- Never push to `main` in either repo. Branch, PR, tests pass, owner merges.

## Every change

1. Branch + PR, owner merges.
2. Tests pass.
3. Dated entry in `docs/AI_LOGBOOK.md` and a line in `docs/AGENT_LOG.md`.
4. If it touches Spicy, check BOTH sites still show one model list and the same credit price.
