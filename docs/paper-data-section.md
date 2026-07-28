# Data

Our empirical design draws on three inputs: a cross-section of European equities that
defines the trading universe, annual company fundamentals from which the "HALO" Score is
constructed, and daily price histories on which pairs are formed and traded. All three are
sourced from public data. Company identifiers are harmonised to Yahoo Finance tickers, which
serve as the join key linking the score file to the price panel and, ultimately, to the trade
ledger. This section describes each input in turn, then documents the limitations that
qualify how the historical results should be read.

## Equity universe

The universe is derived from the STOXX Europe 600 public selection list, using the snapshot
dated 8 June 2026. The public file is a ranked selection universe rather than a membership
file with index weights, so we approximate the index by retaining the 600 highest-ranked
names by final rank. Reuters Instrument Codes are mapped to Yahoo Finance tickers using
exchange-suffix rules supplemented by Yahoo's search resolver, and each retained name carries
its company name, ticker, RIC, ISIN, country of listing, trading currency, exchange, and
rank.

Automatic mapping is reliable for most names but not all, and its failures are not always
visible: in addition to cases where the RIC root is simply not a valid Yahoo symbol
(`LVMH.PA` rather than `MC.PA`), the resolver occasionally returns a different listing
altogether — it matched Siemens AG (`SIEGn.DE`) to Siemens Healthineers (`SHL.DE`), which
would have silently populated the row with another company's financial statements. We
therefore apply 69 manual RIC-to-ticker overrides for well-known names and re-pull
fundamentals for those tickers only.

The resulting cross-section spans 16 countries and 16 exchanges. The United Kingdom (126
names), Germany (70), France (69), Switzerland (61) and Sweden (52) account for roughly
two-thirds of the universe, and eight trading currencies are represented, with the euro (299
names) and sterling (123) predominating. This is a deliberately broad and stable European
cross-section rather than a reproduction of official point-in-time index membership; for the
purpose of testing a pair-selection criterion, we require breadth and comparability, not
exact index weights.

## Company fundamentals

For each resolved ticker, we retrieve the most recent annual balance sheet, income statement
and cash-flow statement, together with reported headcount, from Yahoo Finance via the
`yfinance` package. Eight fields enter the score. Where a preferred field is unavailable we
fall back to a close accounting substitute; where no value can be obtained the field is left
missing and is never imputed.

| Economic item | Field (and fallback) | Coverage |
|---|---|---|
| Total assets | `Total Assets` | 99.7% |
| Cash and equivalents | `Cash And Cash Equivalents`; fallback `Cash Cash Equivalents And Short Term Investments` | 99.7% |
| Intangible assets | `Goodwill And Other Intangible Assets`; fallbacks `Other Intangible Assets`, `Goodwill` | 98.5% |
| Net property, plant and equipment | `Net PPE` | 99.0% |
| Revenue | `Total Revenue` | 99.7% |
| EBITDA | `EBITDA` | 82.5% |
| Capital expenditure | `Capital Expenditure` | 98.0% |
| Employees | `fullTimeEmployees` | 97.8% |

Coverage is close to complete for the balance-sheet and income items. EBITDA is the binding
constraint, available for 495 of 600 names (82.5%), and it is the sole input restricting one
of the six ratios described below.

## Currency normalisation

Yahoo reports financial statements in each company's reporting currency, which is not
necessarily the currency in which its shares trade. The distinction is material for a
European cross-section: 81 of the 600 names (13.5%) report in a currency other than their
trading currency, and 62 names report in US dollars — AstraZeneca trades in sterling but
reports in dollars, and TotalEnergies trades in euros but likewise reports in dollars.
Converting on the trading currency would misstate their accounts by the full size of the
cross-rate.

We therefore read each company's reporting currency directly and convert all monetary fields
to euros using spot rates retrieved at the time of the pull, retaining the trading currency,
the reporting currency and the applied rate for audit. Nine reporting currencies appear in
the sample. Two Georgian-lari reporters (Lion Finance Group and TBC Bank) were converted
manually at a spot rate of 0.332 on 9 July 2026, because that run predated the cross-rate
fallback now implemented in the conversion step.

Currency choice affects the level comparison and one of the six ratios, the capital–labour
ratio, whose numerator and denominator are not denominated in the same units. The remaining
five ratios divide same-currency quantities, so the conversion cancels and the
cross-sectional ranking is invariant to it.

## HALO score construction

Goldman Sachs does not publish a metric named a "HALO" Score; the report operationalises the
concept through a capital-intensity measure built from balance-sheet metrics. We follow that
construction in spirit, using six transparent accounting ratios computed from the
EUR-normalised fundamentals. Defining tangible assets as

\[
\text{TangibleAssets}_i=\text{TotalAssets}_i-\text{Cash}_i-\text{Intangibles}_i,
\]

the six measures are:

| Measure | Definition | Coverage |
|---|---|---|
| Tangible asset intensity | Tangible assets / Revenue | 98.2% |
| Fixed asset intensity | Net PPE / Revenue | 98.7% |
| Fixed asset share | Net PPE / Total assets | 99.0% |
| Capital–labour ratio | Tangible assets / Employees | 96.8% |
| Capex intensity | Capex / Revenue | 97.8% |
| Capex load | Capex / EBITDA | 81.2% |

A ratio is left missing where an input is unavailable or the denominator is zero. Two
conventions require comment. First, Yahoo records capital expenditure as a negative
cash-flow item, so the two capex ratios are ranked on absolute value, ensuring that a larger
investment outflow maps to greater capital intensity. Second, capex load is computed only
where EBITDA is strictly positive: with negative EBITDA the two negative signs cancel, and
ranking on absolute value would misclassify loss-making firms as heavy capital spenders. This
restriction, combined with EBITDA's lower availability, explains the reduced coverage of that
ratio.

