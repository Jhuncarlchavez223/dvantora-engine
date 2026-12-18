# 04 — Signals and Scoring

**Status:** APPROVED (v1.0 starting priors) — 2026-08-27
**Prerequisite reading:** `00-overview.md`, `02-data-model.md`, `07-data-sources.md`
**Implements:** `weights_version = "1.1"` (1.1 adds gate G5 in §6), `method_version = "1.6"` (1.1 added the live Advertising input in §4.3; 1.2 added a live Trends input, replaced in 1.3 before any use beyond testing; 1.3 measures Demand on a group of searches in §4.1 and Trends against other trades in §4.6, and moves the price basket to v2 in §4.5; 1.4 adds searches that name the place to Demand, Trends, Customer value and Advertising, and adds Darwin; 1.5 compares Business density with what is usual for the trade in §4.4; 1.6 gives Business density its first live source, official counts by state, in §4.4; weights and thresholds unchanged)

This document defines how evidence becomes a number. It is the product.

> **Everything here is a versioned starting prior, not a measurement.** The weights,
> the curves, the thresholds and the gates were reasoned from Dvantora's economics,
> not fitted to data. They are to be **recalibrated after the first ~30 real market
> runs**. `weights_version` and `method_version` are stamped on every score and
> report so a recalibration never silently changes the meaning of a past result.

---

## 1. The two-stage shape

```
evidence ──normalise──> six sub-scores (0-100, each with confidence)
                              │
                              ├──weighted combine──> opportunity_score (0-100)
                              │
                              └──gates──────────────> verdict (pursue/watch/pass)
```

**Gates cap the verdict. They never change the score.** A market with a good number
and a disqualifying weakness keeps its number and loses its recommendation. This
keeps the score honest and the advice conservative, and it lets the report say
exactly why the recommendation was held back.

---

## 2. Weights

| Signal | Weight | Rationale |
|---|---:|---|
| Demand | **0.25** | The ceiling on everything else. A market nobody searches for cannot be rescued by margins or weak competition. |
| Competition | **0.20** | The cost side. Auction depth and aggregator dominance decide whether entry is affordable at all. |
| Customer value | **0.20** | The other half of unit economics. A high-value job market at moderate volume beats a low-value one at high volume. |
| Business density | **0.15** | For a lead-generation operator this is the buyer pool — who will actually pay for the leads. Also the best-measured signal. |
| Advertising activity | **0.10** | Most of its information is already carried by Competition (auction depth) and Customer value (CPC). Weighting it higher double-counts the same evidence. Its unique contribution is momentum. |
| Trends | **0.10** | Direction, not size. A modifier on the others. |

Sums to 1.00.

## 3. The formula

Each signal contributes in proportion to **importance × confidence**:

```
available = signals with a non-null sub-score

evidence_weight   = Σ_available (wᵢ × cᵢ)
opportunity_score = Σ_available (wᵢ × cᵢ × sᵢ) / evidence_weight

coverage   = Σ_available wᵢ / Σ_all wᵢ
confidence = evidence_weight / Σ_all wᵢ
```

Weighting by confidence as well as importance is deliberate. Customer value carries
0.20 of the score on the weakest evidence in the system — `07 §6.5` caps its
confidence at 0.45 because it is a proxy, not a measurement. Confidence-weighting
means thin evidence automatically contributes less, instead of the weight being
fudged downward to compensate. The weights then mean what they say.

Renormalising over available signals means a missing signal lowers `coverage` and
`confidence` without dragging the score toward zero.

**Insufficient evidence.** If `coverage < 0.5` the run does not score at all: status
`failed`, no `scores` row, no invented number (`00 §5`).

---

## 4. Normalisation curves

All curves output 0–100 where **higher is more attractive to the buyer**. This
inverts the plain-language sense of one signal: a high *Competition* sub-score means
competition is *weak*, and report wording must reflect that.

**A missing figure is never filled in.** If evidence lacks a figure its curve needs, the
signal is unavailable. A default would score like a real measurement.

### 4.1 Demand — logarithmic, monotonic

```
score = 100 × ln(searches / 100) / ln(50000 / 100),  clamped 0-100
```

Search volume is not linear in value: the step from 100 to 1,000 monthly searches
changes the business far more than 10,000 to 10,900. Floor 100 (below this a market
is not addressable), ceiling 50,000 (a metro-scale trade term).

Confidence 0.90 — the best-measured signal.

