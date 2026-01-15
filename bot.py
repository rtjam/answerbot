"""
QR Answer Bot - Telegram Contact Collection Bot
A bot for collecting contact information from restaurant/cafe visitors.
"""

import os
import re
import sqlite3
import logging
from datetime import datetime, timedelta
from functools import wraps
from typing import Optional, Dict, Any, List, Tuple
from pathlib import Path
from io import BytesIO

from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove, KeyboardButton
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    ConversationHandler
)

# =============================================================================
# LOAD ENVIRONMENT VARIABLES
# =============================================================================

# Try to load from .env file (install: pip install python-dotenv)
try:
    from dotenv import load_dotenv
    # Try multiple locations for .env file
    env_locations = [
        Path(__file__).parent / '.env',  # Same dir as script
        Path.cwd() / '.env',              # Current working directory
        Path.home() / 'QR_AnswerBOt' / '.env',  # Home directory
    ]
    for env_path in env_locations:
        if env_path.exists():
            load_dotenv(env_path)
            break
except ImportError:
    pass  # python-dotenv not installed, use system env vars

# =============================================================================
# CONFIGURATION
# =============================================================================

# Bot token - try environment variable first, then fallback
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or "8547521990:AAER7ZDUbvTaWwd68aFeBG6KC-e8jhY3t2g"

# Admin user IDs who can use admin commands (comma-separated in env var)
ADMIN_IDS_STR = os.environ.get("BOT_ADMIN_IDS", "")
ADMIN_IDS = [int(id.strip()) for id in ADMIN_IDS_STR.split(",") if id.strip().isdigit()]

# Database file path
DATABASE_FILE = os.environ.get("DATABASE_FILE", "contacts.db")

# Rate limiting: max requests per user per minute
RATE_LIMIT_MAX = 10
RATE_LIMIT_WINDOW = 60  # seconds

# Conversation timeout in seconds (5 minutes)
CONVERSATION_TIMEOUT = 300

# Input validation limits
MAX_NAME_LENGTH = 100
MAX_ORGANIZATION_LENGTH = 200

# =============================================================================
# LOGGING SETUP
# =============================================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log", encoding="utf-8")
    ]
)
logger = logging.getLogger(__name__)

# Reduce noise from httpx
logging.getLogger("httpx").setLevel(logging.WARNING)

# =============================================================================
# DATABASE
# =============================================================================

class Database:
    """SQLite database handler for contacts"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Get a database connection"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        """Initialize database tables"""
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS contacts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        phone TEXT NOT NULL UNIQUE,
                        organization TEXT NOT NULL,
                        language TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_phone ON contacts(phone)
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_created_at ON contacts(created_at)
                """)
                conn.commit()
            logger.info(f"Database initialized: {self.db_path}")
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise

    def save_contact(self, user_id: int, name: str, phone: str,
                     organization: str, language: str) -> bool:
        """Save a new contact to the database"""
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    INSERT INTO contacts (user_id, name, phone, organization, language)
                    VALUES (?, ?, ?, ?, ?)
                """, (user_id, name, phone, organization, language))
                conn.commit()
            logger.info(f"Saved contact for user {user_id}: {phone}")
            return True
        except sqlite3.IntegrityError:
            logger.warning(f"Duplicate phone number: {phone}")
            return False
        except Exception as e:
            logger.error(f"Failed to save contact: {e}")
            return False

    def is_phone_duplicate(self, phone: str) -> bool:
        """Check if phone number already exists"""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT 1 FROM contacts WHERE phone = ? LIMIT 1",
                    (phone,)
                )
                return cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"Failed to check duplicate phone: {e}")
            return False

    def get_all_contacts(self) -> List[Dict[str, Any]]:
        """Get all contacts"""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts ORDER BY created_at DESC
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"Failed to get contacts: {e}")
            return []

    def get_recent_contacts(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get most recent contacts"""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts ORDER BY created_at DESC LIMIT ?
                """, (limit,))
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"Failed to get recent contacts: {e}")
            return []

    def get_stats(self) -> Dict[str, Any]:
        """Get contact statistics"""
        stats = {
            'total': 0,
            'by_language': {},
            'by_date': {},
        }
        try:
            with self._get_connection() as conn:
                # Total count
                cursor = conn.execute("SELECT COUNT(*) FROM contacts")
                stats['total'] = cursor.fetchone()[0]

                # By language
                cursor = conn.execute("""
                    SELECT language, COUNT(*) as count
                    FROM contacts GROUP BY language
                """)
                for row in cursor.fetchall():
                    stats['by_language'][row['language']] = row['count']

                # By date (last 7 days)
                cursor = conn.execute("""
                    SELECT DATE(created_at) as date, COUNT(*) as count
                    FROM contacts
                    WHERE created_at >= DATE('now', '-7 days')
                    GROUP BY DATE(created_at)
                    ORDER BY date DESC
                """)
                for row in cursor.fetchall():
                    stats['by_date'][row['date']] = row['count']

        except Exception as e:
            logger.error(f"Failed to get stats: {e}")

        return stats

    def delete_contact(self, contact_id: int) -> bool:
        """Delete a contact by ID"""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
                conn.commit()
            logger.info(f"Deleted contact ID: {contact_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete contact: {e}")
            return False

    def search_contacts(self, query: str) -> List[Dict[str, Any]]:
        """Search contacts by name, phone, or organization"""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts
                    WHERE name LIKE ? OR phone LIKE ? OR organization LIKE ?
                    ORDER BY created_at DESC
                    LIMIT 20
                """, (f'%{query}%', f'%{query}%', f'%{query}%'))
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"Failed to search contacts: {e}")
            return []


