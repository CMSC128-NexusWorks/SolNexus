from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    # Comma-separated browser origins allowed to call the API with the session cookie.
    cors_origins: str = "http://localhost:5173"
    # Browsers accept Secure cookies on http://localhost, except Safari; set false only for that case.
    session_cookie_secure: bool = True
    # Operational warning threshold only; this does not promise a connector refresh interval.
    pipeline_stale_after_minutes: int = Field(default=120, ge=1)
    # True only on the synthetic demo stack (compose.demo.yaml): analytics responses then carry is_demo_data, and the
    # dashboard shows a "Demo data (synthetic)" badge so nobody mistakes the numbers for SolTech's.
    demo_data_label: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]


settings = Settings()