#### Live input — a group of searches (methods 1.3 and 1.4, 2026-12-15)

One word such as "plumber" misses most of the ways people look for a tradesperson.
Live Demand is the monthly average, over the latest 12 months, of **ten general searches
per trade plus three that name the place**, listed and versioned (`k2`) in
`engine/collectors/google_ads_taxonomy.py`.

1. Every trade has the same number, so a longer list never raises a score.
2. They are searches made to **hire** someone. Product and do-it-yourself searches are
   left out ("drain cleaning", "fence painting"): their clicks are cheap and their ad
   space is full, which is the pattern of shopping, not hiring.
3. Google reports identical figures for phrases it treats as one search. Two phrases
   whose 24 months match exactly are **counted once**.
4. A search without a full 24 months is left out, never filled in.
5. Counts are shown to two significant figures, because Google's are no finer.
6. Every search's 24 monthly counts are stored with the evidence (`history`), including the
   searches left out, so any total can be worked out again.

**Why the place name was added (1.4).** `k1` left out searches such as "plumber darwin".
In Darwin that is the busiest plumbing search of all, so the market looked far too small.

**Places.** A market is one or more Google locations. Google **adds up** overlapping
locations, so a market may only list ones that don't overlap. Darwin is the Darwin,
Palmerston and Litchfield council areas, which takes in the rural area; Alice Springs and
Katherine are left out. Its searches name both Darwin and Palmerston. That gives Darwin
three more searches than other places, so compare it with other cities as a guide only.
Trades within Darwin compare fairly.

### 4.2 Competition — monotonic, higher = easier to enter

```
difficulty = 0.50 × aggregator_share
           + 0.30 × min(paid_slots, 4) / 4
           + 0.20 × domain_concentration      where domain_concentration = 1 − distinct_domains/10
score      = 100 − 100 × difficulty
```

Aggregator share carries the most weight because directory dominance is the barrier
money cannot easily solve — outranking a national directory is a different problem
from outbidding a competitor. Paid slots proxy auction depth. Domain concentration
catches a top-10 owned by a few players.

Confidence 0.75.

### 4.3 Advertising activity — inverted U

```
p     = ln(count + 1) / ln(61)                  position on a log scale, 0-1
base  = 100 × (1 − ((p − 0.55) / 0.55)²)        peak at p = 0.55
score = clamp(base + clamp(growth_90d × 100, −15, +15))
```

**This is the signal most often modelled wrongly.** Zero advertisers is not a free
win — it usually means the market does not monetise. A saturated field monetises but
is expensive. The attractive position is a healthy, active, not-yet-crowded market,
so the curve peaks in the middle and falls away at both ends.

The momentum term (±15) is advertising's unique contribution: a market whose
advertiser count is rising is being validated by people spending their own money.

Band: `growing` if growth > 0.05, `declining` if < −0.05, otherwise by score.
Confidence 0.70.

#### Live input — ad-slot fill (method 1.1, approved 2026-09-23)

Google Ads Keyword Planner provides `competition_index`, which Google defines as
*"how competitive ad placement is for a keyword … the number of ad slots filled
divided by the total number of ad slots available"*, from 0 to 100. It measures
**how full the ad space is**. It does not measure how many advertisers there are,
or whether that number is growing. Per `07 §3`, it belongs to Advertising
activity, not Competition.

When live evidence carries `competition_index` instead of an advertiser count:

```
p     = competition_index / 100                  share of ad slots filled, 0-1
base  = 100 × (1 − ((p − 0.55) / 0.55)²)         the same inverted U and peak
score = clamp(base)                              no momentum term
```

| Ad slots filled | Score |
|---:|---:|
| 0 | 0 |
| 20 | 60 |
| 41 | 94 |
| 55 | 100 |
| 70 | 93 |
| 85 | 70 |
| 100 | 33 |

- **No momentum term.** Google gives no growth figure, so there is no ±15 bonus
  or penalty.
- **Confidence 0.60**, below the 0.70 of the full design, because this is one
  measurement where the design wants three (count, growth, fill).
- **Honest wording.** Headlines describe ad-slot fill ("Ad slots crowded",
  "Healthy ad competition", "Few ads competing", "No ads competing") and never
  "advertiser count rising". The note states count and growth are not measured.
- **No data means unavailable.** When Google returns no `competition_index`, the
  signal is unavailable. It is never treated as 0, which would falsely mean "no
  ads at all".

- **Two searches since method 1.4.** The trade's main search is measured with and
  without the place name, averaged by how often each is made.

