import os

# Database Configuration (Supabase DATABASE_URL takes priority over local MySQL)
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "prakhar@24")
DB_NAME = os.environ.get("DB_NAME", "resolvex")

# Flask Configuration
SECRET_KEY = os.environ.get("SECRET_KEY", "resolvex-secret-key-2026")
APK_DOWNLOAD_URL = os.environ.get("APK_DOWNLOAD_URL", "").strip()
APP_NAME = "ResolveX"
APP_VERSION = "1.0.0"
DEBUG = os.environ.get("FLASK_DEBUG", "1") == "1"
