from dataclasses import dataclass

from app.providers.nba.types import ProviderTeam


@dataclass(frozen=True, slots=True)
class CanonicalNBATeam:
    abbreviation: str
    city: str
    name: str
    conference: str
    division: str

    def matches(self, team: ProviderTeam) -> bool:
        return all(
            _normalized_text(actual) == _normalized_text(expected)
            for actual, expected in (
                (team.abbreviation, self.abbreviation),
                (team.city, self.city),
                (team.name, self.name),
                (team.conference, self.conference),
                (team.division, self.division),
            )
        )


CURRENT_NBA_TEAMS = (
    CanonicalNBATeam("ATL", "Atlanta", "Hawks", "East", "Southeast"),
    CanonicalNBATeam("BOS", "Boston", "Celtics", "East", "Atlantic"),
    CanonicalNBATeam("BKN", "Brooklyn", "Nets", "East", "Atlantic"),
    CanonicalNBATeam("CHA", "Charlotte", "Hornets", "East", "Southeast"),
    CanonicalNBATeam("CHI", "Chicago", "Bulls", "East", "Central"),
    CanonicalNBATeam("CLE", "Cleveland", "Cavaliers", "East", "Central"),
    CanonicalNBATeam("DAL", "Dallas", "Mavericks", "West", "Southwest"),
    CanonicalNBATeam("DEN", "Denver", "Nuggets", "West", "Northwest"),
    CanonicalNBATeam("DET", "Detroit", "Pistons", "East", "Central"),
    CanonicalNBATeam("GSW", "Golden State", "Warriors", "West", "Pacific"),
    CanonicalNBATeam("HOU", "Houston", "Rockets", "West", "Southwest"),
    CanonicalNBATeam("IND", "Indiana", "Pacers", "East", "Central"),
    CanonicalNBATeam("LAC", "LA", "Clippers", "West", "Pacific"),
    CanonicalNBATeam("LAL", "Los Angeles", "Lakers", "West", "Pacific"),
    CanonicalNBATeam("MEM", "Memphis", "Grizzlies", "West", "Southwest"),
    CanonicalNBATeam("MIA", "Miami", "Heat", "East", "Southeast"),
    CanonicalNBATeam("MIL", "Milwaukee", "Bucks", "East", "Central"),
    CanonicalNBATeam("MIN", "Minnesota", "Timberwolves", "West", "Northwest"),
    CanonicalNBATeam("NOP", "New Orleans", "Pelicans", "West", "Southwest"),
    CanonicalNBATeam("NYK", "New York", "Knicks", "East", "Atlantic"),
    CanonicalNBATeam("OKC", "Oklahoma City", "Thunder", "West", "Northwest"),
    CanonicalNBATeam("ORL", "Orlando", "Magic", "East", "Southeast"),
    CanonicalNBATeam("PHI", "Philadelphia", "76ers", "East", "Atlantic"),
    CanonicalNBATeam("PHX", "Phoenix", "Suns", "West", "Pacific"),
    CanonicalNBATeam("POR", "Portland", "Trail Blazers", "West", "Northwest"),
    CanonicalNBATeam("SAC", "Sacramento", "Kings", "West", "Pacific"),
    CanonicalNBATeam("SAS", "San Antonio", "Spurs", "West", "Southwest"),
    CanonicalNBATeam("TOR", "Toronto", "Raptors", "East", "Atlantic"),
    CanonicalNBATeam("UTA", "Utah", "Jazz", "West", "Northwest"),
    CanonicalNBATeam("WAS", "Washington", "Wizards", "East", "Southeast"),
)

CURRENT_NBA_TEAM_ABBREVIATIONS = frozenset(
    team.abbreviation for team in CURRENT_NBA_TEAMS
)


def _normalized_text(value: str) -> str:
    return " ".join(value.split()).casefold()
