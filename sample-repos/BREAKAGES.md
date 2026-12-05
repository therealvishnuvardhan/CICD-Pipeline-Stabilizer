# Ways to break the sample repos

Each one is a failure category the stabilizer should recognise. Commit one, push, and watch
the incident appear.

| Category | python-calculator | node-todo |
|---|---|---|
| Code bug | In `core.py`, change `mean` to `sum(values) / (len(values) + 1)` | In `todo.js`, make `pending()` return `this.#items` |
| Test expectation wrong | Change `test_add` to expect `6` | Expect `pending().length` to be `2` |
| Dependency | Add `import requests` to `core.py` without adding it to `requirements.txt` | Import `lodash` in `todo.js` without a dependency |
| Pipeline config | Change `python-version` to `"3.99"` | Change `run: npm test` to `run: npm run tests` |
| Lint | Add an unused `import os` to `core.py` (fails `ruff check`) | – |
| Version pin | Pin `pytest==0.0.1` in `requirements.txt` | – |
