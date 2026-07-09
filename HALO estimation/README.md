# HALO estimation — STOXX Europe 600

Research pipeline to estimate **HALO** (capital-intensity) scores for the **STOXX Europe 600** universe. The workflow loads index constituents, pulls company fundamentals from Yahoo Finance via `yfinance`, cleans and converts them to EUR, computes six capital-intensity ratios, ranks each ratio as a percentile, and produces a composite **HALO score** per stock.

Inspired by the Goldman Sachs HALO framework (see `papers & references/GS - the HALO effect.pdf` in the repo root).

---

## Pipeline overview

Run the notebooks **in order**. Each step reads the CSV produced by the previous one.

```mermaid
flowchart LR
    A[slpublic_sxxp_*.csv] --> B[data preparation.ipynb]
    B --> C[stoxx600_universe.csv]
    C --> D[datafetching.ipynb]
    D --> E[stoxx600_fundamentals.csv]
    E --> F[data quality.ipynb]
    F --> G[currency conversion.ipynb]
    G --> H[stoxx600_fundamentals_eur.csv]
    H --> I[halo ratios.ipynb]
    I --> J[stoxx600_halo_ratios.csv]
    J --> K[halo visualisation.ipynb]
```

| Step | Notebook | Input | Output |
|------|----------|-------|--------|
| 1 | `data preparation.ipynb` | STOXX public selection list | `stoxx600_universe.csv` |
| 2 | `datafetching.ipynb` | Universe CSV | `stoxx600_fundamentals.csv` |
| 3 | `data quality.ipynb` | Fundamentals CSV | Patched `stoxx600_fundamentals.csv` |
| 4 | `currency conversion.ipynb` | Fundamentals CSV | `stoxx600_fundamentals_eur.csv` |
| 5 | `halo ratios.ipynb` | EUR fundamentals | `stoxx600_halo_ratios.csv` |
| 6 | `halo visualisation.ipynb` | HALO ratios + EUR fundamentals | Charts only |

---

## Directory contents

### Notebooks

| File | Purpose |
|------|---------|
| `data preparation.ipynb` | Parse STOXX selection list, filter to top 600 by rank, map RIC → Yahoo ticker |
| `datafetching.ipynb` | Pull balance sheet, income statement, cash flow, and headcount via `yfinance` |
| `data quality.ipynb` | Missing-value analysis; manual ticker overrides for 69 well-known names where auto-mapping failed or hit the wrong listing |
| `currency conversion.ipynb` | Fetch each company's reporting currency; convert all monetary fields to EUR; sanity-check plots; export EUR dataset |
| `halo ratios.ipynb` | Compute six ratios, percentile ranks, and composite `halo_score` |
| `halo visualisation.ipynb` | Top/bottom HALO companies, score distribution, EBITDA vs HALO chart |

### Data files

| File | Description |
|------|-------------|
| `slpublic_sxxp_20260608.csv` | STOXX public selection list snapshot (semicolon-separated; source input) |
| `stoxx600_universe.csv` | 600 names with Yahoo tickers and metadata |
| `stoxx600_fundamentals.csv` | Raw fundamentals in each company's reporting currency |
| `stoxx600_fundamentals_eur.csv` | Same fundamentals, monetary columns in EUR |
| `stoxx600_halo_ratios.csv` | Final scored dataset (ratios + percentiles + `halo_score`) |

> **Note on the committed CSVs:** the two GEL reporters (Lion Finance Group, TBC Bank) were converted by hand at GEL/EUR = 0.332 (spot, 2026-07-09), because the run predated the USD cross-rate fallback in `currency conversion.ipynb`. The next full run converts them automatically.

---

## Prerequisites

- Python 3.10+
- Packages: `pandas`, `numpy`, `yfinance`, `matplotlib`

```bash
pip install pandas numpy yfinance matplotlib
```

**Network access** is required for:
- `data preparation.ipynb` (Yahoo ticker resolution)
- `datafetching.ipynb` (fundamentals pull)
- `data quality.ipynb` (override re-pull)
- `currency conversion.ipynb` (per-ticker reporting currencies + live FX rates)

