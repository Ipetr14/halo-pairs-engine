# HALO-aware equity pairs trading: methodology

## Objective and research question

This repository tests whether a company’s capital-intensity profile can improve
equity pairs trading.  The central question is:

> Among statistically similar and cointegrated European equities, do pairs with
> similar HALO scores converge more reliably, suffer fewer stop-outs, or deliver
> better risk-adjusted returns than an unconstrained pairs book?

The work is **inspired by Goldman Sachs' HALO framework**, using the report in
`papers & references/GS - the HALO effect.pdf` as a conceptual reference.  It is
not a claim of an exact replication: the implementation uses public STOXX and
Yahoo Finance data, six transparent accounting ratios, and an equal-weighted
percentile composite.

The research has two linked layers:

1. construct a cross-sectional HALO score that proxies for capital intensity;
2. use the absolute difference between two companies' scores as a constraint and
   explanatory variable in a conventional statistical-arbitrage pairs strategy.

The intended economic intuition is that companies with comparable capital
intensity may share more durable business-model and investment-cycle exposures.
If so, a temporary divergence in their relative prices may be more likely to be
idiosyncratic and mean-revert, rather than a persistent repricing of different
capital-intensive business models.

## Data universe and lineage

### Equity universe

The starting universe is the STOXX Europe 600 selection list snapshot
`HALO estimation/slpublic_sxxp_20260608.csv`.  The data-preparation notebook
approximates the universe by retaining the top 600 names by `Rank (FINAL)`.
Reuters Instrument Codes are mapped to Yahoo Finance symbols using exchange
suffix rules and Yahoo search, with manual overrides for known failures or
wrong-listing matches.  The resulting universe contains company name, Yahoo
ticker, RIC, ISIN, country, currency, exchange, and rank.

This is deliberately a broad and stable European cross-section, rather than a
reproduction of official point-in-time STOXX membership or index weights.

### Fundamental data for HALO

For every resolved ticker, `yfinance` supplies the most recent annual balance
sheet, income statement, cash-flow statement, and employee count.  The input
fields are:

| Economic item | Yahoo-sourced field / fallback |
|---|---|
| Total assets | `Total Assets` |
| Cash | `Cash And Cash Equivalents`, then short-term-investment fallback |
| Intangibles | Goodwill-and-intangibles field, then component fallbacks |
| Net PPE | `Net PPE` |
| Revenue | `Total Revenue` |
| EBITDA | `EBITDA` |
| Capital expenditure | `Capital Expenditure` |
| Employees | `fullTimeEmployees` |

The data-quality notebook measures coverage and re-pulls a curated set of
manual ticker overrides.  This guard is important because an apparently valid
Yahoo result can belong to the wrong security.

Monetary fields are converted to EUR using each company’s Yahoo
`financialCurrency`, rather than assuming its trading currency is its reporting
currency.  Live Yahoo FX rates provide the primary conversion, with a static
fallback where necessary.  The original trading currency, reporting currency,
and applied `fx_to_eur` are retained.  Currency conversion matters directly for
the capital–labour ratio and EUR charts; it cancels in the other same-currency
ratios.

### Market data for pairs trading

The price pipeline downloads daily Yahoo Finance **adjusted closes** for the
HALO-scored universe.  It batches requests, retries tickers that return no data,
normalises Yahoo’s single- and multi-ticker responses, and stores a long-format
Parquet data set:

```text
date | yahoo_ticker | adjusted_close
```

At least 252 observations are required for a usable ticker, and the pipeline
has an M1 coverage gate of at least 550 usable names.  Pull metadata records the
request range, timestamp, package versions, failures, insufficient histories,
and coverage so a downstream result can be traced to its market-data pull.

### Exact connection from HALO data to pairs

HALO is connected to the pairs engine through the shared `yahoo_ticker` key and
through a **single 2026 score snapshot**:

1. `stoxx600_halo_ratios.csv` supplies `yahoo_ticker` and `halo_score`.
   The price-download pipeline reads those two columns, drops rows without
   either value, and downloads adjusted closes only for that score-bearing
   universe.  Thus even the price universe is defined by the current score file.
