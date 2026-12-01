# Demo page remembers the reporter (1 Dec 2026) — short design

Approved by Omar on 1 Dec 2026 (option A).

## Why
Omar tested the reward flow on two days and saw a different reporter each day. Cause: `/demo`
kept the random reporter ID in memory only (30 Nov rule), so every reload or new day was a
new reporter with 0 points. The real app keeps the ID on the phone; the demo should behave
the same way.

## Approaches
- **A. Remember the ID in the browser (picked).** Small, page only, fixes what Omar saw.
- B. Our own citizen sign-up / login in the backend. 2-3 days, may clash with the frontend
  team's login; SMS codes cost money (budget ₹0). Not now.
- C. Login by the frontend team's tool (Supabase); the backend checks their login and links it
  to the reporter profile. Later, after asking the team who owns citizen login.

## Design
- `/demo` reads the reporter ID from browser storage (`localStorage`, key
  `travex-demo-reporter-id`) when it opens. If there is none, or it is not a valid ID (same
  rule as the backend: 16-128 of `A-Z a-z 0-9 _ -`), it makes a new random one and saves it.
- "Act as a new reporter" makes a new ID and saves it in place of the old one.
- Every read and write is wrapped in try/catch: in a private window or with storage blocked
  the page works as before (memory only).
- The page says "remembered in this browser" next to the reporter.

## Limits (told to Omar)
- The browser keeps this per link: `127.0.0.1:8000`, `localhost:8000` and the Wi-Fi address
  each have their own reporter; if the Mac's Wi-Fi address changes, the Wi-Fi link is a new
  reporter.
- Chrome and Safari (and private windows) are different reporters. Only a login (C) joins them.

## Not changed
Backend, API, database (no migration), what is stored (only a keyed hash of the ID).

## Builder's calls
Storage key name; the wording of the note (EN + HI).
