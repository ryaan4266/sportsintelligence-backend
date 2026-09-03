from app.config import Settings
from app.providers.nba.balldontlie import BalldontlieProvider, NBAProviderConfigurationError
from app.providers.nba.base import NBAProvider


def configured_nba_provider(settings: Settings) -> NBAProvider:
    if settings.nba_data_provider != "balldontlie":
        raise NBAProviderConfigurationError(
            f"Unsupported NBA_DATA_PROVIDER: {settings.nba_data_provider}"
        )
    return BalldontlieProvider(
        api_key=settings.balldontlie_api_key,
        base_url=settings.balldontlie_base_url,
        timeout_seconds=settings.nba_api_timeout_seconds,
    )


__all__ = ["NBAProvider", "configured_nba_provider"]