`halo ratios.ipynb` and `halo visualisation.ipynb` run offline once the CSVs exist.

---

## Step-by-step

### 1. Data preparation

**Source:** STOXX public selection list (`slpublic_sxxp_YYYYMMDD.csv`), downloaded from [STOXX Ltd.](https://stoxx.com/index/sxxp/). Drop the newest file into this folder; the notebook auto-detects it.

**Universe definition:** The public `slpublic` file is a ranked selection universe, not a clean membership file with weights. We approximate the index as the **top 600 names by `Rank (FINAL)`**, then map Reuters Instrument Codes (RICs) to Yahoo Finance tickers (with suffix mapping for exchanges and a `yfinance.Search` resolver).

**Disclaimer:** This does not reproduce the full official index composition pipeline. Membership may differ slightly from the published index (buffer rules, review timing, ticker mapping). For HALO research this is acceptable: we need a broad, stable European equity universe, not exact weights.

**Output columns:** `name`, `yahoo_ticker`, `ric`, `isin`, `country`, `currency`, `exchange`, `rank`

### 2. Data fetching (`datafetching.ipynb`)

For each resolved Yahoo ticker, pulls the **most recent annual** value from:

| Category | Yahoo field(s) | Output column |
|----------|----------------|---------------|
| Balance sheet | `Total Assets` | `total_assets` |
| Balance sheet | `Cash And Cash Equivalents` (fallback: `Cash Cash Equivalents And Short Term Investments`) | `cash_and_equivalents` |
| Balance sheet | `Goodwill And Other Intangible Assets` (fallbacks: `Other Intangible Assets`, `Goodwill`) | `intangible_assets` |
| Balance sheet | `Net PPE` | `net_ppe` |
| Income statement | `Total Revenue` | `total_revenue` |
| Income statement | `EBITDA` | `ebitda` |
| Cash flow | `Capital Expenditure` | `capex` |
| Company info | `fullTimeEmployees` | `employees` |

Missing fields are left as `NaN`. The full pull takes ~10–15 minutes for 600 names (rate-limited with `time.sleep`). Set `LIMIT = 10` in the notebook to test on a small subset first.

### 3. Data quality

Inspects coverage (per-metric and per-country), then applies **69 manual RIC → Yahoo ticker overrides** for well-known names where the auto-mapper kept the RIC root (e.g. `LVMH.PA` → `MC.PA`, `HRMS.PA` → `RMS.PA`, Austrian ISINs → proper `.VI` tickers) or resolved to the wrong listing entirely (`SIEGn.DE` → `SIE.DE`; the auto-mapper had returned Siemens Healthineers' `SHL.DE` for Siemens AG, silently filling the row with another company's financials). Re-pulls fundamentals for those names only and patches `stoxx600_fundamentals.csv`.

### 4. Currency conversion

Yahoo statements are denominated in each company's **reporting currency** (`financialCurrency` in `Ticker.info`), which is not always the STOXX trading currency — e.g. AstraZeneca trades in GBP but reports in USD; TotalEnergies trades in EUR but reports in USD. The notebook first fetches the reporting currency per ticker (falling back to the trading currency if unavailable), then converts all monetary columns to **EUR** using live Yahoo FX rates (`{CCY}EUR=X`), with a static fallback dict if a rate cannot be fetched. The trading currency is kept in `currency`, the statement currency in `reporting_currency`; `fx_to_eur` records the rate applied.

**Note:** Spot FX is applied to fundamentals from varying fiscal year-ends. This is directionally correct for cross-sectional ranking but not period-exact. FX choice only affects the Capital–Labour Ratio and the EUR-level charts — the other five ratios divide same-currency quantities, so the rate cancels.

Includes sanity-check plots (top 10 by EBITDA, revenue, assets, etc.) on EUR-normalised values.

### 5. HALO ratios

Computes six ratios per company. Where an input is missing or the denominator is zero, the ratio is skipped (`NaN`). Capex Load additionally requires **positive EBITDA**: capex is stored negative, so with EBITDA ≤ 0 the double negative turns positive and the `abs()` ranking would misread loss-makers as heavy capital spenders.

| Ratio | Formula | Column |
|-------|---------|--------|
| Tangible Asset Intensity | (Total assets − Cash − Intangibles) / Sales | `tangible_asset_intensity` |
| Fixed Asset Intensity | Net PPE / Sales | `fixed_asset_intensity` |
| Fixed Asset Share | Net PPE / Total assets | `fixed_asset_share` |
| Capital–Labour Ratio | Tangible assets / Employees | `capital_labour_ratio` |
| Capex Intensity | Capex / Sales | `capex_intensity` |
| Capex Load | Capex / EBITDA | `capex_load` |

Where **Tangible assets** = Total assets − Cash and equivalents − Intangible assets.

**Percentile ranks:** Each ratio gets a `*_pct` column (0–1) via `rank(pct=True)`. Higher percentile = more capital/asset-intensive. Capex ratios are ranked on **absolute value** because Yahoo reports capex as a negative cash-flow number.

**Composite score:** `halo_score` = mean of the six available percentiles per stock (missing ratios are skipped, not treated as zero). Sorted descending in the export.

Typical coverage after the ticker fixes (from a full run):

| Ratio | Coverage |
|-------|----------|
| Tangible Asset Intensity | ~98% |
| Fixed Asset Intensity | ~98% |
| Fixed Asset Share | ~98% |
| Capital–Labour Ratio | ~95% |
| Capex Intensity | ~97% |
| Capex Load | ~81% (missing EBITDA is the main gap; EBITDA ≤ 0 also skipped) |

### 6. HALO visualisation

Charts:
- Top 10 and bottom 10 companies by `halo_score`
- Distribution of `halo_score` across the universe
- Top 10 by EBITDA (€bn) with each company's HALO score overlaid

---

## Output schema: `stoxx600_halo_ratios.csv`

| Column | Type | Description |
|--------|------|-------------|
| `name` | str | Company name (from STOXX) |
| `yahoo_ticker` | str | Yahoo Finance ticker |
| `country` | str | ISO country code |
| `tangible_asset_intensity` | float | Raw ratio |
| `fixed_asset_intensity` | float | Raw ratio |
| `fixed_asset_share` | float | Raw ratio |
| `capital_labour_ratio` | float | EUR tangible assets per employee |
| `capex_intensity` | float | Raw ratio (negative = Yahoo convention) |
| `capex_load` | float | Raw ratio (negative = Yahoo convention); `NaN` unless EBITDA > 0 |
| `*_pct` | float | Percentile rank (0–1) for each ratio above |
| `halo_score` | float | Mean of available percentiles (0–1) |

---

## Known limitations

1. **Universe approximation** — top 600 by rank from the public selection list, not official index weights.
2. **Yahoo Finance coverage** — fundamentals are not guaranteed for every European listing; some fields (especially `ebitda`, `employees`) have lower coverage.
3. **Ticker mapping** — auto-resolution works for most names; 68 required manual overrides. New index reviews may introduce more mismatches.
4. **Fiscal period mismatch** — each company reports on its own year-end; we take the latest annual value, not a harmonised fiscal date.
5. **FX** — spot rates applied to mixed-period fundamentals; fine for ranking, not for precise level comparisons. Conversion uses each company's reporting currency (`financialCurrency`); where Yahoo doesn't provide it, the trading currency is assumed.
6. **Capex sign** — Yahoo reports capex as negative; ratios retain the sign; percentiles use absolute value. Capex Load is skipped for EBITDA ≤ 0.

---

## Quick start

```bash
cd "HALO estimation"

# Run notebooks in order (Jupyter / VS Code / Cursor)
# 1. data preparation.ipynb
# 2. datafetching.ipynb
# 3. data quality.ipynb
# 4. currency conversion.ipynb
# 5. halo ratios.ipynb
# 6. halo visualisation.ipynb
```

Final deliverable: **`stoxx600_halo_ratios.csv`** — 600 rows, sorted by `halo_score` descending.

---

## Reference

- Goldman Sachs: *The HALO Effect* — `papers & references/GS - the HALO effect.pdf`
- STOXX Europe 600 index: https://stoxx.com/index/sxxp/
- Data provider: Yahoo Finance via [`yfinance`](https://github.com/ranaroussi/yfinance)