Each available ratio is ranked cross-sectionally into a percentile on $[0,1]$, with a higher
percentile indicating greater capital or asset intensity. The composite score is the
equal-weighted mean of the percentiles a company actually has:

\[
\text{HALO}_i=\frac{1}{K_i}\sum_{k\in\mathcal{A}_i}\text{PercentileRank}(r_{i,k}),
\]

where $\mathcal{A}_i$ is the set of ratios available for company $i$ and $K_i=|\mathcal{A}_i|$.
Missing ratios are excluded from the denominator rather than being set to zero, so that
incomplete reporting does not mechanically depress a firm's score. Equal weighting is a
deliberate choice: we have no prior justifying differential weights, and any estimated
weighting scheme would introduce a further degree of freedom into a score that is already
being tested for out-of-sample usefulness.

A score is produced for 597 of the 600 names. Of these, 475 are computed from all six
ratios and a further 105 from five, so 97% of scored companies rest on at least five of the
six inputs. The resulting distribution is close to symmetric and spans most of the unit
interval, with a mean of 0.500, a standard deviation of 0.194, a median of 0.495, and
tenth and ninetieth percentiles of 0.234 and 0.768 respectively.

Because the pair-level variable of interest is the absolute difference between two scores,
\[
\text{gap}_{A,B}=\bigl|\text{HALO}_A-\text{HALO}_B\bigr|,
\]
it is worth recording how that difference is distributed before any statistical screen is
applied. Across the 174,936 unordered pairs available from the 592 scored and price-eligible
names, the mean gap is 0.223 and the median 0.193. The thresholds used later are therefore
not extreme cuts: 27.2% of all possible pairs satisfy the similar-HALO restriction of at most
0.10, and 28.8% satisfy the different-HALO restriction of at least 0.30. Both constrained
specifications draw on a substantial share of the unconditional pair space, which matters
for the interpretation of any performance difference between books — a null result cannot be
attributed to one specification having been starved of candidates outright.

## Price data

Daily adjusted closing prices are downloaded from Yahoo Finance for the score-bearing
universe, covering 1 January 2020 to 15 July 2026. Adjusted closes incorporate splits and
dividends as supplied by the provider. Prices are stored in long format
(`date`, `yahoo_ticker`, `adjusted_close`) alongside pull metadata recording the request
range, retrieval timestamp, package versions, failures and per-ticker coverage, so that any
downstream result can be traced to a specific market-data pull.

All 597 requested tickers returned data. We require at least 252 daily observations for a
ticker to be usable, which excludes five names with insufficient history (`VSURE.ST`,
`MICC.AS`, `KMAR.OL`, `OCTV-SDB.ST`, `CSG.AS`) and leaves 592 tradable names — comfortably
above the 550-name floor we set before running the pipeline. The panel contains 960,072
observations across 1,682 trading dates; the median ticker has 1,650 observations, and the
panel is 95.6% populated relative to a complete ticker-by-date grid. The shortfall reflects
divergent national holiday calendars across sixteen exchanges and a small number of later
listings. We do not forward-fill: pairwise calculations use only dates on which both legs
traded, so holiday misalignment reduces the effective sample for a cross-border pair rather
than introducing synthetic price observations.

## Evaluation sample

The main evaluation period runs from 1 January 2021 to 10 July 2026, comprising 1,418
evaluation dates and 67 monthly formations. The first year of the price history is consumed
by the 252-day formation window required before the first tradable date. We additionally
report a subperiod from 1 January 2025 to 10 July 2026 (390 evaluation dates, 19 formations),
which isolates the interval over which the capital-intensity repricing documented by Goldman
Sachs occurred. That subperiod is the more demanding test of the hypothesis: if HALO
similarity confers pair-level stability, it should be most visible precisely when the
underlying characteristic is being repriced. Both windows were fixed, along with the score
thresholds and all trading parameters, before results were inspected.

## Data limitations

Four features of the data qualify the historical results, and we state them at the outset
rather than in mitigation of any particular finding.

**Look-ahead in the scores.** The HALO score file is a single 2026 cross-sectional snapshot,
constructed from the most recent annual fundamentals available at that date. We do not have
point-in-time score vintages, so the same score is attached to a company at every monthly
formation date, including formations in 2021 through 2025. This embeds forward-looking
information in the historical HALO filter. The magnitude of the resulting bias has not been
measured and should not be assumed small: it is plausibly limited for firms whose capital
intensity is stable, but may be material following investment cycles, restructurings,
mergers, or large asset disposals. Constructing historical score vintages, together with a
rule tying each score to the public release date of the underlying accounts, is the principal
extension required before these results could be treated as investable.

**Survivorship bias.** The universe is a 2026 selection-list snapshot applied across the full
history. It omits companies that left the index during the sample and includes names that
would not have been eligible earlier. This biases the price panel toward firms that survived
the period.

**Public-source data risk.** Yahoo fundamentals and adjusted prices may be incomplete,
subsequently revised, or incorrectly mapped to a security. The 69 manual ticker overrides
described above are evidence that silent mismatches occur and are not always detectable from
the data alone; we have corrected those we identified, but cannot rule out residual errors.

**Fiscal and FX mismatch.** We take each company's latest annual figures irrespective of its
fiscal year end, and translate them at spot rates. Both choices are acceptable for a
cross-sectional ranking, which is all the score is used for, but neither is period-exact, and
the resulting levels should not be compared as though they were harmonised accounts.

Taken together, the first two limitations mean that results over the full 2021–2026 window
are best understood as exploratory association tests rather than point-in-time investable
backtests. We report them on that basis throughout.