The advertiser-count path above is unchanged and still applies to evidence that
carries `advertiser_count`.

### 4.4 Business density — saturating, against what is usual for the trade

```
per_10k = business_count / population × 10000
score   = 100 × per_10k / (per_10k + typical_per_10k)
```

`typical_per_10k` is the same trade's rate across the comparison places, **from the same
source**. The usual level scores 50, double scores 67, and half scores 33.

Very few businesses means nobody to sell leads to. Past a point, more businesses stop
adding value — hence saturation rather than unbounded growth. How hard they make it to win
belongs to Competition (§4.2), so crowding is not counted twice.

**Why this changed (method 1.5, 2026-12-15).** Methods up to 1.4 used a fixed 0.5 in place of
`typical_per_10k`. IBISWorld estimates about 28,600 plumbing businesses in Australia, or
roughly 10 per 10,000 people, which scored 95. Nearly every place would have scored above 90,
so the signal could not tell markets apart. A fixed number cannot work: trades differ in how
common they are, and sources differ in how much they count. No live report used the old
curve, because the signal has never had a live source.

No population, or no usual level, means no score. The old fallback on the plain count is
gone, because it only measured how big the place was.

⚠️ `business_count` is a **sample, not a census**: it includes only listed businesses.
Comparing like with like cancels much of that, but not a place that is listed worse than others.

Confidence 0.80 is a ceiling, to be set again for the source when one is connected.

**Live source (method 1.6, 2026-12-18): ABS official counts, by state** (`07 §5.0`). The
count is every business registered for GST in the trade's ANZSIC class, by the state of its
main address, at 30 June 2025. `population` is the **state's**, sent with the count, so both
describe the same place, and `typical_per_10k` is the same class across Australia. So a city
is scored on its state: Darwin on the Northern Territory. Confidence **0.60**: a full count,
not a sample, but of a wider area than the market. Locksmiths and house cleaning have no
matching class and stay "not measured".

### 4.5 Customer value — logarithmic ratio, bounded

```
ratio = cpc / cpc_basket_median
score = clamp(50 + 35 × log₂(ratio))
```

Advertisers bid roughly in proportion to what a conversion is worth, so CPC relative
to a reference basket of trades is the best-correlated observable proxy. A *relative*
measure is far more defensible than an absolute dollar claim. Logarithmic and bounded
so one outlier CPC cannot saturate the signal.

**Confidence is capped at 0.45** (`07 §6.5`). This signal has a structurally lower
ceiling than the other five and must be described in reports as an estimate derived
from bidding behaviour and published pricing — never as a measured figure.

#### Reference basket — v3 (2026-12-15; v1 approved 2026-09-23)

The live source is Google Ads Keyword Planner historical metrics
(`engine/collectors/google_ads_value.py`). `cpc` and `cpc_basket_median` are both
Google's 12-month **average cost per click**, in the market's own location.

**Basket** — 12 local, hands-on trades bought by the same kind of customer,
spanning low- to high-value jobs:

> electrician · plumber · carpenter · house painter · roofer · landscaper ·
> house cleaning · pest control · locksmith · air conditioning repair ·
> concreter · tiler

**Rules**

1. The trade and the whole basket are priced in **one** Google Ads request.
2. The trade is **removed from its own basket**, so it is compared only with
   other trades.
3. The **median** is used, not the mean, so one inflated trade (for example
   locksmith emergency call-outs) cannot skew the reference.
4. At least **8** basket trades must return a price above zero; otherwise the
   signal is **unavailable** rather than a thin estimate.
5. Every evidence row stores `basket_version`, each basket trade's price, and the
   number priced. Changing the basket means a new version, so old reports always
   show which basket produced them.

**First live observation — Plumbing, Brisbane (2026-09-23, basket v1).** Plumber CPC
$52.48 AUD against a basket median of $13.63 (11 of 11 priced; median trade:
concreter), a ratio of 3.85×. That is the highest price in the basket and scores
**100** after clamping — the raw formula gives about 118. The signal is working
as designed, but a score pinned at the ceiling cannot separate "expensive" from
"extremely expensive". Record this for the §8 recalibration review; the curve is
**not** changed here.

**v2 change:** "painter" returned only $2.11, because the single word also matches
art-related searches. v2 uses "house painter" instead.

