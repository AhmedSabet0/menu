from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://qr:qr@db:5432/qr"
    jwt_secret: str = "change-me-in-production-use-a-long-random-string"
    jwt_expire_minutes: int = 720
    # Base URL printed inside the QR codes (must be reachable from customers' phones)
    public_base_url: str = "http://localhost:8000"
    superadmin_email: str = "admin@platform.local"
    superadmin_password: str = "admin123"
    create_demo_tenant: bool = True
    # Restaurants can create their own account at /signup
    allow_signup: bool = True

    # AI menu reading (https://openrouter.ai). Empty key = feature switched off.
    openrouter_api_key: str = ""
    # Must accept images and structured outputs. Comma-separated: first is used, the rest are fallbacks.
    openrouter_model: str = "google/gemini-3.8-flash"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    ai_max_pages: int = 20
    ai_imports_per_day: int = 10  # per restaurant

    # Logos, item photos and uploaded menus
    upload_dir: str = "./uploads"


settings = Settings()