# Initialize database
db = Database(DATABASE_FILE)

# =============================================================================
# CONVERSATION STATES
# =============================================================================

LANGUAGE, NAME, PHONE, ORG_TYPE, ORG_NAME, CONFIRM = range(6)

# Organization types
ORG_TYPES = {
    'ru': ['Ресторан 🍽️', 'Фаст-фуд 🍔', 'Кофейня ☕', 'Другое 📝'],
    'kk': ['Мейрамхана 🍽️', 'Фаст-фуд 🍔', 'Кофехана ☕', 'Басқа 📝'],
}

# =============================================================================
# INTERNATIONALIZATION (i18n)
# =============================================================================

class I18n:
    """Simple internationalization system"""

    _texts: Dict[str, Dict[str, str]] = {
        'ru': {
            'welcome': '👋 Добро пожаловать!\n\nВыберите язык / Тілді таңдаңыз:',
            'greeting': '✅ Здравствуйте!\n\nМы свяжемся с вами в ближайшее время.\n\nПожалуйста, укажите ваши контактные данные:',
            'ask_name': '👤 Как вас зовут?',
            'ask_phone': '📱 Введите ваш номер телефона:\n\n(Например: +77001234567 или 87001234567)',
            'ask_org_type': '🏢 Выберите тип вашего заведения:',
            'ask_org_name': '📝 Введите название вашего заведения:',
            'confirm': '✅ Проверьте ваши данные:\n\n👤 Имя: {name}\n📱 Телефон: {phone}\n🏢 Организация: {organization}\n\nВсе верно?',
            'success': '✅ Спасибо! Ваши данные получены.\n\nМы свяжемся с вами в ближайшее время.\n\nДля новой заявки нажмите /start',
            'cancelled': '❌ Отменено. Для начала нажмите /start',
            'yes': 'Да ✅',
            'no': 'Нет ❌',
            'change_language': 'Изменить язык 🌐',
            'invalid_phone': '❌ Неверный формат номера.\n\nПожалуйста, введите номер в формате:\n+77001234567 или 87001234567',
            'invalid_name': '❌ Имя слишком длинное или содержит недопустимые символы.\n\nПожалуйста, введите корректное имя (до {max_length} символов).',
            'invalid_organization': '❌ Название организации слишком длинное.\n\nПожалуйста, введите название до {max_length} символов.',
            'duplicate_phone': '⚠️ Этот номер телефона уже зарегистрирован.\n\nЕсли вы хотите обновить данные, пожалуйста, свяжитесь с нами напрямую.',
            'rate_limited': '⚠️ Слишком много запросов. Пожалуйста, подождите немного.',
            'help': '📖 **Справка**\n\nЭтот бот собирает контактные данные для связи с вами.\n\n**Команды:**\n/start - Начать новую заявку\n/cancel - Отменить текущую заявку\n/help - Показать эту справку\n\n**Как пользоваться:**\n1. Выберите язык\n2. Введите ваше имя\n3. Введите номер телефона\n4. Укажите название организации\n5. Подтвердите данные',
            'timeout': '⏰ Время сессии истекло. Для начала нажмите /start',
            'error': '❌ Произошла ошибка. Пожалуйста, попробуйте позже или нажмите /start',
        },
        'kk': {
            'welcome': '👋 Қош келдіңіз!\n\nВыберите язык / Тілді таңдаңыз:',
            'greeting': '✅ Сәлеметсіз бе!\n\nБіз сізбен жақын арада байланысамыз.\n\nБайланыс деректеріңізді көрсетіңіз:',
            'ask_name': '👤 Атыңыз кім?',
            'ask_phone': '📱 Телефон номеріңізді енгізіңіз:\n\n(Мысалы: +77001234567 немесе 87001234567)',
            'ask_org_type': '🏢 Мекеме түрін таңдаңыз:',
            'ask_org_name': '📝 Мекемеңіздің атауын енгізіңіз:',
            'confirm': '✅ Деректеріңізді тексеріңіз:\n\n👤 Аты: {name}\n📱 Телефон: {phone}\n🏢 Ұйым: {organization}\n\nБәрі дұрыс па?',
            'success': '✅ Рахмет! Деректеріңіз алынды.\n\nБіз сізбен жақын арада байланысамыз.\n\nЖаңа өтінім үшін /start басыңыз',
            'cancelled': '❌ Болдырылмады. Бастау үшін /start басыңыз',
            'yes': 'Иә ✅',
            'no': 'Жоқ ❌',
            'change_language': 'Тілді өзгерту 🌐',
            'invalid_phone': '❌ Номер форматы қате.\n\nНомерді мына форматта енгізіңіз:\n+77001234567 немесе 87001234567',
            'invalid_name': '❌ Атыңыз тым ұзын немесе жарамсыз таңбаларды қамтиды.\n\nДұрыс атыңызды енгізіңіз ({max_length} таңбаға дейін).',
            'invalid_organization': '❌ Ұйым атауы тым ұзын.\n\nАтауын {max_length} таңбаға дейін енгізіңіз.',
            'duplicate_phone': '⚠️ Бұл телефон номері бұрыннан тіркелген.\n\nДеректерді жаңарту үшін бізбен тікелей байланысыңыз.',
            'rate_limited': '⚠️ Сұраныстар тым көп. Біраз күтіңіз.',
            'help': '📖 **Анықтама**\n\nБұл бот сізбен байланысу үшін байланыс деректерін жинайды.\n\n**Командалар:**\n/start - Жаңа өтінім бастау\n/cancel - Ағымдағы өтінімді болдырмау\n/help - Осы анықтаманы көрсету\n\n**Қалай пайдалану:**\n1. Тілді таңдаңыз\n2. Атыңызды енгізіңіз\n3. Телефон нөміріңізді енгізіңіз\n4. Ұйым атауын көрсетіңіз\n5. Деректерді растаңыз',
            'timeout': '⏰ Сессия уақыты аяқталды. Бастау үшін /start басыңыз',
            'error': '❌ Қате орын алды. Кейінірек қайталаңыз немесе /start басыңыз',
        }
    }

    @classmethod
    def get(cls, lang: str, key: str, **kwargs) -> str:
        """Get translated text with optional formatting"""
        text = cls._texts.get(lang, cls._texts['ru']).get(key, cls._texts['ru'].get(key, key))
        if kwargs:
            try:
                return text.format(**kwargs)
            except KeyError:
                return text
        return text

    @classmethod
    def get_languages(cls) -> List[str]:
        """Get list of available languages"""
        return list(cls._texts.keys())

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def get_language_keyboard() -> ReplyKeyboardMarkup:
    """Create language selection keyboard"""
    keyboard = [
        [KeyboardButton("Русский 🇷🇺"), KeyboardButton("Қазақша 🇰🇿")]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)


