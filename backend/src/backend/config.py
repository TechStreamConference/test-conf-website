from functools import cached_property
from pathlib import Path
from typing import Final
from typing import final
from urllib.parse import urlsplit

from pydantic import Field
from pydantic import SecretStr
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from backend.locales import Bcp47Locale
from backend.timezones import IanaTimezone

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
ROOT_ENV_FILE = _REPO_ROOT / ".env"

_DEFAULT_PORTS = {"http": 80, "https": 443}

# The environments whose database may contain development data.
DEVELOPMENT_DATA_ENVIRONMENTS = frozenset({"dev", "staging"})


@final
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore")

    environment: str = Field(min_length=1)
    frontend_root_uri: str = Field(min_length=1)
    backend_root_uri: str = Field(min_length=1)

    # Must match the --host / --port args passed to uvicorn.
    server_host: str = Field(min_length=1)
    server_port: int = Field(ge=1, le=65535)

    database_host: str = Field(min_length=1)
    database_port: int = Field(ge=1, le=65535)
    database_name: str = Field(min_length=1)
    database_user: str = Field(min_length=1)
    database_password: SecretStr = Field(min_length=1)
    database_echo: bool

    # Where uploaded files are stored. Has to survive a restart of the backend.
    files_directory: Path = _REPO_ROOT / ".files"

    zitadel_issuer: str = Field(min_length=1)
    zitadel_client_id: str = Field(min_length=1)
    zitadel_client_secret: SecretStr = Field(min_length=1)

    # Sliding idle expiry: refreshed while the session is used, capped by the
    # absolute lifetime, after which the user must sign in again.
    session_idle_timeout_days: int = Field(ge=1)
    session_absolute_lifetime_days: int = Field(ge=1)

    # Defaults are resolved at use time. They are deliberately not database
    # defaults because NULL records that a user has not chosen a preference.
    # Validated like the preferences of users, since they are returned in their place.
    default_timezone: IanaTimezone = "Europe/Berlin"
    default_locale: Bcp47Locale = "en"

    @cached_property
    def frontend_origin(self) -> str:
        """The origin of the website, written the way browsers send it in the `Origin` header."""
        # Browsers write the host in lowercase and omit the default port of the scheme.
        parsed: Final = urlsplit(self.frontend_root_uri)
        host: Final = parsed.netloc.lower().removesuffix(f":{_DEFAULT_PORTS.get(parsed.scheme)}")
        return f"{parsed.scheme}://{host}"

    @cached_property
    def zitadel_redirect_uri(self) -> str:
        # Points at the frontend, which forwards the callback to the backend so that
        # errors can be rendered as pages. Must match the ZITADEL registration byte for byte.
        return f"{self.frontend_root_uri.rstrip('/')}/auth/callback"

    # Serves both synchronous and asynchronous engines: SQLAlchemy selects the
    # asynchronous variant of the psycopg dialect for `create_async_engine()`.
    @cached_property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.database_user}:{self.database_password.get_secret_value()}"
            + f"@{self.database_host}:{self.database_port}/{self.database_name}"
        )


# The ignore comment in the following line is required because Pyright cannot know
# that pydantic-settings will fill in all fields for the `Settings` instance from
# the environment (or raises if a value is missing or malformed).
SETTINGS = Settings()  # type: ignore[reportCallIssue]
