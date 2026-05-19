"""Central configuration loaded from environment variables."""

import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # SFMC credentials
    CLIENT_ID: str = os.getenv("SFMC_CLIENT_ID", "")
    CLIENT_SECRET: str = os.getenv("SFMC_CLIENT_SECRET", "")
    SUBDOMAIN: str = os.getenv("SFMC_SUBDOMAIN", "")
    ACCOUNT_ID: str = os.getenv("SFMC_ACCOUNT_ID", "")

    # Derived SFMC base URLs
    @classmethod
    def auth_base_url(cls) -> str:
        return f"https://{cls.SUBDOMAIN}.auth.marketingcloudapis.com"

    @classmethod
    def rest_base_url(cls) -> str:
        return f"https://{cls.SUBDOMAIN}.rest.marketingcloudapis.com"

    @classmethod
    def soap_base_url(cls) -> str:
        return f"https://{cls.SUBDOMAIN}.soap.marketingcloudapis.com/Service.asmx"

    # Flask
    SECRET_KEY: str = os.getenv("FLASK_SECRET_KEY", "dev-secret-key-change-in-prod")
    DEBUG: bool = os.getenv("FLASK_DEBUG", "false").lower() == "true"

    # Export
    EXPORT_DIR: str = os.getenv("EXPORT_DIR", "./exports")

    @classmethod
    def validate(cls) -> list[str]:
        """Return list of missing required config keys."""
        missing = []
        for field in ("CLIENT_ID", "CLIENT_SECRET", "SUBDOMAIN", "ACCOUNT_ID"):
            if not getattr(cls, field):
                missing.append(f"SFMC_{field}")
        return missing
