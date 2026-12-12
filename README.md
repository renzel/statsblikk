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

## Automatisk drift på macOS

En lokal [LaunchAgent](scripts/macos_update.py) kjører **mandag–fredag kl. 14.00 lokal tid** mens brukeren er innlogget. Hvis Macen sover, kjører jobben når den våkner. Flere tapte kjøringer under søvn slås sammen til én. Jobben kjører ikke når Macen er avslått eller brukeren er logget ut.

Hver kjøring kloner `main` fra `origin` i en midlertidig mappe, henter saker, oppsummerer med Claude og bygger nettstedet. Bare endringer i `data/` blir committet og pushet. Hvis en kilde feiler, avbrytes publiseringen. Lokale endringer i utviklingsmappen blir liggende urørt. Cloudflare Workers bygger og publiserer ved push til `main` via [`wrangler.jsonc`](wrangler.jsonc).

### Oppsett og kontroll

Bruk en Mac med Git, uv og Xcode Command Line Tools. Git må kunne klone og pushe uten spørsmål i terminalen, også ved eventuell signering. Claude bruker Anthropic SDK-ens lokale innlogging og kostnadsgrensen i `config/topics.toml`. Jobben leser ikke `~/.zshrc` eller GitHub-hemmeligheter. Uten gyldig tilgang til Claude kan nye saker bli publisert uten oppsummering.

Kjør fra roten av repoet. Installer på nytt hvis skriptet, adressen til `origin` eller plasseringen av uv endres.

```bash
# Test hele innhentingen uten KI eller publisering
/usr/bin/python3 scripts/macos_update.py check

# Installer og aktiver jobben for innlogget bruker
/usr/bin/python3 scripts/macos_update.py install

# Vis status og les loggen
launchctl print "gui/$(id -u)/no.statsblikk.update"
tail -n 50 ~/Library/Logs/Statsblikk/update.log

# Start en ordinær kjøring med KI og publisering nå
launchctl kickstart "gui/$(id -u)/no.statsblikk.update"
```

For å avinstallere jobben, kjør `launchctl bootout "gui/$(id -u)/no.statsblikk.update"` og fjern `~/Library/LaunchAgents/no.statsblikk.update.plist` og `~/Library/Application Support/Statsblikk/macos_update.py`.

### Manuell reserve på GitHub

[Update Statsblikk Data](.github/workflows/update.yml) kan startes manuelt fra `main` under *Actions → Update Statsblikk Data → Run workflow*. Bruk `since` for å hente fra en bestemt dato. GitHub bruker hemmeligheten `ANTHROPIC_API_KEY` for Claude. Valget `no_ai` hopper over KI, men publiserer fortsatt endringer.

GitHub-hostede kjøringer har fått HTTP 403 fra alle fire kildene på `regjeringen.no`. Ved HTTP 403 viser loggen `Server`, `CF-Ray` og `CF-Mitigated` når disse svarhodene har gjenkjennelige verdier. Svarinnhold og informasjonskapsler logges ikke.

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
