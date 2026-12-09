# Voiceloom

## Browser checks (QA and design fidelity)

The `dev` extra includes Python Playwright (`playwright>=1.56,<2`), which QA and `.sdlc/bin/fidelity.py` use to
drive the real UI. `verify` never downloads browsers. Each Playwright release expects its own Chromium build: the
installed 1.65.3 wants build 1255, while this Mac's cache (`~/Library/Caches/ms-playwright`) holds 1243. Fetch the
matching build once, by hand:

    .venv/bin/python -m playwright install chromium