def get_confirm_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """Create confirmation keyboard"""
    keyboard = [
        [KeyboardButton(I18n.get(lang, 'yes')), KeyboardButton(I18n.get(lang, 'no'))]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)


def get_org_type_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """Create organization type selection keyboard"""
    org_types = ORG_TYPES.get(lang, ORG_TYPES['ru'])
    keyboard = [
        [KeyboardButton(org_types[0]), KeyboardButton(org_types[1])],
        [KeyboardButton(org_types[2]), KeyboardButton(org_types[3])]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)


def validate_phone(phone: str) -> Optional[str]:
    """
    Validate and normalize Kazakhstan phone number.
    Returns normalized phone number or None if invalid.
    """
    # Remove spaces, dashes, parentheses
    phone = re.sub(r'[\s\-\(\)]', '', phone)

    # Check if it matches Kazakhstan phone format
    # Format: +7XXXXXXXXXX or 8XXXXXXXXXX or 7XXXXXXXXXX
    if re.match(r'^(\+7|8|7)?[0-9]{10}$', phone):
        # Normalize to +7 format
        if phone.startswith('8'):
            phone = '+7' + phone[1:]
        elif phone.startswith('7') and not phone.startswith('+7'):
            phone = '+' + phone
        elif not phone.startswith('+'):
            phone = '+7' + phone
        return phone
    return None


