# Search Demand Explorer

A small Flask app for exploring search demand. Enter seed keywords, choose a country and language, then compare related-search ideas from Google Ads, DataForSEO Labs, Google Autocomplete, Google Trends, and Google SERP.

The interface is in English.

## Features

- Check monthly search volume for up to 1,000 keywords.
- Discover related search directions from selectable sources.
- Limit the merged result set to up to 5,000 keywords.
- Control the related-keyword depth for DataForSEO Labs results.
- Merge duplicate phrases while retaining their sources and seed keywords.
- Review request costs, save selected phrases to a working basket, and export results to CSV.

## Run locally

Requirements: Python 3.10 or newer.

```bash
python -m venv .venv
```

Activate the environment, install dependencies, and start the app:

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Windows cmd
.venv\Scripts\activate.bat

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. On Windows, `start.bat` can install dependencies and launch the app.

## Data and costs

A DataForSEO account is required for data requests. Use the app only on a deployment you trust. Requests may incur charges under your DataForSEO plan; review the provider's pricing before use.

## Deploy

The repository includes a Vercel configuration. Import it into Vercel to deploy.

## License

MIT. See [LICENSE](LICENSE).

## Partial results and costs

If discovery stops after a paid request, the table keeps the available results.
The status shows the accounted cost and flags an unknown final charge. Check
the provider before confirming **Resume unfinished requests**. It continues
at the first unfinished request, even within a multi-seed source. Nothing
retries automatically. Editing the inputs, checking volume, changing credentials
or reloading starts a new run. The resume position lives only in the current page.

Unknown search volumes appear as a dash and export to an empty CSV field.
A measured zero stays zero. Labs Ideas retains the entire input batch and
labels it separately from known single-seed matches.

## Offline tests and coverage

Use the activated Python environment above and Node.js 22 or newer. Install
test dependencies and a browser once.

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
npm ci
npx playwright install chromium
```

Run from the project root.

```bash
python -m coverage run -m pytest -q
python -m coverage report -m
npm test
```

If Chromium is already installed, set `CHROMIUM_PATH` to its executable
instead of installing a second copy. Use `PYTHON` to select the Python
executable for the browser tests if needed.

The Python suite checks Flask routes, the HTTP adapters, validation, costs
and request order with local replies. The browser suite renders the Flask
template in Chromium and intercepts every request. It checks the downloaded
CSV, basket, credentials, catalog and explicit resume flow. Service worker
events run against an in-memory cache. No real credentials or paid calls
are required. The coverage gates require 100% of application lines and
branches, plus JavaScript statements and functions, including HTML event
handlers and the service worker.