2. `notebooks/halo_pairs_strategy.ipynb` (Section 5, via the inline walk-forward
   function built in Section 3c) passes that same CSV's scores, indexed by
   `yahoo_ticker`, to every book/period run and every monthly formation inside
   it.
3. Pair formation first applies its price-only statistical tests—overlapping
   observations, return correlation, Engle–Granger cointegration, formation OLS,
   and a valid mean-reversion half-life.  It then looks up `halo_score_a` and
   `halo_score_b` and calculates:

   \[
   \text{halo_gap}_{A,B} =
   |\text{HALO}_A - \text{HALO}_B|.
   \]

4. The HALO book filter is applied **after** those statistical screens and the
   half-life validity check.  Similar-HALO rejects a statistically eligible pair
   when its gap exceeds 0.10; Different-HALO rejects one when its gap is below
   0.30.  Either filter also rejects pairs with a missing score.  The remaining
   pairs are ranked and capped in the usual way, so the filter can change which
   pairs make the top-20 portfolio.
5. Once a pair is selected, HALO has no direct role in the rolling hedge ratio,
   spread, z-score, entry/exit thresholds, position sizing, or transaction-cost
   calculation.  It is a formation-time eligibility constraint and a trade-level
   explanatory field in the ledger.  The later analysis uses the field for
   gap-bucket outcomes and the convergence/stop regressions.

The Section 3a pair-formation function only carries HALO annotations when it is
called with the score series: called without it (as a bare formation-only
inspection), it produces a price-only candidate snapshot with empty HALO
columns. The score annotations and HALO constraints are connected wherever
Section 3a is called with the scores attached, which every book/period run in
Section 5 does.

### Timing mismatch: 2026 scores applied to earlier prices

The constituent list is dated 2026-06-08 and the score file is generated from
the most recent annual Yahoo fundamentals collected for that 2026 workflow.
There is no score vintage for each historical monthly formation date.  Therefore
the exact same 2026 `halo_score` for a ticker is attached to every formation
date, including dates in 2021–25, rather than using only fundamentals that were
publicly available at that date.

This is not safely characterisable as a small discrepancy: its magnitude has
not been measured, and it creates forward-looking information in the historical
HALO filter.  The bias may be limited for firms whose capital intensity is
stable, but may be material after investment cycles, restructurings, mergers,
asset sales, or changes in reporting data.  It also couples with the use of a
2026 STOXX universe, which omits historical constituents that later left the
index and includes names that may not have been eligible earlier.  Results over
2021–25 are consequently exploratory association tests, not point-in-time
investable backtests.  The 2026 portion still needs a date-specific
fundamental-publication rule before it can be treated as fully point in time.

## HALO score construction

The HALO pipeline is notebook-based and runs in this order:

```text
STOXX selection list
  -> universe and ticker mapping
  -> annual Yahoo fundamentals
  -> data-quality corrections
  -> EUR-normalised fundamentals
  -> ratios, percentile ranks, and HALO score
```

For company \(i\), define tangible assets as:

\[
\text{TangibleAssets}_i =
\text{TotalAssets}_i - \text{Cash}_i - \text{Intangibles}_i
\]

The score uses the following six capital-intensity measures:

| Measure | Formula |
|---|---|
| Tangible asset intensity | Tangible assets / Revenue |
| Fixed asset intensity | Net PPE / Revenue |
| Fixed asset share | Net PPE / Total assets |
| Capital–labour ratio | Tangible assets / Employees |
| Capex intensity | Capex / Revenue |
| Capex load | Capex / EBITDA |

Ratios with missing inputs or zero denominators are missing rather than
imputed.  Capex is commonly negative under Yahoo’s cash-flow convention.  Its
two percentile ranks use the absolute ratio so that a larger investment outflow
maps to greater capital intensity.  Capex load is only calculated when EBITDA
is positive; otherwise the combination of negative capex and negative EBITDA
would misleadingly rank loss-making companies as capital intensive.

Each valid ratio is ranked cross-sectionally with `rank(pct=True)`, producing a
percentile in \([0,1]\), where a higher value means more capital/asset intensity.
The final score is the equal-weighted mean of the company’s available six
percentiles:

\[
\text{HALO}_i =
\frac{1}{K_i}\sum_{k \in \mathcal{A}_i}\text{PercentileRank}(r_{i,k}),
\]

where \(\mathcal{A}_i\) is the set of ratios available for company \(i\) and
\(K_i\) is its size.  Missing ratios are excluded from the denominator rather
than assigned zero.  The final data product is
`HALO estimation/stoxx600_halo_ratios.csv`, which includes raw ratios,
percentiles, metadata, and `halo_score`.

## Pair formation

Pair formation is performed on a rolling, point-in-time basis.  The default
formation window is the 252 trading days immediately preceding each monthly
formation date; the first available price date in each evaluation month is used
as that formation date.  No price observations on or after the formation date
are used to select the pair.

For every eligible ticker pair:

1. align positive adjusted-close histories pairwise without forward filling;
2. calculate daily simple returns and require at least 220 overlapping price
   observations;
3. prefilter on absolute Pearson return correlation of at least 0.60;
4. run the Engle–Granger cointegration test on log prices, with a constant trend
   and AIC-selected lag;
5. retain pairs whose cointegration p-value is at most 0.05;
6. fit formation-period OLS:

   \[
   \log(P_A) = \alpha + \beta\log(P_B) + \varepsilon;
   \]

7. define the formation spread as

   \[
   s_t = \log(P_{A,t}) - \alpha - \beta\log(P_{B,t});
   \]

8. estimate its mean-reversion half-life with the discrete error-correction
   regression:

   \[
   \Delta s_t = a + \lambda s_{t-1} + u_t,\qquad
   \text{half-life} = -\ln(2)/\lambda.
   \]

Pairs with insufficient, degenerate, non-finite, or non-mean-reverting
half-life estimates (\(\lambda \geq 0\)) are excluded.  Candidate records retain
both formation statistics and HALO annotations: score A, score B, and
`halo_gap = abs(score_A - score_B)`.

The baseline trading book ranks retained candidates by ascending cointegration
p-value and then descending correlation, keeps up to 20, and requires a positive
formation hedge ratio.  The positive-beta rule avoids trading pairs whose
estimated relationship is directionally opposite in this first implementation.

## Spread model, signals, and execution

After a pair is formed, the strategy updates the spread dynamically using
60-trading-day rolling OLS on log prices.  On each close it calculates:

* the rolling intercept and hedge ratio;
* the rolling spread;
* the trailing 60-day spread mean and sample standard deviation;
* the z-score \(z_t = (s_t-\bar{s}_t)/\sigma_{s,t}\).

The first-pass stateful trading rules are:

| Event | Rule |
|---|---|
| Enter short spread | \(z \geq 2.0\): short A, buy B |
| Enter long spread | \(z \leq -2.0\): buy A, short B |
| Convergence exit | \(|z| \leq 0.5\) |
| Stop exit | \(|z| \geq 3.5\) |
| Time exit | 60 trading days after entry |

Signals are observed at a close and executed at the next available close.  This
avoids same-close execution look-ahead.  Warm-up history is retained only to
calculate rolling features; a newly formed pair begins trading in a flat state.
Only one position may be open in an ordered pair at a time.

Positions use equal gross allocation across the maximum 20 selected pairs, with
the default portfolio gross leverage of 1.0.  A pair is dollar neutral at
entry—each leg receives half of pair gross notional—rather than being sized by
the statistical hedge ratio.  This is a modelling choice that should be kept in
mind when interpreting the term “hedged.”

## Walk-forward backtest and accounting

The backtester reforms the candidate set monthly using only the preceding
252-day window.  New entries from a cohort are allowed until the next monthly
formation date.  Existing positions are not mechanically closed during
reformation: they remain open until convergence, stop, the 60-day time exit, or
the end of the requested test period.  A reselected pair cannot open a second
position while its prior position remains open.

The default cost model charges 10 basis points per leg per side.  Since each
leg holds half of pair gross notional, this is 10 bp of pair gross notional to
enter and another 10 bp to exit.  Short borrow, funding, taxes, and market
impact are excluded.