**v3 change (method 1.4):** every trade, in the basket or out of it, is priced on its main
search **with and without the place name**, averaged by how often each is made. Two reasons:
in a small city Google often has a price only for the search naming the place, and one
search alone gave odd prices (§8.1).

### 4.6 Trends — linear on slope, granularity-penalised

```
score = clamp(50 + yoy_slope × 200)
```

50 is flat. A ±0.25 annual slope reaches the bounds.

Band: `growing` if slope > 0.03, `declining` if < −0.03, else `moderate`.

**Granularity penalty.** Trend series for low-volume local terms are often sparse at
city level (`07 §7.1`). When the series was measured at a coarser geography than the
market, confidence is reduced and the fact is recorded:

| Measured at | Confidence multiplier |
|---|---|
| city / suburb (matches market) | 1.00 |
| admin1 (state) | 0.80 |
| country | 0.60 |

Base confidence 0.70. A trend drawn from national data and labelled as the city would
breach evidence-first, so `notes` always states the geography used.

#### Live input — change against other trades in the same city (method 1.3, 2026-12-15)

Method 1.2 scored a trade's own year-on-year change. Checking all 50 supported markets
showed why that is wrong: Google's counts were **down for 48 of 50**, usually by 10-30%.
A fall that large and that widespread is about Google, not about any one market, and it
would have marked almost every market as declining and capped it at Watch (G4).

```
relative_change = (1 + this trade's change) / (1 + median change of the other trades) − 1
```

- Both changes compare the newest 12 months with the 12 before, on the §4.1 searches.
- The comparison is with the other supported trades **in the same city**. At least 5 must
  have enough volume, otherwise the signal is unavailable (`trend_benchmark_too_small`).
- The existing curve applies to `relative_change`.
- Band: `growing` above **+0.10**, `declining` below **−0.10**. The wider band is
  deliberate: both sides are rounded counts, and small gaps are noise.
- Confidence **0.50**: a relative measure of rounded counts.
- The report always shows both real changes, so a shared fall is never hidden.
- Unavailable, never guessed, when a year has under 1,200 searches
  (`trend_volume_too_low`) or the history is short (`trend_history_too_short`).

This says whether a trade is doing better or worse **than its neighbours**. It cannot say
whether local demand as a whole is shrinking.

---

## 5. Thresholds

| Verdict | Score |
|---|---|
| **Pursue** | ≥ 70 |
| **Watch** | 45 – 69 |
| **Pass** | < 45 |

A calibration starting point. The real test is the **base rate**: Pursue should be
uncommon — roughly 15–25% of markets researched. If early real runs return Pursue far
more often, the bar is too low and moves in `weights_version 1.1`.

---

## 6. Gates

Gates only ever **lower** a verdict. Every gate that fires is recorded on the score
and surfaced in the report, so the reasoning is visible.

| # | Gate | Condition | Effect |
|---|---|---|---|
| **G1** | Demand floor | demand sub-score < 30 | cap at Watch |
| | | demand sub-score < 15 | force Pass |
| **G2** | Confidence gate | overall confidence < 0.50 | cap at Watch |
| **G3** | Monetisation evidence | **both** advertising **and** customer value are materially absent | cap at Watch |
| **G4** | Decline guard | trends band is `declining` | cap at Watch |
| **G5** | Cost evidence | competition is absent | cap at Watch |

**G1** — no volume, no business. Below the lower floor the market is not addressable
and the number must not be allowed to imply otherwise.

**G2** — a "Pursue" issued on thin evidence contradicts evidence-first (`00 §6`).
This gate can fire on full coverage with uniformly weak confidence, which is exactly
the case it exists for.

**G3 — an evidence-presence gate, not a numeric one.** Advertising activity and
customer value are the two signals that speak to whether a market *monetises*. If
neither produced usable evidence, the run has no basis for recommending spend,
however good demand and density look. It is deliberately defined on the **absence of
evidence** — no thresholds on advertiser counts or CPC values — because any numeric
cutoff here would be invented rather than derived. Once real runs exist, a calibrated
numeric condition may be added in a later version.

**G4** — a healthy snapshot of a shrinking market is a trap. Today's numbers describe
a position that is eroding.

**G5 — added in weights 1.1 (2026-12-18).** Competition is the cost side: whether winning
customers is affordable at all. With Business density connected, five signals reach an
overall confidence of 0.515, which clears G2 with Competition still missing. A Pursue there
would recommend spending a client's money with no evidence on cost, so G5 holds it at Watch
until Competition has a source. Like G3, it is about the absence of evidence, not a number.

