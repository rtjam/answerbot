import os
import logging
from pathlib import Path

# =============================================================================
# LOAD ENVIRONMENT VARIABLES
# =============================================================================

try:
    from dotenv import load_dotenv
    # Try multiple locations for .env file
    env_locations = [
        Path(__file__).parent.parent / '.env',  # Parent of src dir
        Path.cwd() / '.env',                    # Current working directory
    ]
    for env_path in env_locations:
        if env_path.exists():
            load_dotenv(env_path)
            break
except ImportError:
    pass

# =============================================================================
# CONFIGURATION
# =============================================================================

# Bot token
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
if not BOT_TOKEN:
    # We allow import to succeed even if token is missing, but main will fail
    # This is to allow other tools to import config if needed
    pass

# Admin user IDs
ADMIN_IDS_STR = os.environ.get("BOT_ADMIN_IDS", "")
ADMIN_IDS = [int(id.strip()) for id in ADMIN_IDS_STR.split(",") if id.strip().isdigit()]

# Database
DATABASE_FILE = os.environ.get("DATABASE_FILE", "contacts.db")

# Rate limiting
RATE_LIMIT_MAX = 10
RATE_LIMIT_WINDOW = 60  # seconds

# Conversation timeout
CONVERSATION_TIMEOUT = 300

# Input validation
MAX_NAME_LENGTH = 100
MAX_ORGANIZATION_LENGTH = 200

# Logging
LOG_LEVEL = logging.INFO
LOG_FILE = "bot.log"
