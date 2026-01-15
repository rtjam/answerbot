import re
import logging
from datetime import datetime, timedelta
from functools import wraps
from typing import Optional, Dict, Any
from io import BytesIO

from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove, KeyboardButton
from telegram.ext import (
    ContextTypes,
    ConversationHandler
)

from .config import (
    ADMIN_IDS, RATE_LIMIT_MAX, RATE_LIMIT_WINDOW,
    MAX_NAME_LENGTH, MAX_ORGANIZATION_LENGTH
)
from .i18n import I18n, ORG_TYPES
from .database import db

logger = logging.getLogger(__name__)

# =============================================================================
# CONVERSATION STATES
# =============================================================================

LANGUAGE, NAME, PHONE, ORG_TYPE, ORG_NAME, CONFIRM = range(6)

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
    if not text:
        return ""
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
    lang = 'ru'
    if context.user_data:
        lang = get_user_lang(context)

    if update and update.effective_user:
        logger.info(f"Conversation timeout for user {update.effective_user.id}")

    # Clear conversation data
    if context.user_data:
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
    if await db.is_phone_duplicate(phone):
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
        lang,
        'confirm',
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

    notification = f"""
🆕 **New Contact Received!**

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

            success = await db.save_contact(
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
    stats = await db.get_stats()

    if stats['total'] == 0:
        await update.message.reply_text("📊 No contacts collected yet.")
        return

    stats_text = f"""
📊 **Contact Statistics**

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
    contacts = await db.get_recent_contacts(10)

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
    contacts = await db.get_all_contacts()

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
    contacts = await db.search_contacts(query)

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

    if await db.delete_contact(contact_id):
        await update.message.reply_text(f"✅ Contact ID {contact_id} deleted successfully.")
    else:
        await update.message.reply_text(f"❌ Failed to delete contact ID {contact_id}.")


@admin_only
async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show admin help"""
    help_text = """
🔐 **Admin Commands**

/admin_stats - Show contact statistics
/admin_list - List recent contacts
/admin_search <query> - Search contacts
/admin_export - Export all contacts as CSV
/admin_delete <id> - Delete a contact by ID
/admin_help - Show this help message
"""
    await update.message.reply_text(help_text, parse_mode='Markdown')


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
