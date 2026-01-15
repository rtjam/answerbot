import aiosqlite
import logging
from typing import List, Dict, Any, Optional
from .config import DATABASE_FILE

logger = logging.getLogger(__name__)

class Database:
    """Async SQLite database handler for contacts"""

    def __init__(self, db_path: str = DATABASE_FILE):
        self.db_path = db_path

    async def init_db(self) -> None:
        """Initialize database tables"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                await conn.execute("""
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
                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_phone ON contacts(phone)
                """)
                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_created_at ON contacts(created_at)
                """)
                await conn.commit()
            logger.info(f"Database initialized: {self.db_path}")
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise

    async def save_contact(self, user_id: int, name: str, phone: str,
                           organization: str, language: str) -> bool:
        """Save a new contact to the database"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                await conn.execute("""
                    INSERT INTO contacts (user_id, name, phone, organization, language)
                    VALUES (?, ?, ?, ?, ?)
                """, (user_id, name, phone, organization, language))
                await conn.commit()
            logger.info(f"Saved contact for user {user_id}: {phone}")
            return True
        except aiosqlite.IntegrityError:
            logger.warning(f"Duplicate phone number: {phone}")
            return False
        except Exception as e:
            logger.error(f"Failed to save contact: {e}")
            return False

    async def is_phone_duplicate(self, phone: str) -> bool:
        """Check if phone number already exists"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                async with conn.execute(
                    "SELECT 1 FROM contacts WHERE phone = ? LIMIT 1",
                    (phone,)
                ) as cursor:
                    return await cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"Failed to check duplicate phone: {e}")
            return False

    async def get_all_contacts(self) -> List[Dict[str, Any]]:
        """Get all contacts"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                conn.row_factory = aiosqlite.Row
                async with conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts ORDER BY created_at DESC
                """) as cursor:
                    rows = await cursor.fetchall()
                    return [dict(row) for row in rows]
        except Exception as e:
            logger.error(f"Failed to get contacts: {e}")
            return []

    async def get_recent_contacts(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get most recent contacts"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                conn.row_factory = aiosqlite.Row
                async with conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts ORDER BY created_at DESC LIMIT ?
                """, (limit,)) as cursor:
                    rows = await cursor.fetchall()
                    return [dict(row) for row in rows]
        except Exception as e:
            logger.error(f"Failed to get recent contacts: {e}")
            return []

    async def get_stats(self) -> Dict[str, Any]:
        """Get contact statistics"""
        stats = {
            'total': 0,
            'by_language': {},
            'by_date': {},
        }
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                conn.row_factory = aiosqlite.Row
                
                # Total count
                async with conn.execute("SELECT COUNT(*) FROM contacts") as cursor:
                    row = await cursor.fetchone()
                    stats['total'] = row[0] if row else 0

                # By language
                async with conn.execute("""
                    SELECT language, COUNT(*) as count
                    FROM contacts GROUP BY language
                """) as cursor:
                    async for row in cursor:
                        stats['by_language'][row['language']] = row['count']

                # By date (last 7 days)
                async with conn.execute("""
                    SELECT DATE(created_at) as date, COUNT(*) as count
                    FROM contacts
                    WHERE created_at >= DATE('now', '-7 days')
                    GROUP BY DATE(created_at)
                    ORDER BY date DESC
                """) as cursor:
                    async for row in cursor:
                        stats['by_date'][row['date']] = row['count']

        except Exception as e:
            logger.error(f"Failed to get stats: {e}")

        return stats

    async def delete_contact(self, contact_id: int) -> bool:
        """Delete a contact by ID"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                await conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
                await conn.commit()
            logger.info(f"Deleted contact ID: {contact_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete contact: {e}")
            return False

    async def search_contacts(self, query: str) -> List[Dict[str, Any]]:
        """Search contacts by name, phone, or organization"""
        try:
            async with aiosqlite.connect(self.db_path) as conn:
                conn.row_factory = aiosqlite.Row
                async with conn.execute("""
                    SELECT id, user_id, name, phone, organization, language, created_at
                    FROM contacts
                    WHERE name LIKE ? OR phone LIKE ? OR organization LIKE ?
                    ORDER BY created_at DESC
                    LIMIT 20
                """, (f'%{query}%', f'%{query}%', f'%{query}%')) as cursor:
                    rows = await cursor.fetchall()
                    return [dict(row) for row in rows]
        except Exception as e:
            logger.error(f"Failed to search contacts: {e}")
            return []

# Create a global database instance
db = Database()
