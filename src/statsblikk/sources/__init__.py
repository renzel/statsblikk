from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from ..domain import SourceItem
from ..fetch import Http
from . import dokumenter, horinger, statsrad


@dataclass(frozen=True, slots=True)
class Collected:
    key: str
    name: str
    collect: Callable[[Http, date], list[SourceItem]]


@dataclass(frozen=True, slots=True)
class NotCollected:
    name: str


SOURCES: tuple[Collected | NotCollected, ...] = (
    Collected("horinger", "Høringer på regjeringen.no", horinger.collect),
    Collected("proposisjoner", "Proposisjoner til Stortinget", dokumenter.collect_proposisjoner),
    Collected("meldinger", "Meldinger til Stortinget", dokumenter.collect_meldinger),
    Collected("statsrad", "Offisielt fra statsråd", statsrad.collect),
    NotCollected("Pressemeldinger, taler og daglig nyhetsstrøm på regjeringen.no"),
    NotCollected("Stortingsbehandlingen, komitéhøringer og voteringer i Stortinget"),
    NotCollected("Underliggende etater og direktorater (NVE, Miljødirektoratet, DSB, Skatteetaten m.fl.)"),
    NotCollected("Individuelle klagesaker fra statsråd og innsendte høringssvar fra privatpersoner"),
)


def collected() -> tuple[Collected, ...]:
    return tuple(s for s in SOURCES if isinstance(s, Collected))


def not_covered() -> tuple[str, ...]:
    """What Statsblikk never reads, printed in every page footer."""
    return tuple(s.name for s in SOURCES if isinstance(s, NotCollected))
