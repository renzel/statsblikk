# Statsblikk

En enkel, uavhengig og åpen ukesoversikt over hva regjeringen faktisk foreslår og vedtar på [regjeringen.no](https://www.regjeringen.no/) — skrevet i vanlig norsk (*klarspråk*), uten pressemeldingsstøy og uten departementssiloer.

**Statsblikk er ikke et offisielt statlig nettsted.** Oppsummeringene lages automatisk med KI (Anthropic Claude) basert på offentlige dokumenter fra `regjeringen.no`, er merket som **AI-oppsummert**, og lenker alltid rett til originalkilden.

## Hva siden dekker (v1)

- **Høringer** — åpne forslag med høringsfrist (kun informasjon og lenke)
- **Proposisjoner til Stortinget** — lov- og budsjettforslag fra regjeringen
- **Meldinger til Stortinget** — stortingsmeldinger om politikk og reformer
- **Offisielt fra statsråd** — fredagens formelle vedtak (forskrifter, sanksjoner, ikrafttredelser, utnevnelser og øvrige vedtak; individuelle klagesaker utelates av personvernhensyn)

## Hva siden ikke dekker

- Pressemeldinger, taler, kalenderhendelser og daglig nyhetsstrøm på `regjeringen.no`
- Stortingsbehandlingen, komitéhøringer og endelige voteringer i Stortinget
- Underliggende etater og direktorater (NVE, Miljødirektoratet, DSB, Skatteetaten m.fl.)
- Individuelle klagesaker fra statsråd og innsendte høringssvar (`?showSvar=true`)

## Kom i gang lokalt

```bash
uv sync

# Hent saker, oppsummer med Claude (krever ANTHROPIC_API_KEY) og bygg dist/
uv run statsblikk update --since 2026-10-01

# Eller bygg lokalt uten nettverk/KI fra eksisterende data/
uv run statsblikk build

# Forhåndsvis i nettleser
uv run statsblikk preview --open
```

## Automatisk drift og Cloudflare

Workflowen [`.github/workflows/update.yml`](.github/workflows/update.yml) kjører automatisk **man–fre kl. 13:00 UTC** (rett etter fredagens statsråd), lagrer metadata og oppsummeringer i `data/items/YYYY-MM.json`, og pusher til `main`. Cloudflare Workers (koblet direkte til repoet via [`wrangler.jsonc`](wrangler.jsonc)) bygger og publiserer `dist/` automatisk ved hver push.

Legg inn denne hemmeligheten i GitHub-repoet (*Settings → Secrets and variables → Actions*):

| Secret | Brukes til |
|---|---|
| `ANTHROPIC_API_KEY` | Klarspråk-oppsummeringer med Claude (stoppes automatisk ved `max_run_usd` i `config/topics.toml`) |

For manuell backfill, kjør workflowen under *Actions → Update Statsblikk Data → Run workflow* med `since` satt til ønsket startdato.

## Utvikling og tester

```bash
uv run pytest -q
uv run ruff check src tests
uv run ty check src
```

## Dokumentasjon og konfigurasjon

- [`docs/sources.md`](docs/sources.md) — hvordan hver kilde på `regjeringen.no` hentes, hva `robots.txt` tillater, og personvernavgrensninger.
- [`config/topics.toml`](config/topics.toml) — faste livstemaer, KI-modell og kostnadsgrense per kjøring.
- [`config/overrides.toml`](config/overrides.toml) — manuelle rettelser per sak (overstyrer KI og viser merket *Redigert manuelt*).
