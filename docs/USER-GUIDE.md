# PLO Hero Leak Finder user guide

## Get started

Extract the Windows x64 ZIP and run **START.BAT**. Open **Library → HeroDemo** for
the sample hands, or use **Import → Import files** or **Import → Import folder**
to open your own completed PLO4 hands. Set your screen names under
**Player → Personal Hero aliases**, one name per line under the right room.

Folder import reads subfolders. ZIPs with native CoinPoker text or iPoker XML
work too, as do HM2 exports with the original iPoker histories. Reimporting
skips hands you already have. **Import → Import history** shows what was skipped
and why.

## Hand review

- **Mistakes** shows the first flagged decision in each hand, biggest first.
  The amount in play is the pot plus any chips you put in on that decision.
  If the app has a specific alternative, the card shows it. A model flag on
  its own says **Likely mistake**.
- **Recurring leaks** groups the same type of mistake once it occurs at least
  10 times across 3 sessions. Pick a group to see its biggest examples.
- Use **Hands** to choose the last session, the session before that, the last
  five sessions, a month, or all hands. Both lists use the same selection.
  HeroDemo starts on **All hands**. Your library starts on **Last 5 sessions**.
  A gap of more than 45 minutes
  between hands in a room starts a new session.

CoinPoker Splash pots stay in your library and count toward **Luck and variance**.
Hand review and the other reports skip them because the extra money changes
the price of a call. A regular Splash Fee does not exclude a hand.

**Open table** starts the replay just before the decision. Use **Reveal action
& outcome** to see your play, the rest of the hand and any review notes. Use
**Amounts** to switch between currency and BB. **Full hand history** opens the
original local record.

![HeroDemo on the flop before the decision, with stacks and action history in BB](screenshots/replay.png)

## Reports

- **Mistakes by month** shows hands played and mistakes per 100 hands. Each
  hand counts at most once, for its first flagged decision.
- **Top leaks** shows clear losses compared with the pool, in BB per 100
  hands. Double-click a spot to open its hands. The hands you play into a
  spot also affect its results.
- **Your style vs the pool** shows clear differences in how often you make
  a play. A difference in style is not a mistake.
- **Luck and variance** compares the cards you got with the odds. These
  results do not affect the advice.

The first time an older library needs a report index, the app shows progress.
Later imports update the reports as the app prepares the new hands.

## Local data

The app works offline. Your hands, aliases and reports live on this computer.
For an upgrade that changes the database format, the app saves a copy in the
library's backups folder first. On Windows the local log is normally under
`%LOCALAPPDATA%\PLO Hero Leak Finder\errors.log`.

If the Decision Judge model is missing or damaged, the app stops before opening
your library. Extract the complete Windows ZIP into a new folder and run **START.BAT**.
Your hand histories stay in the same local library.

[Architecture](ARCHITECTURE.md) · [Methodology](METHODOLOGY.md) · [Sources](../SOURCES.txt)
