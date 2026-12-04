from app.core.config import settings
from app.providers.social.base import SocialProvider
from app.providers.social.mock import MockProvider

# Real adapters are added here only after the provider's API access, scopes and app review are verified
# AND they have been tested against a staging account. None are shipped yet.
_FACTORIES: dict[str, type] = {"mock": MockProvider}
_overrides: dict[str, SocialProvider] = {}
_cache: dict[str, SocialProvider] = {}


def register_override(name: str, provider: SocialProvider | None) -> None:
    """Tests inject fake providers here."""
    if provider is None:
        _overrides.pop(name, None)
    else:
        _overrides[name] = provider
    _cache.clear()


def enabled_names() -> list[str]:
    names = set(settings.enabled_provider_list) & (set(_FACTORIES) | set(_overrides))
    names |= set(_overrides)
    if settings.is_production:
        names.discard("mock")
    return sorted(names)


def get_provider(name: str) -> SocialProvider | None:
    """Returns the adapter only if it is both implemented and explicitly enabled."""
    name = name.lower()
    if name not in enabled_names():
        return None
    if name in _overrides:
        return _overrides[name]
    if name not in _cache:
        _cache[name] = _FACTORIES[name]()
    return _cache[name]


def providers_for_platform(platform: str) -> list[SocialProvider]:
    return [p for n in enabled_names() if (p := get_provider(n)) and platform in p.platforms and "publish" in p.capabilities]