def validate_name(name: str) -> bool:
    """Validate name input"""
    if not name or len(name) > MAX_NAME_LENGTH:
        return False
    # Allow letters (including Cyrillic), spaces, hyphens, apostrophes
    # Reject strings that are only special characters or numbers
    if re.match(r'^[\s\-\'\.0-9]+$', name):
        return False
    return True


def validate_organization(org: str) -> bool:
    """Validate organization input"""
    return bool(org) and len(org) <= MAX_ORGANIZATION_LENGTH


def sanitize_input(text: str) -> str:
    """Sanitize user input to prevent injection attacks"""
    # Remove control characters
    text = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', text)
    # Trim whitespace
    text = text.strip()
    return text


def check_rate_limit(context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Check if user is rate limited.
    Returns True if user should be rate limited.
    """
    now = datetime.now()

    # Initialize rate limit data if not exists
    if 'rate_limit_requests' not in context.user_data:
        context.user_data['rate_limit_requests'] = []

    requests = context.user_data['rate_limit_requests']

    # Remove old requests outside the window
    cutoff = now - timedelta(seconds=RATE_LIMIT_WINDOW)
    requests = [r for r in requests if r > cutoff]
    context.user_data['rate_limit_requests'] = requests

    # Check if over limit
    if len(requests) >= RATE_LIMIT_MAX:
        return True

    # Add current request
    requests.append(now)
    return False


def admin_only(func):
    """Decorator to restrict command to admins only"""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in ADMIN_IDS:
            logger.warning(f"Unauthorized admin access attempt by user {user_id}")
            return
        return await func(update, context)
    return wrapper


def get_user_lang(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Get user's selected language, defaulting to Russian"""
    return context.user_data.get('language', 'ru')

# =============================================================================
# COMMAND HANDLERS
# =============================================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start conversation and ask for language"""
    user = update.effective_user
    logger.info(f"User {user.id} ({user.username}) started conversation")

    # Check rate limit
    if check_rate_limit(context):
        await update.message.reply_text(
            I18n.get('ru', 'rate_limited'),
            reply_markup=ReplyKeyboardRemove()
        )
        return ConversationHandler.END

    # Clear any previous conversation data
    for key in ['name', 'phone', 'organization', 'org_type']:
        context.user_data.pop(key, None)

    await update.message.reply_text(
        I18n.get('ru', 'welcome'),
        reply_markup=get_language_keyboard()
    )
    return LANGUAGE


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show help message"""
    lang = get_user_lang(context)
    await update.message.reply_text(
        I18n.get(lang, 'help'),
        parse_mode='Markdown'
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel conversation and clear user data"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)

    logger.info(f"User {user_id} cancelled conversation")

    # Clear conversation data
    for key in ['name', 'phone', 'organization', 'org_type']:
        context.user_data.pop(key, None)

    await update.message.reply_text(
        I18n.get(lang, 'cancelled'),
        reply_markup=ReplyKeyboardRemove()
    )
    return ConversationHandler.END


async def timeout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle conversation timeout"""
    lang = get_user_lang(context)

    if update and update.effective_user:
        logger.info(f"Conversation timeout for user {update.effective_user.id}")

    # Clear conversation data
    for key in ['name', 'phone', 'organization', 'org_type']:
        context.user_data.pop(key, None)

    if update and update.message:
        await update.message.reply_text(
            I18n.get(lang, 'timeout'),
            reply_markup=ReplyKeyboardRemove()
        )

    return ConversationHandler.END

# =============================================================================
# CONVERSATION HANDLERS
# =============================================================================

async def language_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle language selection"""
    text = update.message.text
    user_id = update.effective_user.id

    if "Русский" in text or "🇷🇺" in text:
        lang = 'ru'
    elif "Қазақша" in text or "🇰🇿" in text:
        lang = 'kk'
    else:
        # Invalid selection, ask again
        await update.message.reply_text(
            I18n.get('ru', 'welcome'),
            reply_markup=get_language_keyboard()
        )
        return LANGUAGE

    # Store language in context.user_data (thread-safe)
    context.user_data['language'] = lang
    logger.info(f"User {user_id} selected language: {lang}")

    await update.message.reply_text(
        I18n.get(lang, 'greeting'),
        reply_markup=ReplyKeyboardRemove()
    )
    await update.message.reply_text(I18n.get(lang, 'ask_name'))

    return NAME


async def receive_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive and validate name"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)

    name = sanitize_input(update.message.text)

    if not validate_name(name):
        await update.message.reply_text(
            I18n.get(lang, 'invalid_name', max_length=MAX_NAME_LENGTH)
        )
        return NAME

    context.user_data['name'] = name
    logger.info(f"User {user_id} entered name: {name}")

    await update.message.reply_text(I18n.get(lang, 'ask_phone'))
    return PHONE


async def receive_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive and validate phone number"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)

    phone = validate_phone(update.message.text)

    if not phone:
        await update.message.reply_text(I18n.get(lang, 'invalid_phone'))
        return PHONE

    # Check for duplicate
    if db.is_phone_duplicate(phone):
        logger.info(f"User {user_id} tried to register duplicate phone: {phone}")
        await update.message.reply_text(I18n.get(lang, 'duplicate_phone'))
        return ConversationHandler.END

    context.user_data['phone'] = phone
    logger.info(f"User {user_id} entered phone: {phone}")

    await update.message.reply_text(
        I18n.get(lang, 'ask_org_type'),
        reply_markup=get_org_type_keyboard(lang)
    )
    return ORG_TYPE


async def receive_org_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive organization type selection"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)
    text = update.message.text

    org_types = ORG_TYPES.get(lang, ORG_TYPES['ru'])

    # Check if user selected "Other"
    if text == org_types[3]:  # "Другое" or "Басқа"
        context.user_data['org_type'] = ''
        await update.message.reply_text(
            I18n.get(lang, 'ask_org_name'),
            reply_markup=ReplyKeyboardRemove()
        )
        return ORG_NAME

    # Check if valid selection
    if text in org_types[:3]:
        # Remove emoji from org type for storage
        org_type_clean = text.split()[0]  # Get just the text part
        context.user_data['org_type'] = org_type_clean
        logger.info(f"User {user_id} selected org type: {org_type_clean}")

        await update.message.reply_text(
            I18n.get(lang, 'ask_org_name'),
            reply_markup=ReplyKeyboardRemove()
        )
        return ORG_NAME

    # Invalid selection, ask again
    await update.message.reply_text(
        I18n.get(lang, 'ask_org_type'),
        reply_markup=get_org_type_keyboard(lang)
    )
    return ORG_TYPE


async def receive_org_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive organization name and show confirmation"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)

    org_name = sanitize_input(update.message.text)

    if not validate_organization(org_name):
        await update.message.reply_text(
            I18n.get(lang, 'invalid_organization', max_length=MAX_ORGANIZATION_LENGTH)
        )
        return ORG_NAME

    # Combine org type and name
    org_type = context.user_data.get('org_type', '')
    if org_type:
        organization = f"{org_type}: {org_name}"
    else:
        organization = org_name

    context.user_data['organization'] = organization
    logger.info(f"User {user_id} entered organization: {organization}")

    confirmation_text = I18n.get(
        lang, 'confirm',
        name=context.user_data['name'],
        phone=context.user_data['phone'],
        organization=organization
    )

    await update.message.reply_text(
        confirmation_text,
        reply_markup=get_confirm_keyboard(lang)
    )
    return CONFIRM


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, contact_data: Dict[str, Any]) -> None:
    """Send notification to all admins about new contact"""
    if not ADMIN_IDS:
        return

    notification = f"""🆕 **New Contact Received!**

👤 **Name:** {contact_data['name']}
📱 **Phone:** {contact_data['phone']}
🏢 **Organization:** {contact_data['organization']}
🌐 **Language:** {'🇷🇺 Russian' if contact_data['language'] == 'ru' else '🇰🇿 Kazakh'}
🕐 **Time:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""

    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                chat_id=admin_id,
                text=notification,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Failed to notify admin {admin_id}: {e}")


async def confirm_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle confirmation"""
    user_id = update.effective_user.id
    lang = get_user_lang(context)
    text = update.message.text

    if I18n.get(lang, 'yes') in text:
        # Save contact to database
        try:
            contact_data = {
                'name': context.user_data['name'],
                'phone': context.user_data['phone'],
                'organization': context.user_data['organization'],
                'language': lang
            }

            success = db.save_contact(
                user_id=user_id,
                name=contact_data['name'],
                phone=contact_data['phone'],
                organization=contact_data['organization'],
                language=lang
            )
            if success:
                await update.message.reply_text(
                    I18n.get(lang, 'success'),
                    reply_markup=ReplyKeyboardRemove()
                )
                # Notify admins about new contact
                await notify_admins(context, contact_data)
            else:
                await update.message.reply_text(
                    I18n.get(lang, 'error'),
                    reply_markup=ReplyKeyboardRemove()
                )
        except Exception as e:
            logger.error(f"Failed to save contact for user {user_id}: {e}")
            await update.message.reply_text(
                I18n.get(lang, 'error'),
                reply_markup=ReplyKeyboardRemove()
            )

        # Clear user data
        for key in ['name', 'phone', 'organization', 'org_type']:
            context.user_data.pop(key, None)

        return ConversationHandler.END
    else:
        # User wants to re-enter data
        logger.info(f"User {user_id} declined confirmation, restarting")
        await update.message.reply_text(
            I18n.get(lang, 'ask_name'),
            reply_markup=ReplyKeyboardRemove()
        )
        return NAME

# =============================================================================
# ADMIN COMMANDS
# =============================================================================

@admin_only
async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show statistics about collected contacts"""
    stats = db.get_stats()

    if stats['total'] == 0:
        await update.message.reply_text("📊 No contacts collected yet.")
        return

    stats_text = f"""📊 **Contact Statistics**

**Total contacts:** {stats['total']}

**By language:**
"""
    for lang, count in sorted(stats['by_language'].items()):
        lang_name = {'ru': 'Russian 🇷🇺', 'kk': 'Kazakh 🇰🇿'}.get(lang, lang)
        stats_text += f"  • {lang_name}: {count}\n"

    if stats['by_date']:
        stats_text += "\n**Last 7 days:**\n"
        for date_str, count in sorted(stats['by_date'].items(), reverse=True):
            stats_text += f"  • {date_str}: {count}\n"

    await update.message.reply_text(stats_text, parse_mode='Markdown')


@admin_only
async def admin_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List recent contacts"""
    contacts = db.get_recent_contacts(10)

    if not contacts:
        await update.message.reply_text("📋 No contacts collected yet.")
        return

    text = "📋 **Recent Contacts** (last 10)\n\n"

    for i, c in enumerate(contacts, 1):
        text += f"**{i}.** {c.get('name', 'N/A')} (ID: {c.get('id')})\n"
        text += f"   📱 {c.get('phone', 'N/A')}\n"
        text += f"   🏢 {c.get('organization', 'N/A')}\n"
        text += f"   🕐 {c.get('created_at', 'N/A')}\n\n"

    await update.message.reply_text(text, parse_mode='Markdown')


@admin_only
async def admin_export(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Export all contacts as a CSV file"""
    contacts = db.get_all_contacts()

    if not contacts:
        await update.message.reply_text("📁 No contacts to export.")
        return

    # Create CSV content
    csv_lines = ["ID,User ID,Name,Phone,Organization,Language,Created At"]
    for c in contacts:
        row = [
            str(c.get('id', '')),
            str(c.get('user_id', '')),
            c.get('name', '').replace(',', ';'),
            c.get('phone', ''),
            c.get('organization', '').replace(',', ';'),
            c.get('language', ''),
            c.get('created_at', '')
        ]
        csv_lines.append(','.join(row))

    csv_content = '\n'.join(csv_lines)

    # Send as document
    file = BytesIO(csv_content.encode('utf-8'))
    file.name = f"contacts_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

    await update.message.reply_document(
        document=file,
        filename=file.name,
        caption=f"📁 Exported {len(contacts)} contacts"
    )


@admin_only
async def admin_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Search contacts by name, phone, or organization"""
    if not context.args:
        await update.message.reply_text(
            "🔍 Usage: /admin_search <query>\n\nExample: /admin_search Restaurant"
        )
        return

    query = ' '.join(context.args)
    contacts = db.search_contacts(query)

    if not contacts:
        await update.message.reply_text(f"🔍 No contacts found for: {query}")
        return

    text = f"🔍 **Search Results** for '{query}'\n\n"

    for i, c in enumerate(contacts[:10], 1):
        text += f"**{i}.** {c.get('name', 'N/A')} (ID: {c.get('id')})\n"
        text += f"   📱 {c.get('phone', 'N/A')}\n"
        text += f"   🏢 {c.get('organization', 'N/A')}\n\n"

    if len(contacts) > 10:
        text += f"\n_Showing 10 of {len(contacts)} results_"

    await update.message.reply_text(text, parse_mode='Markdown')


@admin_only
async def admin_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete a contact by ID"""
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "🗑️ Usage: /admin_delete <contact_id>\n\nExample: /admin_delete 5"
        )
        return

    contact_id = int(context.args[0])

    if db.delete_contact(contact_id):
        await update.message.reply_text(f"✅ Contact ID {contact_id} deleted successfully.")
    else:
        await update.message.reply_text(f"❌ Failed to delete contact ID {contact_id}.")


@admin_only
async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show admin help"""
    help_text = """🔐 **Admin Commands**

/admin_stats - Show contact statistics
/admin_list - List recent contacts
/admin_search <query> - Search contacts
/admin_export - Export all contacts as CSV
/admin_delete <id> - Delete a contact by ID
/admin_help - Show this help message
"""
    await update.message.reply_text(help_text, parse_mode='Markdown')

# =============================================================================
# ERROR HANDLER
# =============================================================================

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle errors"""
    logger.error(f"Exception while handling update: {context.error}", exc_info=context.error)

    if update and isinstance(update, Update) and update.effective_message:
        lang = 'ru'
        if hasattr(context, 'user_data') and context.user_data:
            lang = context.user_data.get('language', 'ru')

        try:
            await update.effective_message.reply_text(
                I18n.get(lang, 'error'),
                reply_markup=ReplyKeyboardRemove()
            )
        except Exception:
            pass  # Ignore errors when sending error message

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
    print(f"📊 Logs: bot.log")
    if ADMIN_IDS:
        print(f"🔐 Admin IDs: {ADMIN_IDS}")
    else:
        print("⚠️  No admin IDs configured. Set BOT_ADMIN_IDS to enable admin commands.")

    # Run polling
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
