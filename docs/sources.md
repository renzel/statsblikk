# Sources: how Statsblikk collects from regjeringen.no

Mapped on 7 December 2026 with polite requests against live `regjeringen.no` pages (saved in `tests/fixtures/`, with private names in `Klagesaker mv.` redacted to synthetic placeholders).

## robots.txt & politeness

- `https://www.regjeringen.no/robots.txt` sets `User-agent: *` with no `Crawl-delay`; Statsblikk still pauses `1.2s` between requests and identifies itself as `Statsblikk/0.1`.
- **Disallowed:** `/Utilities/RSSEngine/*` (RSS feeds are disallowed for automated agents!), `/api/*`, `/no/api/*`, `/no/dokumentarkiv/*`, and query-filtered listing URLs (`?documenttype`, `?topic`, `?ownerid`, `?from`, `?to`, `?type`, `?sortby`, etc.).
- **Allowed:** Clean paginated listing URLs (`?page=N`) and individual document/article pages.
- **Terms & public-repo copyright boundary:** `regjeringen.no` has no open licence covering body text. Statsblikk never commits raw scraped HTML, `#horingsbrev` text, or PDFs to git—only structured metadata, a SHA-256 `source_hash`, and freshly written plain-language AI summaries with direct links back to `regjeringen.no`.

## 1. Høringer (`/no/dokument/hoyringar/id1763/`)

- **List:** `https://www.regjeringen.no/no/dokument/hoyringar/id1763/?page=N` (20 items/page, `Side N av M`).
- **Detail page:** `/no/dokumenter/<slug>/id<N>/`. Keyed on `horing:<N>` (slugs can change).
- **Fields:** `<h1>` title, `<span class="owner">` ministry, `<span class="date">Dato: DD.MM.YYYY</span>`, `Status:` (`På høring` / `På høyring` = open), `Høringsfrist: DD.MM.YYYY`, `#horingsbrev` factbox HTML text, and primary PDF fallback link under `/contentassets/` or `/globalassets/`.
- **Privacy:** Statsblikk never fetches `?showSvar=true` consultation answers.

## 2. Proposisjoner og meldinger til Stortinget

- **Proposisjoner list:** `https://www.regjeringen.no/no/dokument/prop/id1753/?page=N` (50 items/page, `Side N av M`). Keyed on `prop:<N>`.
- **Meldinger list:** `https://www.regjeringen.no/no/dokument/meldst/id1754/?page=N` (20 items/page, `Side N av M`). Keyed on `meldst:<N>`.
- **List markup:** Same `<li class="listItem">` pattern as Høringer (`<h2 class="title"><a href=...>`, optional `<h3 class="sub-title">`, `<span class="date">`, `<span class="department">`, `<p class="excerpts">`).
- **Detail page:** Exposes clean Dublin Core metadata (`DC.Title`, `DC.Creator`, `DC.Date`, `DC.Type`, `DC.Description`), full abstract in `<div class="article-ingress">`, optional `<h3>` subtitle inside `<header class="article-header">`, chapter link `/?ch=1`, and full PDF under `/contentassets/.../pdfs/...pdf`.

## 3. Offisielt fra statsråd (`/no/aktuelt/offisielt-fra-statsrad/offisielt-fra-statsrad1/id30297/`)

- **List:** `https://www.regjeringen.no/no/aktuelt/offisielt-fra-statsrad/offisielt-fra-statsrad1/id30297/?page=N` (20 items/page, `Side N av M`).
- **Detail page:** Friday cabinet meeting summary (`<div class="article-body">`), structured cleanly into numbered `<h2>` sections (`Proposisjoner og meldinger`, `Forskrifter`, `Sanksjoner og ikrafttredelser`, `Utnevnelser mv.`, `Klagesaker mv.`, `Andre saker`) with `<h3>` ministry subheadings and optional `<p>Relatert:</p><ul style="list-style-type: link-list;">` links.
- **Grouping:** Items are grouped per `(section, ministry)` block (`statsrad:<page_id>:<section-slug>-<ministry-slug>`) so multi-paragraph cabinet reshuffles or related regulations stay intact with their `Relatert:` links.
- **Intentional exclusions:**
  - `Proposisjoner og meldinger` is skipped to avoid duplicating bills/white papers already collected with richer abstracts by `dokumenter.py`.
  - `Klagesaker mv.` is skipped completely because it names private individuals appealing administrative decisions.

## Not collected (named in page footers)

- Press releases, speeches, and daily news (`Aktuelt`)
- Parliamentary committee hearings, debates, and votes at Stortinget
- Agencies outside `regjeringen.no` (NVE, Miljødirektoratet, DSB, Skatteetaten, etc.)
- Individual administrative appeals (`Klagesaker mv.`) and consultation answers (`?showSvar=true`)