Each trade ledger records formation information, score gap, entry and exit
signal/execution dates, prices, direction, notional, costs, gross and net P&L,
gross and net return, holding period, maximum adverse/favourable excursion, and
exit reason.  Daily marked-to-market P&L, costs, gross exposure, gross equity,
net equity, and drawdown are aggregated into a portfolio equity curve.

The main reported outcomes are:

* convergence rate: first exit is the convergence rule;
* broken-pair rate: first exit is the stop rule;
* timed-out rate: time or end-of-backtest exit without first converging/stopping;
* net-win rate, net return, annualised volatility, zero-rate Sharpe ratio, and
  maximum drawdown;
* holding-period, half-life, trade-count, pair-count, and exposure statistics.

## HALO experiment design and inference

The pre-registered M3 comparison evaluates three otherwise identical books:

| Book | Eligibility rule |
|---|---|
| Baseline | correlation and cointegration rules only |
| Similar HALO | baseline rules plus `halo_gap <= 0.10` |
| Different HALO | baseline rules plus `halo_gap >= 0.30` |

For constrained books, missing scores make a pair ineligible.  The baseline
still carries score annotations in its ledger so that gap is analysed without
mechanically truncating the sample.

The planned main period is 2021-01-01 to 2026-07-10, plus a 2025-01-01 onward
HALO-repricing subperiod.  Pre-specified primary metrics are broken-pair rate,
convergence rate, and net Sharpe ratio.  The analysis layer then:

* compares metrics by book and period;
* estimates 95% percentile intervals using 1,000 resamples of ordered
  ticker-pair clusters (seed 42), preserving all trades from each drawn pair;
* plots convergence and stop outcomes over fixed HALO-gap buckets using the
  unconstrained baseline ledger;
* fits separate pair-clustered logistic models for convergence and stop exits,
  with predictors HALO gap, formation cointegration p-value, signed formation
  correlation, half-life, and a same-country indicator;
* runs a pre-specified Similar-HALO sensitivity grid with maximum gaps of 0.05,
  0.10, 0.15, 0.20, and 0.30.

The coefficients are associational rather than causal.  A future M4 extension
is designed to construct a daily high-HALO-minus-low-HALO factor and veto a
mean-reversion entry when the divergence is materially attributable to that
factor.  Its factor specification, regression window, and materiality threshold
must be frozen before testing; it is not part of the baseline M3 rules.

## Reproducibility and current boundaries

The repository pins its core Python packages and writes data-pull and backtest
metadata including configuration, source files, package versions, Git state,
coverage, exclusions, and result definitions.  Unit tests cover data contracts,
formation math, half-life estimation, signal states, next-close execution,
costing, and ledger/equity reconciliation.

Interpret any current historical result as exploratory, not investable, because
of the following material limitations:

1. **Look-ahead in scores:** the current HALO file is a 2026 cross-sectional
   snapshot applied unchanged to earlier monthly formations.  Historical
   point-in-time annual score vintages—and a rule tying each score to public
   fundamental release dates—are not yet available.
2. **Survivorship bias:** the 2026 STOXX selection-list approximation is used
   across historical periods instead of historical constituents.
3. **Public-source data risk:** Yahoo fundamentals and adjusted prices can be
   incomplete, revised, incorrectly mapped, or unavailable.
4. **Fiscal and FX mismatch:** latest annual fundamentals have differing fiscal
   year ends, and spot FX translates mixed-period accounts.
5. **Multiple testing:** the initial Engle–Granger screen uses a 0.05 cutoff
   across many pair tests without a multiple-testing correction.
6. **Simplified implementation:** equal gross sizing, adjusted-close execution,
   and omission of borrow, funding, taxes, impact, and liquidity constraints can
   materially overstate tradability.
7. **Factor-veto evidence is pending:** the planned HALO-factor attribution
   layer is not implemented in the core strategy.

The detailed frozen definitions and output requirements are in
`docs/experiment-definitions.md`.  The implementation lives principally in
`src/data/prices.py`, `src/pairs/formation.py`, `src/pairs/spread.py`,
`src/pairs/backtest.py`, and `src/analysis/halo.py`; the HALO estimation
notebooks and data contract are documented in `HALO estimation/README.md`.