---

## 7. What is stored

| Field | Where | Purpose |
|---|---|---|
| `score`, `confidence`, `band`, `inputs`, `notes` | `signals` | Per-signal detail the report renders |
| `method_version` | `signals` | Which curves produced it |
| `opportunity_score`, `verdict`, `confidence` | `scores` | The headline |
| `weights_version` | `scores` | Which weights, thresholds and gates applied |
| `gates_applied`, `coverage` | report `provenance` | Why the verdict was capped |

`gates_applied` is an additive field on the report payload; `05 §10` permits new
response fields inside v1 and requires clients to ignore unknown ones.

---

## 8. Recalibration protocol

After ~30 real market runs:

1. Check the Pursue base rate against the 15–25% target.
2. Check whether any sub-score is effectively constant across markets — a signal that
   never varies is carrying weight it does not earn.
3. Check how often each gate fires. A gate that never fires is untested; one that
   fires on most runs is doing the thresholds' job and belongs in the curve instead.
4. Re-derive, bump `weights_version` to `1.1`, leave existing reports stamped `1.0`.
   Do not re-score historical runs silently.

### 8.1 First 50 live markets (2026-12-15, method 1.3)

Ten trades in five cities, four of six signals measured. Scores ran from 36 to 87, with
44 Watch, 6 Pass and no Pursue.

- **Pursue is unreachable today.** With Competition and Business density missing, overall
  confidence is 0.425, so G2 caps every market at Watch. This is correct, not a fault.
- **Customer value is pinned at 100 in 11 of 50 markets.** It cannot separate "expensive"
  from "very expensive" there. Candidate for recalibration.
- **Single prices can be odd.** "locksmith" cost about $8 a click in Perth and $28-76 in
  the other cities. One search sets this signal; pricing the whole group would be steadier.
- **Search volume alone can mislead.** Carpentry in Sydney has about 8,200 searches a
  month, yet Google forecasts only about $490 of ad spend on them.

No weight, threshold or curve was changed on the strength of this.

### 8.2 Sixty live markets (2026-12-15, method 1.4)

The same trades with place-name searches, plus Darwin. Scores ran from 23 to 88, with 53
Watch, 7 Pass and no Pursue (still unreachable, for the reason in §8.1).

- For the 50 markets scored before, the middle change was +2 points, from -4 to +17. House
  painting moved most: "painters brisbane" and similar searches carry much of its demand.
- Customer value is now pinned at 100 in 5 of 60 markets, down from 11 of 50.
- Locksmith clicks still cost about $9 in Perth when pooled, so that is not one odd search.
- **Darwin is a small market.** Plumbing is its best trade at 52.91, with about 910 searches a
  month and room for about $460 a month of exact-match ads. Air conditioning (52.90) and
  locksmith (52.25) are level with it for practical purposes.
- **Darwin's trends are weak evidence.** Its counts are small, so a few searches move them a
  lot: three trades hit 100 and two fell below 10.

No weight, threshold or curve was changed on the strength of this.

---

## 9. Context that is shown but never scored

**Ad budget estimate.** For $500, $1,000, $2,500 and $5,000 over 30 days, the report shows a
range of clicks on the §4.1 searches between two estimates:

1. the budget divided by the average price advertisers have paid, weighted by searches;
2. Google's own forecast for the same searches at **exact match**. It starts two days ahead: Google
   needs a future date in the account's time zone, which can be a day ahead of UTC.

Broad or phrase matching is not used: for Brisbane plumbing it forecast $8 clicks on
searches that cost about $67, by including loosely related ones. Where Google forecasts
too few searches to spend the budget, the report says so and leaves out bigger budgets,
which would buy the same clicks. It never predicts enquiries,
customers or revenue, because there is no evidence for them.

**Jobs people look for (`j1`).** Each trade is split into four to six jobs, such as "Hot
water" and "Blocked drains and toilets", with exactly **five searches each**
(`engine/collectors/google_ads_jobs.py`). The report shows each job's share across
Australia and its searches here.

- Jobs are ranked by local searches only when they add up to at least **500 a month**.
  Below that, most local counts are Google's smallest number and can't rank anything, so
  the order comes from all of Australia and the report says so.
- This is what people type, **not what businesses are called out for**. Google Ads has no
  data on call-outs, and many people only search for the trade.
- The result depends on which five searches stand for a job. It is a guide, never a score.

Neither can change a score, and failing to get one never fails a run.
