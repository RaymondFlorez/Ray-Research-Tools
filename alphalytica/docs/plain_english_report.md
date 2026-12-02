# When will the Russia-Ukraine war end? What the numbers can and can't tell you

*As of 2 December 2026. The war was still being fought on 30 November 2026, 4 years and 9 months after the
full-scale invasion.*

## The short version

Based on how long comparable wars have lasted, there's roughly:

- a **1 in 3** chance the war ends within a year (by late 2027)
- a **coin-flip** chance it ends within two years (by late 2028)
- a **4 in 5** chance it ends within five years

The middle estimate for the end date is around **November 2028**. The honest range runs from a few
months from now to the mid-2030s.

Take those numbers with real skepticism. In 2022 the same method said this war would probably be over by
2024. It wasn't. The model has learned from that, but slowly.

## How the forecast works

It looks at every war between states since 1823 that we have data for: 95 from the Correlates of War
project plus recent ones from Uppsala University's conflict data. Then it asks: of the wars that had already
lasted about 4¾ years, how much longer did they go on?

We tested 13 different forecasting methods by pretending to stand at past dates (1880, 1890, ... 2000) and
forecasting wars we hadn't "seen" yet. The winner was the simplest one that accounts for a basic pattern:
**the longer a war has lasted, the less likely it is to end in any given year.** Wars that survive their
first year or two tend to be the ones where neither side can force a result.

The fancier methods lost. They used information like each side's military and economic strength, whether a
great power was involved, and which century it was. Those factors predicted *worse* than ignoring them.
That surprised us less than it might surprise you; the same thing has been found for civil wars.

## Why you shouldn't treat the number as gospel

**Very few wars last this long.** Out of 96 wars in the database, only 4 definitely lasted longer than this
one has so far: the Paraguayan war of the 1860s, World War II, the Vietnam war and Iran-Iraq. The forecast
leans heavily on that handful.

**The model got this war wrong early.** Here is what it would have said about the chance of the war ending
within two years:

| Date of forecast | Chance it ends within 2 years |
|---|---|
| March 2022 | 80% |
| December 2022 | 71% |
| June 2024 | 60% |
| November 2026 | 51% |

Each forecast before November 2026 that has come due was wrong in the same direction. One war can't prove
a method is broken. But it's a warning that this war may be more durable than history suggests.

**The method leans toward wars ending too soon.** When we checked it against past wars that were already
running, they tended to last longer than it predicted. About a third of them ended in the latest fifth of
its forecast range, when it should have been a fifth. So the true odds of the war ending within two years
are probably lower than 51%. Our best guess is somewhere between about 35% and 50%.

**Different reasonable methods disagree.** The second- and third-best methods in our tests give a 33-39%
chance of ending within two years, against our headline 51%. If you think this war is unusually stubborn,
those lower numbers are the ones to lean on.

**The forecast only knows the war's age.** It doesn't use news about negotiations, Western aid, Russia's
economy or the front line, and that's on purpose. We found no historical evidence showing those things
reliably predict when interstate wars end, so we didn't let them move the main number. We built a separate
"what if" tool for that (below).

## What's happening to Ukraine's population

Estimates of Ukraine's population conflict wildly. A minister says 22-25 million; demographers say 28-30
million. We combined all the independent estimates in a model that tracks how reliable each source tends to
be and makes sure people aren't counted twice.

Best estimate for late 2026:

- **28.6 million** people living in government-controlled Ukraine (likely range 24-32 million), down from
  about 35 million before the invasion
- of those, about **3.8 million** are displaced from their homes inside the country
- about **4.9 million** refugees abroad. This one is very uncertain (1.5 to 10.7 million) because nearly
  all refugee figures trace back to a single source, UNHCR.

## The "what if" scenarios

We built a simulator that tracks Ukraine's population by age, its economy, foreign support and political
cohesion month by month. It lets you ask questions like "what if Western aid drops sharply?" The answers
are conditional: *if* these assumptions hold, *then* this follows. We don't say how likely any scenario is,
because there's no sound way to estimate that.

A few results, three years out:

- **Aid drops, and you assume that pushes Ukraine toward a settlement:** the chance the war ends within two
  years rises from about 52% to 69%. Without that assumption, aid cuts change the economy but not the war's
  length. Nobody has measured how strong that link is. The number depends almost entirely on what you
  assume about it.
- **Refugees come home in large numbers:** government-controlled population is about 28.2 million in three
  years instead of 27.2 million.
- **Severe economic contraction:** the output index falls to 0.73 of today's level instead of 0.86.

## What would change our minds

- An actual ceasefire or settlement. The forecasts get scored and this war joins the historical record.
- Better historical data. Exact end dates instead of years, and records of *how* wars ended (ceasefire,
  deal or victory).
- Evidence from past wars that economic strain or aid cuts measurably shorten wars. That would let the
  scenario links move from assumption to estimate.

## The fine print

- The Ukrainian figures were copied from published sources found by web search (UNHCR, IOM, Ukrainian
  demographers, the National Bank, and international damage assessments). They were not pulled straight
  from the official databases, because the build environment couldn't reach them. Each figure links to
  its source.
- Every forecast is stored in a tamper-evident log, so nobody, including us, can quietly revise a past
  prediction.
- This project models national conditions and how long the war lasts. It does not model military
  operations.
