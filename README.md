# PLO Hero Leak Finder

Offline PLO4 hand review for CoinPoker and iPoker. Your hands stay on your computer.

**0.4.1 beta** · [Download the latest Windows x64 release](https://github.com/Texonja/plo-hero-leak-finder/releases/latest)

![HeroDemo hand review with a flop call, a preflop limp-reraise and the suggested alternatives](docs/screenshots/main.png)

## Review your play

- **Mistakes** keeps the first flagged decision in each hand and sorts those decisions by the amount in play. A card shows a different play when there is a specific alternative.
- **Recurring leaks** brings together mistakes in the same spot across several sessions. Pick a group to replay its biggest examples.
- **Mistakes by month** shows hands played and mistakes per 100 hands. **Top leaks** shows spots where you lose the most compared with the pool.
- **Your style vs the pool** shows where you play differently. **Luck and variance** compares the cards you got with the odds.

Try the missed squeeze in HeroDemo hand `9000020001`. After an open and four calls, Hero flat-called 2.5 BB with aces from the big blind. The app suggests squeezing for value. [See a hand at the replay table](docs/screenshots/replay.png).

**Decision judge.** The judge follows one rule: a false alarm is worse than a missed mistake. Criticizing a well-played hand teaches the wrong lesson, so the model stays silent unless it is confident. It runs locally and was developed using 100000 decisions graded by the large language model OpenAI Sol 6.2.

On an independent test of 10000 decisions, it flagged 848. Sol confirmed 601 as mistakes, graded 247 as unclear and judged none as correct. That caution has a price: the judge catches about 57% of the decisions Sol called mistakes, most often preflop and least often on the river. The rest go unflagged by design. [Methodology](docs/METHODOLOGY.md)

## Quick start

1. Download the Windows x64 ZIP from the [latest release](https://github.com/Texonja/plo-hero-leak-finder/releases/latest) and extract it.
2. Run **START.BAT**. No Python installation is needed.
3. **Library → HeroDemo** opens on **All hands**. Of 644 sample hands, one is a CoinPoker Splash pot, leaving 643 hands in review. For your own hands, use **Import** and set your names under **Player → Personal Hero aliases**.

Run from source with `python launch.pyw` using Python 3.11 or later and Tk.

[User guide](docs/USER-GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Sources and sample provenance](SOURCES.txt)

## License
MIT, see [LICENSE](LICENSE).
