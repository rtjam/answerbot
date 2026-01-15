"""
QR Answer Bot - Telegram Contact Collection Bot
A bot for collecting contact information from restaurant/cafe visitors.
"""

import logging
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ConversationHandler
)

from src.config import (
    BOT_TOKEN,
    ADMIN_IDS,
    DATABASE_FILE,
    CONVERSATION_TIMEOUT,
    LOG_LEVEL,
    LOG_FILE
)
from src.database import db
from src.handlers import (
    start,
    help_command,
    cancel,
    timeout_handler,
    language_selected,
    receive_name,
    receive_phone,
    receive_org_type,
    receive_org_name,
    confirm_data,
    admin_stats,
    admin_list,
    admin_search,
    admin_export,
    admin_delete,
    admin_help,
    error_handler,
    LANGUAGE, NAME, PHONE, ORG_TYPE, ORG_NAME, CONFIRM
)

# =============================================================================
# LOGGING SETUP
# =============================================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=LOG_LEVEL,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_FILE, encoding="utf-8")
    ]
)
logger = logging.getLogger(__name__)

# Reduce noise from httpx
logging.getLogger("httpx").setLevel(logging.WARNING)

# =============================================================================
# MAIN
# =============================================================================

def main() -> None:
    """Main function to run the bot"""
    # Validate token
    if not BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN environment variable is not set!")
        print("❌ Error: TELEGRAM_BOT_TOKEN environment variable is not set!")
        print("Please set it before running the bot:")
        print("  Windows: set TELEGRAM_BOT_TOKEN=your_token_here")
        print("  Linux/Mac: export TELEGRAM_BOT_TOKEN=your_token_here")
        return

    logger.info("Starting bot...")

    # Build application
    app = Application.builder().token(BOT_TOKEN).build()

    # Initialize database on startup
    async def post_init(application: Application) -> None:
        await db.init_db()
        logger.info("Database initialized successfully in post_init")
        
    app.post_init = post_init

    # Conversation handler with timeout
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            LANGUAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, language_selected)],
            NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_name)],
            PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_phone)],
            ORG_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_org_type)],
            ORG_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_org_name)],
            CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, confirm_data)],
            ConversationHandler.TIMEOUT: [MessageHandler(filters.ALL, timeout_handler)],
        },
        fallbacks=[
            CommandHandler('cancel', cancel),
            CommandHandler('start', start),  # Allow restart with /start
        ],
        conversation_timeout=CONVERSATION_TIMEOUT,
        name="contact_conversation",
        persistent=False,
    )

    # Add handlers
    app.add_handler(conv_handler)
    app.add_handler(CommandHandler('help', help_command))

    # Admin handlers
    app.add_handler(CommandHandler('admin_stats', admin_stats))
    app.add_handler(CommandHandler('admin_list', admin_list))
    app.add_handler(CommandHandler('admin_search', admin_search))
    app.add_handler(CommandHandler('admin_export', admin_export))
    app.add_handler(CommandHandler('admin_delete', admin_delete))
    app.add_handler(CommandHandler('admin_help', admin_help))

    # Error handler
    app.add_error_handler(error_handler)

    # Log startup info
    logger.info("Bot is running...")
    logger.info(f"Database: {DATABASE_FILE}")
    logger.info(f"Admin IDs: {ADMIN_IDS if ADMIN_IDS else 'None configured'}")

    print("🤖 Bot is running...")
    print(f"🗄️  Database: {DATABASE_FILE}")
    print(f"📊 Logs: {LOG_FILE}")
    if ADMIN_IDS:
        print(f"🔐 Admin IDs: {ADMIN_IDS}")
    else:
        print("⚠️  No admin IDs configured. Set BOT_ADMIN_IDS to enable admin commands.")

    # Run polling
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()