from app.providers.base import Provider


def get_provider(provider: str, installation_id: int | None = None) -> Provider:
    if provider == "github":
        from app.providers.github.client import GitHubClient

        return GitHubClient(installation_id)
    raise ValueError(f"Unsupported provider: {provider}")
