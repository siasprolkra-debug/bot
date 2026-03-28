import asyncio
import logging
import sqlite3
import json
import os
import random
import time
import re
from datetime import datetime

from telethon import TelegramClient, functions
from telethon.errors import (
    SessionPasswordNeededError,
    FloodWaitError
)
from telethon.tl.types import (
    MessageEntityTextUrl, MessageEntityUrl, MessageEntityMention,
    MessageEntityHashtag, MessageEntityBold, MessageEntityItalic,
    MessageEntityCode, MessageEntityPre, MessageEntityStrike
)

from aiogram import Bot, Dispatcher, F, BaseMiddleware
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest
from typing import Callable, Dict, Any, Awaitable, Union

# ==================== КОНФИГУРАЦИЯ ====================
BOT_TOKEN = "8645316560:AAHY7LkVz8LQVN1Z6b_0bZNMS79qS-_VZdU"

# ==================== АДМИНИСТРАТОРЫ ====================
OWNER_ID = 6897371200  # ВАШ ID - замените!

# ==================== НАСТРОЙКА ЛОГИРОВАНИЯ ====================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==================== ИНИЦИАЛИЗАЦИЯ БОТА ====================
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)


# ==================== УПРАВЛЕНИЕ ДОСТУПОМ ====================
class AccessManager:
    def __init__(self):
        self.admins = {
            OWNER_ID: {"name": "Владелец", "role": "owner", "added_by": None, "added_at": datetime.now()}
        }
        self._load_from_db()

    def _load_from_db(self):
        try:
            cursor = db.conn.cursor()
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY, name TEXT, role TEXT, added_by INTEGER, added_at TIMESTAMP)")
            cursor.execute("SELECT user_id, name, role, added_by, added_at FROM admins")
            for row in cursor.fetchall():
                user_id, name, role, added_by, added_at = row
                self.admins[user_id] = {
                    "name": name,
                    "role": role,
                    "added_by": added_by,
                    "added_at": datetime.fromisoformat(added_at) if added_at else datetime.now()
                }
        except Exception as e:
            logger.error(f"Error loading admins: {e}")

    def _save_to_db(self, user_id, name, role, added_by):
        try:
            cursor = db.conn.cursor()
            cursor.execute(
                "INSERT OR REPLACE INTO admins (user_id, name, role, added_by, added_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, name, role, added_by, datetime.now().isoformat())
            )
            db.conn.commit()
        except Exception as e:
            logger.error(f"Error saving admin: {e}")

    def is_allowed(self, user_id):
        return user_id in self.admins

    def get_role(self, user_id):
        if user_id in self.admins:
            return self.admins[user_id]["role"]
        return None

    def get_name(self, user_id):
        if user_id in self.admins:
            return self.admins[user_id]["name"]
        return str(user_id)

    def add_admin(self, user_id, name, added_by):
        if user_id in self.admins:
            return False, "Пользователь уже является администратором"

        self.admins[user_id] = {
            "name": name,
            "role": "admin",
            "added_by": added_by,
            "added_at": datetime.now()
        }
        self._save_to_db(user_id, name, "admin", added_by)
        return True, "Администратор добавлен"

    def remove_admin(self, user_id):
        if user_id not in self.admins:
            return False, "Пользователь не является администратором"

        if self.admins[user_id]["role"] == "owner":
            return False, "Нельзя удалить владельца"

        del self.admins[user_id]
        try:
            cursor = db.conn.cursor()
            cursor.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
            db.conn.commit()
        except Exception as e:
            logger.error(f"Error removing admin: {e}")

        return True, "Администратор удален"

    def get_admins_list(self):
        result = []
        for uid, info in self.admins.items():
            result.append({
                "id": uid,
                "name": info["name"],
                "role": info["role"],
                "added_by": info.get("added_by"),
                "added_at": info.get("added_at")
            })
        return result


# ==================== MIDDLEWARE ДЛЯ ПРОВЕРКИ ДОСТУПА ====================
class AuthMiddleware(BaseMiddleware):
    async def __call__(
            self,
            handler: Callable[[Union[Message, CallbackQuery], Dict[str, Any]], Awaitable[Any]],
            event: Union[Message, CallbackQuery],
            data: Dict[str, Any]
    ) -> Any:
        user_id = event.from_user.id

        if isinstance(event, CallbackQuery):
            if not access_manager.is_allowed(user_id):
                await event.answer("🔒 У вас нет доступа!", show_alert=True)
                return
            data['user_role'] = access_manager.get_role(user_id)
            data['user_info'] = access_manager.admins.get(user_id)
            return await handler(event, data)

        if isinstance(event, Message):
            if event.text and event.text.startswith(('/start', '/getid', '/add_admin', '/remove_admin', '/admins')):
                return await handler(event, data)

            if not access_manager.is_allowed(user_id):
                await event.answer(
                    "🔒 **Доступ запрещен**\n\n"
                    "У вас нет прав для использования этого бота.\n"
                    "Обратитесь к владельцу.",
                    parse_mode=None
                )
                return

            data['user_role'] = access_manager.get_role(user_id)
            data['user_info'] = access_manager.admins.get(user_id)

        return await handler(event, data)


# ==================== СОСТОЯНИЯ FSM ====================
class AccountAuth(StatesGroup):
    api_id = State()
    api_hash = State()
    phone = State()
    code = State()
    two_fa = State()


class PresetCreation(StatesGroup):
    name = State()
    content_type = State()
    message_text = State()
    media_path = State()
    delay = State()
    duration = State()
    forward_from = State()
    forwarded_message = State()
    preset_id = State()


class PresetEdit(StatesGroup):
    waiting_for_new_text = State()
    waiting_for_new_delay = State()
    waiting_for_new_duration = State()
    waiting_for_account = State()
    waiting_for_username = State()
    waiting_for_media = State()
    waiting_for_forwarded = State()
    waiting_for_new_content_type = State()  # НОВОЕ СОСТОЯНИЕ
    waiting_for_forward_from = State()      # НОВОЕ СОСТОЯНИЕ

# ==================== УПРАВЛЕНИЕ РАССЫЛКАМИ (МУЛЬТИАККАУНТНЫЙ РЕЖИМ) ====================
class BroadcastManager:
    def __init__(self):
        self.active = {}
        self.stopped = set()

    def is_active(self, preset_id, account_id=None):
        if preset_id not in self.active:
            return False
        if account_id:
            return account_id in self.active[preset_id] and self.active[preset_id][account_id]['status'] in ['running', 'flood_wait']
        return any(data['status'] in ['running', 'flood_wait'] for data in self.active.get(preset_id, {}).values())

    def start(self, preset_id, account_id, total_chats):
        if preset_id not in self.active:
            self.active[preset_id] = {}

        self.active[preset_id][account_id] = {
            'sent': 0,
            'errors': 0,
            'total': total_chats,
            'start_time': time.time(),
            'status': 'running',
            'current_index': 0,
            'loop_count': 0,
            'flood_wait_until': 0,
            'flood_wait_message': None,
            'duration_minutes': None  # Будет установлено позже
        }

        if (preset_id, account_id) in self.stopped:
            self.stopped.remove((preset_id, account_id))

    def set_duration(self, preset_id, account_id, duration_minutes):
        """Устанавливает длительность рассылки"""
        if preset_id in self.active and account_id in self.active[preset_id]:
            self.active[preset_id][account_id]['duration_minutes'] = duration_minutes

    def stop(self, preset_id, account_id):
        if preset_id in self.active and account_id in self.active[preset_id]:
            self.active[preset_id][account_id]['status'] = 'stopped'
            self.stopped.add((preset_id, account_id))

    def update(self, preset_id, account_id, sent=0, errors=0, current_index=None):
        if preset_id in self.active and account_id in self.active[preset_id]:
            if sent:
                self.active[preset_id][account_id]['sent'] += sent
            if errors:
                self.active[preset_id][account_id]['errors'] += errors
            if current_index is not None:
                self.active[preset_id][account_id]['current_index'] = current_index

    def set_flood_wait(self, preset_id, account_id, wait_seconds, message=None):
        if preset_id in self.active and account_id in self.active[preset_id]:
            self.active[preset_id][account_id]['flood_wait_until'] = time.time() + wait_seconds
            self.active[preset_id][account_id]['flood_wait_message'] = message
            self.active[preset_id][account_id]['status'] = 'flood_wait'
            logger.warning(f"⏳ Аккаунт {account_id} в FloodWait на {wait_seconds} сек")

    def clear_flood_wait(self, preset_id, account_id):
        if preset_id in self.active and account_id in self.active[preset_id]:
            self.active[preset_id][account_id]['flood_wait_until'] = 0
            self.active[preset_id][account_id]['flood_wait_message'] = None
            self.active[preset_id][account_id]['status'] = 'running'
            logger.info(f"✅ Аккаунт {account_id} вышел из FloodWait")

    def is_flood_wait(self, preset_id, account_id):
        if preset_id in self.active and account_id in self.active[preset_id]:
            if self.active[preset_id][account_id]['flood_wait_until'] > time.time():
                return True
            elif self.active[preset_id][account_id]['status'] == 'flood_wait':
                self.clear_flood_wait(preset_id, account_id)
        return False

    def increment_loop(self, preset_id, account_id):
        if preset_id in self.active and account_id in self.active[preset_id]:
            self.active[preset_id][account_id]['loop_count'] += 1
            self.active[preset_id][account_id]['current_index'] = 0

    def remove(self, preset_id, account_id=None):
        if account_id:
            if preset_id in self.active and account_id in self.active[preset_id]:
                del self.active[preset_id][account_id]
            if (preset_id, account_id) in self.stopped:
                self.stopped.remove((preset_id, account_id))
            if preset_id in self.active and not self.active[preset_id]:
                del self.active[preset_id]
        else:
            if preset_id in self.active:
                del self.active[preset_id]
            self.stopped = {(p, a) for p, a in self.stopped if p != preset_id}

    def get_info(self, preset_id, account_id=None):
        if account_id:
            return self.active.get(preset_id, {}).get(account_id)
        return self.active.get(preset_id)

    def get_all_active(self):
        """Возвращает все активные рассылки (включая те, что в flood wait)"""
        result = []
        for preset_id, accounts in self.active.items():
            for account_id, data in accounts.items():
                # Показываем рассылки в статусе running ИЛИ flood_wait
                if data['status'] in ['running', 'flood_wait']:
                    result.append((preset_id, account_id, data))
        return result


broadcast_manager = BroadcastManager()


# ==================== БАЗА ДАННЫХ ====================
def adapt_datetime(dt):
    return dt.isoformat()


def convert_datetime(s):
    try:
        return datetime.fromisoformat(s.decode())
    except:
        return datetime.now()


sqlite3.register_adapter(datetime, adapt_datetime)
sqlite3.register_converter("timestamp", convert_datetime)


class Database:
    def __init__(self):
        self.conn = None
        self._init_db()

    def _init_db(self):
        self.conn = sqlite3.connect('bot.db', check_same_thread=False, detect_types=sqlite3.PARSE_DECLTYPES)
        cursor = self.conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT UNIQUE,
                api_id INTEGER,
                api_hash TEXT,
                session_file TEXT,
                two_fa TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                content_type TEXT DEFAULT 'text',
                message_text TEXT,
                media_path TEXT,
                delay INTEGER DEFAULT 5,
                duration INTEGER DEFAULT 60,
                forward_from TEXT,
                is_formatted BOOLEAN DEFAULT 0,
                forwarded_data TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preset_id INTEGER,
                chat_id TEXT,
                chat_title TEXT,
                UNIQUE(preset_id, chat_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preset_id INTEGER,
                account_id INTEGER,
                start_time TIMESTAMP,
                end_time TIMESTAMP,
                sent INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                total INTEGER DEFAULT 0,
                loops INTEGER DEFAULT 0,
                status TEXT,
                FOREIGN KEY (preset_id) REFERENCES presets (id),
                FOREIGN KEY (account_id) REFERENCES accounts (id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY,
                name TEXT,
                role TEXT,
                added_by INTEGER,
                added_at TIMESTAMP
            )
        ''')

        self.conn.commit()
        logger.info("✅ База данных инициализирована")

    def migrate_database(self):
        cursor = self.conn.cursor()
        cursor.execute("PRAGMA table_info(presets)")
        columns = [col[1] for col in cursor.fetchall()]

        if 'content_type' not in columns:
            cursor.execute("ALTER TABLE presets ADD COLUMN content_type TEXT DEFAULT 'text'")
        if 'media_path' not in columns:
            cursor.execute("ALTER TABLE presets ADD COLUMN media_path TEXT")
        if 'forward_from' not in columns:
            cursor.execute("ALTER TABLE presets ADD COLUMN forward_from TEXT")
        if 'is_formatted' not in columns:
            cursor.execute("ALTER TABLE presets ADD COLUMN is_formatted BOOLEAN DEFAULT 0")
        if 'forwarded_data' not in columns:
            cursor.execute("ALTER TABLE presets ADD COLUMN forwarded_data TEXT")

        cursor.execute("PRAGMA table_info(history)")
        history_columns = [col[1] for col in cursor.fetchall()]
        if 'loops' not in history_columns:
            cursor.execute("ALTER TABLE history ADD COLUMN loops INTEGER DEFAULT 0")

        self.conn.commit()
        logger.info("✅ База данных обновлена")

    # ========== АККАУНТЫ ==========
    def add_account(self, phone, api_id, api_hash, session_file, two_fa=None):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT OR REPLACE INTO accounts (phone, api_id, api_hash, session_file, two_fa) VALUES (?, ?, ?, ?, ?)",
            (phone, api_id, api_hash, session_file, two_fa)
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_accounts(self):
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, phone, api_id, api_hash, session_file, two_fa FROM accounts ORDER BY id DESC")
        return cursor.fetchall()

    def get_account(self, account_id):
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, phone, api_id, api_hash, session_file, two_fa FROM accounts WHERE id = ?",
                       (account_id,))
        return cursor.fetchone()

    def delete_account(self, account_id):
        cursor = self.conn.cursor()
        cursor.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        self.conn.commit()

    # ========== ПРЕСЕТЫ ==========
    def add_preset(self, name, content_type='text', message_text=None, media_path=None, delay=5, duration=60,
                   forward_from=None, is_formatted=False, forwarded_data=None):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO presets (name, content_type, message_text, media_path, delay, duration, forward_from, is_formatted, forwarded_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, content_type, message_text, media_path, delay, duration, forward_from, is_formatted, forwarded_data)
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_presets(self):
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT id, name, content_type, message_text, media_path, delay, duration, forward_from, is_formatted, forwarded_data FROM presets ORDER BY id DESC")
        return cursor.fetchall()

    def get_preset(self, preset_id):
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT id, name, content_type, message_text, media_path, delay, duration, forward_from, is_formatted, forwarded_data FROM presets WHERE id = ?",
            (preset_id,))
        return cursor.fetchone()

    def update_preset_name(self, preset_id, name):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET name = ? WHERE id = ?", (name, preset_id))
        self.conn.commit()

    def update_preset_text(self, preset_id, new_text):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET message_text = ? WHERE id = ?", (new_text, preset_id))
        self.conn.commit()

    def update_preset_media(self, preset_id, media_path):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET media_path = ? WHERE id = ?", (media_path, preset_id))
        self.conn.commit()

    def update_preset_delay(self, preset_id, new_delay):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET delay = ? WHERE id = ?", (new_delay, preset_id))
        self.conn.commit()

    def update_preset_duration(self, preset_id, new_duration):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET duration = ? WHERE id = ?", (new_duration, preset_id))
        self.conn.commit()

    def update_preset_forwarded_data(self, preset_id, forwarded_data):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET forwarded_data = ? WHERE id = ?", (forwarded_data, preset_id))
        self.conn.commit()

    def delete_preset(self, preset_id):
        cursor = self.conn.cursor()
        cursor.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
        self.conn.commit()

    # ========== ЧАТЫ ==========
    def add_chat(self, preset_id, chat_id, chat_title):
        cursor = self.conn.cursor()
        try:
            cursor.execute("SELECT id FROM chats WHERE preset_id = ? AND chat_id = ?", (preset_id, chat_id))
            if cursor.fetchone():
                return False
            cursor.execute(
                "INSERT INTO chats (preset_id, chat_id, chat_title) VALUES (?, ?, ?)",
                (preset_id, chat_id, chat_title)
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False
        except Exception as e:
            logger.error(f"Error adding chat: {e}")
            return False

    def get_chats(self, preset_id):
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, preset_id, chat_id, chat_title FROM chats WHERE preset_id = ?", (preset_id,))
        return cursor.fetchall()

    def chat_exists(self, preset_id, chat_id):
        cursor = self.conn.cursor()
        cursor.execute("SELECT id FROM chats WHERE preset_id = ? AND chat_id = ?", (preset_id, chat_id))
        return cursor.fetchone() is not None

    def delete_chat(self, chat_id):
        cursor = self.conn.cursor()
        cursor.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        self.conn.commit()

    def clear_chats(self, preset_id):
        cursor = self.conn.cursor()
        cursor.execute("DELETE FROM chats WHERE preset_id = ?", (preset_id,))
        self.conn.commit()

    # ========== ИСТОРИЯ ==========
    def add_history(self, preset_id, account_id, total):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO history (preset_id, account_id, start_time, total, status, loops) VALUES (?, ?, ?, ?, 'running', 0)",
            (preset_id, account_id, datetime.now(), total)
        )
        self.conn.commit()
        return cursor.lastrowid

    def update_history(self, history_id, sent, errors, loops=0, status='completed'):
        cursor = self.conn.cursor()
        cursor.execute(
            "UPDATE history SET sent = ?, errors = ?, loops = ?, end_time = ?, status = ? WHERE id = ?",
            (sent, errors, loops, datetime.now(), status, history_id)
        )
        self.conn.commit()

    def update_preset_content_type(self, preset_id, content_type):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET content_type = ? WHERE id = ?", (content_type, preset_id))
        self.conn.commit()

    def update_preset_forward_from(self, preset_id, forward_from):
        cursor = self.conn.cursor()
        cursor.execute("UPDATE presets SET forward_from = ? WHERE id = ?", (forward_from, preset_id))
        self.conn.commit()

db = Database()
db.migrate_database()
access_manager = AccessManager()


# ==================== TELEGRAM CLIENT MANAGER ====================
class ClientManager:
    def __init__(self):
        self.clients = {}

    async def get_client(self, phone, api_id, api_hash, session_file, two_fa=None):
        if phone in self.clients:
            return self.clients[phone]

        try:
            session_path = f"sessions/{session_file}"
            os.makedirs("sessions", exist_ok=True)

            client = TelegramClient(session_path, api_id, api_hash)
            await client.connect()

            if not await client.is_user_authorized():
                if two_fa:
                    await client.sign_in(phone=phone, password=two_fa)
                else:
                    return None

            self.clients[phone] = client
            return client
        except Exception as e:
            logger.error(f"Error creating client for {phone}: {e}")
            return None

    async def close_client(self, phone):
        if phone in self.clients:
            await self.clients[phone].disconnect()
            del self.clients[phone]

    async def parse_chats(self, account_id):
        account = db.get_account(account_id)
        if not account:
            return None

        client = await self.get_client(account[1], account[2], account[3], account[4], account[5])
        if not client:
            return None

        try:
            dialogs = await client.get_dialogs()
            chats = []
            for dialog in dialogs:
                if dialog.is_group or dialog.is_channel:
                    chat_id = str(dialog.entity.id)
                    if hasattr(dialog.entity, 'megagroup') and dialog.entity.megagroup:
                        chat_id = f"-100{chat_id}"
                    chats.append({
                        'id': chat_id,
                        'title': dialog.name
                    })
            return chats
        except Exception as e:
            logger.error(f"Error parsing chats: {e}")
            return None

    async def parse_folders(self, account_id):
        account = db.get_account(account_id)
        if not account:
            return None

        client = await self.get_client(account[1], account[2], account[3], account[4], account[5])
        if not client:
            return None

        try:
            result = await client(functions.messages.GetDialogFiltersRequest())
            folders = []

            filters = []
            if hasattr(result, 'filters'):
                filters = result.filters
            elif isinstance(result, list):
                filters = result

            for folder in filters:
                if hasattr(folder, 'title') and folder.title:
                    folder_title = folder.title
                    if hasattr(folder_title, 'text'):
                        folder_title = folder_title.text
                    elif hasattr(folder_title, '__str__'):
                        folder_title = str(folder_title)

                    folder_info = {
                        'title': folder_title,
                        'chats': []
                    }

                    peers = getattr(folder, 'include_peers', [])
                    for peer in peers:
                        try:
                            entity = await client.get_entity(peer)
                            chat_id = str(entity.id)
                            if hasattr(entity, 'megagroup') and entity.megagroup:
                                chat_id = f"-100{chat_id}"
                            folder_info['chats'].append({
                                'id': chat_id,
                                'title': getattr(entity, 'title', getattr(entity, 'first_name', 'Unknown'))
                            })
                        except:
                            continue

                    if folder_info['chats']:
                        folders.append(folder_info)

            return folders
        except Exception as e:
            logger.error(f"Error parsing folders: {e}")
            return None

    async def resolve_username(self, account_id, username):
        account = db.get_account(account_id)
        if not account:
            return None

        client = await self.get_client(account[1], account[2], account[3], account[4], account[5])
        if not client:
            return None

        try:
            entity = await client.get_entity(username)
            chat_id = str(entity.id)
            if hasattr(entity, 'megagroup') and entity.megagroup:
                chat_id = f"-100{chat_id}"
            return {
                'id': chat_id,
                'title': getattr(entity, 'title', getattr(entity, 'first_name', 'Unknown'))
            }
        except Exception as e:
            logger.error(f"Error resolving username {username}: {e}")
            return None

    async def save_forwarded_message(self, message: Message, preset_id: int):
        try:
            forwarded_data = {
                'text': message.text or message.caption or '',
                'has_media': False,
                'media_type': None,
                'media_path': None
            }

            if message.photo:
                file = message.photo[-1]
                file_path = f"media/forwarded_{datetime.now().timestamp()}_{file.file_unique_id}.jpg"
                await bot.download(file, file_path)
                forwarded_data['has_media'] = True
                forwarded_data['media_type'] = 'photo'
                forwarded_data['media_path'] = file_path

            elif message.video:
                file = message.video
                file_path = f"media/forwarded_{datetime.now().timestamp()}_{file.file_unique_id}.mp4"
                await bot.download(file, file_path)
                forwarded_data['has_media'] = True
                forwarded_data['media_type'] = 'video'
                forwarded_data['media_path'] = file_path

            elif message.document:
                file = message.document
                file_path = f"media/forwarded_{datetime.now().timestamp()}_{file.file_unique_id}_{file.file_name}"
                await bot.download(file, file_path)
                forwarded_data['has_media'] = True
                forwarded_data['media_type'] = 'document'
                forwarded_data['media_path'] = file_path

            db.update_preset_forwarded_data(preset_id, json.dumps(forwarded_data))
            return True, forwarded_data
        except Exception as e:
            return False, str(e)

    async def send_message(self, client, chat_id, preset):
        try:
            entity = None
            try:
                entity = await client.get_entity(int(chat_id))
            except:
                try:
                    entity = await client.get_entity(str(chat_id))
                except:
                    try:
                        entity = await client.get_entity(chat_id)
                    except:
                        return False, f"Cannot find entity {chat_id}"

            content_type = preset[2]
            forwarded_data = preset[9] if len(preset) > 9 else None

            if content_type == 'forwarded' and forwarded_data:
                try:
                    data = json.loads(forwarded_data)
                    if data.get('has_media') and data.get('media_path') and os.path.exists(data['media_path']):
                        await client.send_file(entity, data['media_path'], caption=data.get('text', ''))
                    else:
                        await client.send_message(entity, data.get('text', ''))
                    return True, None
                except FloodWaitError as e:
                    # Возвращаем ошибку без ожидания
                    return False, f"FloodWaitError: wait {e.seconds}"
                except Exception as e:
                    error_str = str(e)
                    if "A wait of" in error_str and "seconds is required" in error_str:
                        import re
                        match = re.search(r'wait of (\d+) seconds', error_str)
                        if match:
                            return False, f"FloodWaitError: wait {match.group(1)}"
                    return False, f"Ошибка отправки: {e}"

            message_text = preset[3] if preset[3] else ""
            media_path = preset[4]

            try:
                if content_type == 'text':
                    await client.send_message(entity, message_text)
                    return True, None

                elif content_type in ['photo', 'video', 'document']:
                    if media_path and os.path.exists(media_path):
                        await client.send_file(entity, media_path, caption=message_text)
                        return True, None
                    else:
                        return False, "Файл не найден"

                elif content_type == 'forward':
                    if preset[7]:
                        try:
                            source_entity = await client.get_entity(preset[7])
                            messages = await client.get_messages(source_entity, limit=1)
                            if messages:
                                await client.forward_messages(entity, messages)
                                return True, None
                            else:
                                return False, "Нет сообщений для пересылки"
                        except Exception as e:
                            error_str = str(e)
                            if "A wait of" in error_str and "seconds is required" in error_str:
                                import re
                                match = re.search(r'wait of (\d+) seconds', error_str)
                                if match:
                                    return False, f"FloodWaitError: wait {match.group(1)}"
                            return False, f"Ошибка пересылки: {e}"
                    else:
                        return False, "Не указан источник пересылки"

                else:
                    return False, f"Неизвестный тип контента: {content_type}"

            except FloodWaitError as e:
                return False, f"FloodWaitError: wait {e.seconds}"

        except Exception as e:
            error_str = str(e)
            if "A wait of" in error_str and "seconds is required" in error_str:
                import re
                match = re.search(r'wait of (\d+) seconds', error_str)
                if match:
                    return False, f"FloodWaitError: wait {match.group(1)}"
            return False, str(e)

    async def run_broadcast(self, preset_id, account_id):
        preset = db.get_preset(preset_id)
        account = db.get_account(account_id)
        chats = db.get_chats(preset_id)

        if not preset or not account or not chats:
            logger.error(f"Ошибка - нет данных для рассылки (preset={preset_id}, account={account_id})")
            return

        client = await self.get_client(account[1], account[2], account[3], account[4], account[5])
        if not client:
            logger.error(f"Не удалось получить клиент для аккаунта {account[1]}")
            return

        delay = preset[5] if preset[5] is not None else 5
        duration = preset[6] if preset[6] is not None else 60

        logger.info(
            f"🚀 Запуск рассылки для аккаунта {account[1]}: тип={preset[2]}, задержка={delay}с, длительность={duration}мин, чатов={len(chats)}")

        history_id = db.add_history(preset_id, account_id, len(chats))
        broadcast_manager.start(preset_id, account_id, len(chats))
        broadcast_manager.set_duration(preset_id, account_id, duration)  # ДОБАВИТЬ ЭТУ СТРОКУ

        start_time = time.time()
        duration_seconds = duration * 60
        total_sent = 0
        total_errors = 0
        loops = 0
        current_index = 0

        try:
            while True:
                info = broadcast_manager.get_info(preset_id, account_id)
                if not info or info['status'] == 'stopped':
                    logger.info(f"⏹ Рассылка для аккаунта {account[1]} остановлена")
                    break

                elapsed = time.time() - start_time
                if elapsed > duration_seconds:
                    logger.info(f"⏰ Время вышло для аккаунта {account[1]} после {loops} циклов")
                    break

                if broadcast_manager.is_flood_wait(preset_id, account_id):
                    wait_info = broadcast_manager.get_info(preset_id, account_id)
                    wait_until = wait_info['flood_wait_until']
                    wait_seconds = int(wait_until - time.time())
                    if wait_seconds > 0:
                        logger.info(f"⏳ Аккаунт {account[1]} в FloodWait, ждем {wait_seconds} сек...")
                        await asyncio.sleep(min(wait_seconds, 5))
                        continue

                for i in range(current_index, len(chats)):
                    info = broadcast_manager.get_info(preset_id, account_id)
                    if not info or info['status'] == 'stopped':
                        break

                    if time.time() - start_time > duration_seconds:
                        break

                    if broadcast_manager.is_flood_wait(preset_id, account_id):
                        current_index = i
                        logger.info(f"⏳ Аккаунт {account[1]} в FloodWait, сохраняем позицию {i}")
                        break

                    chat = chats[i]
                    chat_id = chat[2]
                    chat_title = chat[3]

                    logger.info(f"📤 Аккаунт {account[1]} → {chat_title}")

                    success, error = await self.send_message(client, chat_id, preset)

                    if success:
                        total_sent += 1
                        broadcast_manager.update(preset_id, account_id, sent=1, current_index=i)
                        logger.info(f"✅ Аккаунт {account[1]} → {chat_title} - отправлено")
                    else:
                        if error and "FloodWaitError" in error:
                            import re
                            match = re.search(r'wait (\d+)', error)
                            wait_time = int(match.group(1)) if match else 60
                            broadcast_manager.set_flood_wait(preset_id, account_id, wait_time, error)
                            current_index = i
                            logger.warning(f"⚠️ Аккаунт {account[1]} → FloodWait на {wait_time} сек, позиция {i}")
                            break
                        else:
                            total_errors += 1
                            broadcast_manager.update(preset_id, account_id, errors=1, current_index=i)
                            logger.error(f"❌ Аккаунт {account[1]} → {chat_title}: {error}")

                    await asyncio.sleep(delay)

                if broadcast_manager.is_flood_wait(preset_id, account_id):
                    continue

                loops += 1
                broadcast_manager.increment_loop(preset_id, account_id)
                current_index = 0
                logger.info(f"🔄 Аккаунт {account[1]} завершил цикл {loops}")
                await asyncio.sleep(1)

        except Exception as e:
            logger.error(f"❌ Ошибка в рассылке для аккаунта {account[1]}: {e}")
        finally:
            info = broadcast_manager.get_info(preset_id, account_id)
            if info and info['status'] == 'stopped':
                db.update_history(history_id, total_sent, total_errors, loops, 'stopped')
            else:
                db.update_history(history_id, total_sent, total_errors, loops, 'completed')
            broadcast_manager.remove(preset_id, account_id)
            logger.info(
                f"📊 Рассылка для аккаунта {account[1]} завершена. Отправлено: {total_sent}, Ошибок: {total_errors}")


client_manager = ClientManager()


# ==================== КЛАВИАТУРЫ ====================
def main_keyboard():
    kb = [
        [KeyboardButton(text="➕ Добавить аккаунт"), KeyboardButton(text="👤 Аккаунты")],
        [KeyboardButton(text="📦 Пресеты"), KeyboardButton(text="🚀 Активные рассылки")],
        [KeyboardButton(text="📊 Статус"), KeyboardButton(text="📈 Статистика")]
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def cancel_keyboard():
    kb = [[KeyboardButton(text="❌ Отмена")]]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def content_type_keyboard():
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="📝 Текст", callback_data="content_text"),
        InlineKeyboardButton(text="🖼 Фото", callback_data="content_photo")
    )
    kb.row(
        InlineKeyboardButton(text="🎬 Видео", callback_data="content_video"),
        InlineKeyboardButton(text="📄 Документ", callback_data="content_document")
    )
    kb.row(
        InlineKeyboardButton(text="🔄 Переслать из чата", callback_data="content_forward"),
        InlineKeyboardButton(text="📎 Переслать боту", callback_data="content_forwarded")
    )
    return kb.as_markup()


def preset_menu_keyboard(preset_id):
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="📝 Редактировать текст", callback_data=f"edit_text_{preset_id}"),
        InlineKeyboardButton(text="🖼 Редактировать медиа", callback_data=f"edit_media_{preset_id}")
    )
    kb.row(
        InlineKeyboardButton(text="🔄 Изменить тип контента", callback_data=f"change_type_{preset_id}")  # НОВАЯ КНОПКА
    )
    kb.row(
        InlineKeyboardButton(text="⏱ Задержка", callback_data=f"edit_delay_{preset_id}"),
        InlineKeyboardButton(text="⏳ Длительность", callback_data=f"edit_duration_{preset_id}")
    )
    kb.row(
        InlineKeyboardButton(text="📋 Чаты", callback_data=f"view_chats_{preset_id}"),
        InlineKeyboardButton(text="➕ Добавить чат", callback_data=f"add_chat_menu_{preset_id}")
    )
    kb.row(
        InlineKeyboardButton(text="📂 Из папки", callback_data=f"from_folder_{preset_id}"),
        InlineKeyboardButton(text="🔄 Обновить пересланное", callback_data=f"update_forwarded_{preset_id}")
    )
    kb.row(
        InlineKeyboardButton(text="🚀 Запустить", callback_data=f"run_preset_{preset_id}"),
        InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_preset_{preset_id}")
    )
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_presets"))
    return kb.as_markup()

#========================================================================================
@dp.callback_query(lambda c: c.data.startswith("change_type_"))
async def change_preset_type(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_preset_id=preset_id)

    # Используем ту же клавиатуру, что и при создании пресета
    await query.message.edit_text(
        "📦 **Выберите новый тип контента:**\n\n"
        "• 📝 Текст - простое текстовое сообщение\n"
        "• 🖼 Фото - отправка фото с подписью\n"
        "• 🎬 Видео - отправка видео с подписью\n"
        "• 📄 Документ - отправка документа\n"
        "• 🔄 Переслать из чата - пересылка последнего сообщения из другого чата\n"
        "• 📎 Переслать боту - перешлите любое сообщение боту для рассылки",
        reply_markup=content_type_keyboard()
    )
    await state.set_state(PresetEdit.waiting_for_new_content_type)
#remnea

@dp.callback_query(lambda c: c.data.startswith("content_"), PresetEdit.waiting_for_new_content_type)
async def edit_preset_content_type(query: CallbackQuery, state: FSMContext):
    content_type = query.data.split("_")[1]
    data = await state.get_data()
    preset_id = data['edit_preset_id']

    await state.update_data(new_content_type=content_type, edit_preset_id=preset_id)

    if content_type == 'forward':
        await query.message.edit_text(
            "🔄 **Введите username или ID чата, из которого будет пересылаться сообщение:**\n\n"
            "Например: @channel_name или -1001234567890\n\n"
            "Будет переслано последнее сообщение из этого чата"
        )
        await state.set_state(PresetEdit.waiting_for_forward_from)

    elif content_type == 'forwarded':
        await query.message.edit_text(
            "📎 **Перешлите сообщение, которое нужно рассылать:**\n\n"
            "Просто перешлите любое сообщение (текст, фото, видео) в этот чат\n\n"
            "Сообщение будет сохранено и использовано для рассылки"
        )
        await state.set_state(PresetEdit.waiting_for_forwarded)

    elif content_type in ['photo', 'video', 'document']:
        await query.message.edit_text(
            f"📎 **Отправьте {content_type} файл:**\n\n"
            "Просто отправьте файл в этот чат\n\n"
            "Также можно добавить подпись к файлу"
        )
        await state.set_state(PresetEdit.waiting_for_media)

    else:  # text
        await query.message.edit_text(
            "📝 **Введите новый текст сообщения:**\n\n"
            "Поддерживается форматирование:\n"
            "**жирный** __курсив__ ~~зачеркнутый~~ `моноширинный`\n"
            "Ссылки автоматически определяются"
        )
        await state.set_state(PresetEdit.waiting_for_new_text)

    await query.answer()

#=============================

@dp.message(PresetEdit.waiting_for_forward_from)
async def edit_preset_forward_from(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    preset_id = data['edit_preset_id']
    forward_from = message.text.strip()
    new_content_type = data.get('new_content_type', 'forward')

    # Обновляем пресет
    db.update_preset_content_type(preset_id, new_content_type)
    db.update_preset_forward_from(preset_id, forward_from)
    db.update_preset_text(preset_id, None)
    db.update_preset_media(preset_id, None)
    db.update_preset_forwarded_data(preset_id, None)

    await state.clear()
    await message.answer(
        f"✅ **Пресет обновлен!**\n\n"
        f"Тип контента: Пересылка из чата\n"
        f"Источник: {forward_from}"
    )

    preset = db.get_preset(preset_id)
    if preset:
        await preset_menu_display(message, preset)

#=======


# ==================== КОМАНДЫ ДЛЯ УПРАВЛЕНИЯ АДМИНИСТРАТОРАМИ ====================
@dp.message(Command("getid"))
async def get_id(message: Message):
    await message.answer(
        f"🆔 **Ваш Telegram ID:** `{message.from_user.id}`\n\n"
        f"👤 **Имя:** {message.from_user.first_name}\n"
        f"🔗 **Username:** @{message.from_user.username if message.from_user.username else 'нет'}\n\n"
        f"*Этот ID можно использовать для добавления в администраторы*",
        parse_mode=None
    )


@dp.message(Command("add_admin"))
async def add_admin(message: Message):
    user_id = message.from_user.id

    if access_manager.get_role(user_id) != "owner":
        await message.answer("❌ Только владелец может добавлять администраторов!")
        return

    args = message.text.split(maxsplit=2)
    if len(args) < 3:
        await message.answer(
            "❌ **Формат:**\n"
            "/add_admin <user_id> <имя>\n\n"
            "Пример: /add_admin 123456789 Друг\n\n"
            "Чтобы узнать свой ID, используйте команду /getid"
        )
        return

    try:
        new_user_id = int(args[1])
        name = args[2]

        success, msg = access_manager.add_admin(new_user_id, name, user_id)

        if success:
            await message.answer(
                f"✅ **Администратор добавлен!**\n\n"
                f"🆔 ID: `{new_user_id}`\n"
                f"👤 Имя: {name}\n"
                f"📅 Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
            )

            try:
                await bot.send_message(
                    new_user_id,
                    f"🎉 **Вас добавили в администраторы бота!**\n\n"
                    f"👤 Добавил: {access_manager.get_name(user_id)}\n"
                    f"📅 Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                    f"Теперь вы можете использовать все функции бота."
                )
            except:
                pass
        else:
            await message.answer(f"❌ {msg}")
    except ValueError:
        await message.answer("❌ Неверный формат ID. Нужно число.")


@dp.message(Command("remove_admin"))
async def remove_admin(message: Message):
    user_id = message.from_user.id

    if access_manager.get_role(user_id) != "owner":
        await message.answer("❌ Только владелец может удалять администраторов!")
        return

    args = message.text.split()
    if len(args) < 2:
        await message.answer("❌ Формат: /remove_admin <user_id>")
        return

    try:
        remove_user_id = int(args[1])

        if remove_user_id == user_id:
            await message.answer("❌ Нельзя удалить самого себя!")
            return

        success, msg = access_manager.remove_admin(remove_user_id)

        if success:
            await message.answer(f"✅ {msg}")

            try:
                await bot.send_message(
                    remove_user_id,
                    f"⚠️ **Вас удалили из администраторов бота!**\n\n"
                    f"👤 Удалил: {access_manager.get_name(user_id)}\n"
                    f"📅 Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                    f"Доступ к боту ограничен."
                )
            except:
                pass
        else:
            await message.answer(f"❌ {msg}")
    except ValueError:
        await message.answer("❌ Неверный формат ID.")


@dp.message(Command("admins"))
async def list_admins(message: Message):
    user_id = message.from_user.id

    if not access_manager.is_allowed(user_id):
        await message.answer("❌ Нет доступа!")
        return

    admins = access_manager.get_admins_list()
    if not admins:
        await message.answer("📋 Список администраторов пуст.")
        return

    text = "👥 **Список администраторов:**\n\n"
    for admin in admins:
        role_emoji = "👑" if admin["role"] == "owner" else "👤"
        added_by = access_manager.get_name(admin["added_by"]) if admin["added_by"] else "-"
        added_at = admin["added_at"].strftime('%d.%m.%Y') if admin["added_at"] else "-"

        text += f"{role_emoji} **{admin['name']}**\n"
        text += f"   🆔 ID: `{admin['id']}`\n"
        text += f"   📅 Добавлен: {added_at}\n"
        text += f"   👤 Добавил: {added_by}\n\n"

    await message.answer(text, parse_mode=None)


# ==================== СТАРТ ====================
@dp.message(Command("start"))
async def cmd_start(message: Message):
    user_id = message.from_user.id

    if access_manager.is_allowed(user_id):
        role = "владелец" if access_manager.get_role(user_id) == "owner" else "администратор"
        await message.answer(
            f"🚀 **Бот для рассылок**\n\n"
            f"👋 Привет, {access_manager.get_name(user_id)}!\n"
            f"🔑 Ваша роль: {role}\n\n"
            f"Выберите действие:",
            parse_mode=None,
            reply_markup=main_keyboard()
        )
    else:
        await message.answer(
            f"🔒 **Доступ запрещен**\n\n"
            f"У вас нет прав для использования этого бота.\n\n"
            f"Для получения доступа обратитесь к владельцу и отправьте ему ваш ID:\n"
            f"`{user_id}`\n\n"
            f"*Чтобы узнать свой ID, используйте команду /getid*",
            parse_mode=None
        )


# ==================== ДОБАВЛЕНИЕ АККАУНТА ====================
@dp.message(F.text == "➕ Добавить аккаунт")
async def add_account_start(message: Message, state: FSMContext):
    await message.answer(
        "Введите API ID (число):",
        reply_markup=cancel_keyboard()
    )
    await state.set_state(AccountAuth.api_id)


@dp.message(AccountAuth.api_id)
async def process_api_id(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    try:
        api_id = int(message.text)
        await state.update_data(api_id=api_id)
        await message.answer("Введите API HASH:")
        await state.set_state(AccountAuth.api_hash)
    except:
        await message.answer("❌ Нужно число!")


@dp.message(AccountAuth.api_hash)
async def process_api_hash(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    await state.update_data(api_hash=message.text)
    await message.answer("Введите номер телефона (например +79123456789):")
    await state.set_state(AccountAuth.phone)


@dp.message(AccountAuth.phone)
async def process_phone(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    phone = message.text.strip()
    if not re.match(r'^\+?\d{10,15}$', phone):
        await message.answer("❌ Неверный формат номера")
        return

    data = await state.get_data()
    session_file = f"{phone.replace('+', '')}.session"

    client = TelegramClient(f"sessions/{session_file}", data['api_id'], data['api_hash'])
    await client.connect()

    try:
        await client.send_code_request(phone)
        await state.update_data(phone=phone, session_file=session_file, client=client)
        await message.answer("Введите код из Telegram:")
        await state.set_state(AccountAuth.code)
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
        await state.clear()


@dp.message(AccountAuth.code)
async def process_code(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    client = data['client']

    try:
        await client.sign_in(phone=data['phone'], code=message.text.strip())
        db.add_account(data['phone'], data['api_id'], data['api_hash'], data['session_file'])
        await client.disconnect()
        await state.clear()
        await message.answer("✅ Аккаунт добавлен!", reply_markup=main_keyboard())
    except SessionPasswordNeededError:
        await message.answer("🔐 Введите пароль 2FA:")
        await state.set_state(AccountAuth.two_fa)
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
        await state.clear()


@dp.message(AccountAuth.two_fa)
async def process_2fa(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    client = data['client']

    try:
        await client.sign_in(password=message.text)
        db.add_account(data['phone'], data['api_id'], data['api_hash'], data['session_file'], message.text)
        await client.disconnect()
        await state.clear()
        await message.answer("✅ Аккаунт добавлен!", reply_markup=main_keyboard())
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
        await state.clear()


# ==================== УПРАВЛЕНИЕ АККАУНТАМИ ====================
@dp.message(F.text == "👤 Аккаунты")
async def list_accounts(message: Message):
    accounts = db.get_accounts()
    if not accounts:
        await message.answer("Нет аккаунтов")
        return

    text = "👤 **Аккаунты:**\n\n"
    kb = InlineKeyboardBuilder()

    for acc in accounts:
        text += f"📱 {acc[1]}\n"
        kb.row(InlineKeyboardButton(
            text=f"📱 {acc[1]}",
            callback_data=f"acc_{acc[0]}"
        ))

    await message.answer(text, parse_mode=None, reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("acc_"))
async def account_details(query: CallbackQuery):
    await query.answer()

    acc_id = int(query.data.split("_")[1])
    acc = db.get_account(acc_id)

    if not acc:
        await query.message.edit_text("Не найден")
        return

    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="❌ Удалить", callback_data=f"delacc_{acc_id}"),
        InlineKeyboardButton(text="📁 Чаты", callback_data=f"chats_{acc_id}"),
        InlineKeyboardButton(text="📂 Папки", callback_data=f"folders_{acc_id}")
    )
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data="back_accounts"))

    await query.message.edit_text(
        f"📱 **Аккаунт**\n\nНомер: {acc[1]}\nID: {acc[0]}",
        parse_mode=None,
        reply_markup=kb.as_markup()
    )


@dp.callback_query(lambda c: c.data.startswith("delacc_") and not c.data.startswith("delacc_yes_"))
async def delete_account_confirm(query: CallbackQuery):
    await query.answer()

    acc_id = int(query.data.split("_")[1])

    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Да", callback_data=f"delacc_yes_{acc_id}"),
        InlineKeyboardButton(text="❌ Нет", callback_data=f"acc_{acc_id}")
    )

    await query.message.edit_text(
        "❓ **Удалить аккаунт?**",
        parse_mode=None,
        reply_markup=kb.as_markup()
    )


@dp.callback_query(lambda c: c.data.startswith("delacc_yes_"))
async def delete_account(query: CallbackQuery):
    await query.answer("✅ Удалено")

    acc_id = int(query.data.split("_")[2])
    db.delete_account(acc_id)
    await list_accounts(query.message)


@dp.callback_query(lambda c: c.data == "back_accounts")
async def back_to_accounts(query: CallbackQuery):
    await query.answer()
    await list_accounts(query.message)


# ==================== ПАРСИНГ ЧАТОВ ====================
@dp.callback_query(lambda c: c.data.startswith("chats_"))
async def parse_chats(query: CallbackQuery):
    await query.answer()

    acc_id = int(query.data.split("_")[1])
    await query.message.edit_text("🔄 Парсинг чатов...")

    chats = await client_manager.parse_chats(acc_id)

    if not chats:
        await query.message.edit_text(
            "❌ Нет чатов",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data=f"acc_{acc_id}")]
            ])
        )
        return

    text = f"📊 **Найдено чатов: {len(chats)}**\n\n"
    for chat in chats[:10]:
        text += f"• {chat['title'][:30]}...\n"

    await query.message.edit_text(
        text,
        parse_mode=None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data=f"acc_{acc_id}")]
        ])
    )


# ==================== ПАРСИНГ ПАПОК ====================
@dp.callback_query(lambda c: c.data.startswith("folders_"))
async def parse_folders(query: CallbackQuery):
    await query.answer()

    acc_id = int(query.data.split("_")[1])
    await query.message.edit_text("🔄 Парсинг папок...")

    folders = await client_manager.parse_folders(acc_id)

    if not folders:
        await query.message.edit_text(
            "❌ Нет папок",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data=f"acc_{acc_id}")]
            ])
        )
        return

    text = f"📂 **Найдено папок: {len(folders)}**\n\n"
    for folder in folders:
        text += f"• {folder['title']} ({len(folder['chats'])} чатов)\n"

    await query.message.edit_text(
        text,
        parse_mode=None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data=f"acc_{acc_id}")]
        ])
    )


# ==================== УПРАВЛЕНИЕ ПРЕСЕТАМИ ====================
@dp.message(F.text == "📦 Пресеты")
async def list_presets(message: Message):
    presets = db.get_presets()
    if not presets:
        kb = InlineKeyboardBuilder()
        kb.row(InlineKeyboardButton(text="➕ Создать пресет", callback_data="new_preset"))
        await message.answer("📦 **Нет пресетов**\n\nСоздайте первый пресет:",
                             parse_mode=None,
                             reply_markup=kb.as_markup())
        return

    text = "📦 **Пресеты:**\n\n"
    kb = InlineKeyboardBuilder()

    for p in presets:
        chats = db.get_chats(p[0])
        content_emoji = {
            'text': '📝',
            'photo': '🖼',
            'video': '🎬',
            'document': '📄',
            'forward': '🔄',
            'forwarded': '📎'
        }.get(p[2], '📝')

        # Безопасно получаем значения с проверкой на None
        delay = p[5] if p[5] is not None else 5
        duration = p[6] if p[6] is not None else 60

        text += f"{content_emoji} **{p[1]}**\n"
        text += f"   Чатов: {len(chats)} | Задержка: {delay}с | Длит: {duration}мин\n\n"
        kb.row(InlineKeyboardButton(
            text=f"{content_emoji} {p[1]}",
            callback_data=f"preset_menu_{p[0]}"
        ))

    kb.row(InlineKeyboardButton(text="➕ Создать пресет", callback_data="new_preset"))

    await message.answer(text, parse_mode=None, reply_markup=kb.as_markup())

@dp.callback_query(lambda c: c.data == "new_preset")
async def new_preset(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await query.message.edit_text("📝 **Введите название пресета:**")
    await state.set_state(PresetCreation.name)


@dp.message(PresetCreation.name)
async def preset_name(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    await state.update_data(name=message.text)

    await message.answer(
        "📦 **Выберите тип контента:**\n\n"
        "• 📝 Текст - простое текстовое сообщение\n"
        "• 🖼 Фото - отправка фото с подписью\n"
        "• 🎬 Видео - отправка видео с подписью\n"
        "• 📄 Документ - отправка документа\n"
        "• 🔄 Переслать из чата - пересылка последнего сообщения из другого чата\n"
        "• 📎 Переслать боту - перешлите любое сообщение боту для рассылки",
        reply_markup=content_type_keyboard()
    )
    await state.set_state(PresetCreation.content_type)


@dp.callback_query(lambda c: c.data.startswith("content_"))
async def preset_content_type(query: CallbackQuery, state: FSMContext):
    await query.answer()

    content_type = query.data.split("_")[1]
    await state.update_data(content_type=content_type)

    if content_type == 'forward':
        await query.message.edit_text(
            "🔄 **Введите username или ID чата, из которого будет пересылаться сообщение:**\n\n"
            "Например: @channel_name или -1001234567890\n\n"
            "Будет переслано последнее сообщение из этого чата"
        )
        await state.set_state(PresetCreation.forward_from)
    elif content_type == 'forwarded':
        await query.message.edit_text(
            "📎 **Перешлите сообщение, которое нужно рассылать:**\n\n"
            "Просто перешлите любое сообщение (текст, фото, видео) в этот чат\n\n"
            "Сообщение будет сохранено и использовано для рассылки"
        )
        await state.set_state(PresetCreation.forwarded_message)
    else:
        await query.message.edit_text(
            "📝 **Введите текст сообщения (подпись для медиа):**\n\n"
            "Поддерживается форматирование:\n"
            "**жирный** __курсив__ ~~зачеркнутый~~ `моноширинный`\n"
            "Ссылки автоматически определяются"
        )
        await state.set_state(PresetCreation.message_text)


@dp.message(PresetCreation.forwarded_message)
async def preset_forwarded_message(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()

    preset_id = db.add_preset(
        name=data['name'],
        content_type='forwarded',
        delay=5,
        duration=60,
        is_formatted=False
    )

    success, forwarded_data = await client_manager.save_forwarded_message(message, preset_id)

    if not success:
        await message.answer(f"❌ Ошибка сохранения сообщения: {forwarded_data}")
        await state.clear()
        return

    await state.update_data(
        preset_id=preset_id,
        forwarded_data=json.dumps(forwarded_data)
    )

    await message.answer(
        "✅ **Сообщение сохранено!**\n\n"
        f"📝 Текст: {forwarded_data['text'][:100]}...\n"
        f"{'📎 Есть медиа' if forwarded_data['has_media'] else '📎 Без медиа'}\n\n"
        "⏱ **Введите задержку между сообщениями (в секундах):**\n\n(по умолчанию 5)"
    )
    await state.set_state(PresetCreation.delay)


@dp.message(PresetCreation.forward_from)
async def preset_forward_from(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    await state.update_data(forward_from=message.text.strip())
    await message.answer("⏱ **Введите задержку между сообщениями (в секундах):**\n\n(по умолчанию 5)")
    await state.set_state(PresetCreation.delay)


@dp.message(PresetCreation.message_text)
async def preset_text(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    await state.update_data(message_text=message.text)
    await state.update_data(is_formatted=True)

    data = await state.get_data()
    content_type = data.get('content_type')

    if content_type in ['photo', 'video', 'document']:
        await message.answer(
            f"📎 **Отправьте {content_type} файл:**\n\n"
            "Просто отправьте файл в этот чат"
        )
        await state.set_state(PresetCreation.media_path)
    else:
        await message.answer("⏱ **Введите задержку между сообщениями (в секундах):**\n\n(по умолчанию 5)")
        await state.set_state(PresetCreation.delay)


@dp.message(PresetCreation.media_path)
async def preset_media(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    if message.photo:
        file = message.photo[-1]
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}.jpg"
    elif message.video:
        file = message.video
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}.mp4"
    elif message.document:
        file = message.document
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}_{file.file_name}"
    else:
        await message.answer("❌ Отправьте фото, видео или документ")
        return

    os.makedirs("media", exist_ok=True)
    await bot.download(file, file_path)
    await state.update_data(media_path=file_path)

    await message.answer("⏱ **Введите задержку между сообщениями (в секундах):**\n\n(по умолчанию 5)")
    await state.set_state(PresetCreation.delay)


@dp.message(PresetCreation.delay)
async def preset_delay(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    try:
        delay = int(message.text) if message.text.strip() else 5
        data = await state.get_data()

        if 'preset_id' in data:
            db.update_preset_delay(data['preset_id'], delay)
        else:
            await state.update_data(delay=delay)

        await state.update_data(delay=delay)
        await message.answer("⏳ **Введите длительность рассылки (в минутах):**\n\n(по умолчанию 60)")
        await state.set_state(PresetCreation.duration)
    except ValueError:
        await message.answer("❌ Введите число")


@dp.message(PresetCreation.duration)
async def preset_duration(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    try:
        duration = int(message.text) if message.text.strip() else 60
        data = await state.get_data()

        if 'preset_id' in data:
            preset_id = data['preset_id']
            db.update_preset_duration(preset_id, duration)
            if 'name' in data:
                db.update_preset_name(preset_id, data['name'])
        else:
            preset_id = db.add_preset(
                name=data['name'],
                content_type=data.get('content_type', 'text'),
                message_text=data.get('message_text', ''),
                media_path=data.get('media_path'),
                delay=data['delay'],
                duration=duration,
                forward_from=data.get('forward_from'),
                is_formatted=data.get('is_formatted', False),
                forwarded_data=data.get('forwarded_data')
            )

        await state.clear()

        await message.answer(
            f"✅ **Пресет создан!**\n\n"
            f"Название: {data['name']}\n"
            f"Тип: {data.get('content_type', 'text')}\n"
            f"Задержка: {data.get('delay', 5)} сек\n"
            f"Длительность: {duration} мин",
            reply_markup=main_keyboard()
        )
    except ValueError:
        await message.answer("❌ Введите число")


# ==================== ОТОБРАЖЕНИЕ МЕНЮ ПРЕСЕТА ====================
async def preset_menu_display(target, preset):
    chats = db.get_chats(preset[0])
    is_active = any(broadcast_manager.is_active(preset[0], acc[0]) for acc in db.get_accounts())
    status_text = "🟢 Активна" if is_active else "⚪ Неактивна"
    content_emoji = {
        'text': '📝',
        'photo': '🖼',
        'video': '🎬',
        'document': '📄',
        'forward': '🔄',
        'forwarded': '📎'
    }.get(preset[2], '📝')

    text = f"{content_emoji} Пресет: {preset[1]}\n\n{status_text}\n"

    if preset[2] == 'forward':
        text += f"🔄 Пересылка из: {preset[7]}\n"
    elif preset[2] == 'forwarded' and preset[9]:
        try:
            data = json.loads(preset[9])
            text += f"📎 Пересланное сообщение\n"
            text += f"📝 Текст: {data.get('text', '')[:100] if data.get('text') else 'Нет текста'}...\n"
            text += f"{'📎 Есть медиа' if data.get('has_media') else '📎 Без медиа'}\n"
        except:
            text += f"📎 Пересланное сообщение (ошибка парсинга)\n"
    elif preset[2] in ['photo', 'video', 'document']:
        if preset[4]:
            text += f"📎 Медиа: {os.path.basename(preset[4])}\n"
        if preset[3]:
            text += f"📝 Подпись: {preset[3][:100] if preset[3] else 'Нет подписи'}...\n"
    else:
        # Текстовый пресет
        message_text = preset[3] if preset[3] else "Нет текста"
        if preset[8]:
            text += f"📝 Текст (с форматированием): {message_text[:100]}...\n"
        else:
            text += f"📝 Текст: {message_text[:100]}...\n"

    text += f"⏱ Задержка: {preset[5] if preset[5] else 5} сек\n"

    # Получаем информацию о текущих рассылках
    active_broadcasts_info = broadcast_manager.get_info(preset[0])
    original_duration = preset[6] if preset[6] else 60

    # Проверяем, есть ли активные рассылки
    if active_broadcasts_info:
        # Ищем первую активную рассылку для отображения времени
        remaining_time_displayed = False
        for acc_id, acc_data in active_broadcasts_info.items():
            if acc_data['status'] in ['running', 'flood_wait'] and acc_data.get('duration_minutes'):
                # Вычисляем оставшееся время
                elapsed = time.time() - acc_data['start_time']
                total_seconds = acc_data['duration_minutes'] * 60
                remaining_seconds = total_seconds - elapsed

                if remaining_seconds > 0:
                    remaining_minutes = int(remaining_seconds // 60)
                    remaining_sec = int(remaining_seconds % 60)
                    text += f"⏳ Осталось времени: {remaining_minutes} мин {remaining_sec} сек\n"
                    remaining_time_displayed = True
                elif remaining_seconds <= 0:
                    text += f"⏳ Время рассылки истекло\n"
                    remaining_time_displayed = True
                break

        if not remaining_time_displayed:
            text += f"⏳ Длительность: {original_duration} мин\n"
    else:
        text += f"⏳ Длительность: {original_duration} мин\n"

    text += f"📊 Чатов в списке: {len(chats)}\n"

    # Добавляем информацию о текущих рассылках с детальным отображением времени
    if active_broadcasts_info:
        text += "\n--- Активные рассылки ---\n"
        for acc_id, acc_data in active_broadcasts_info.items():
            if acc_data['status'] in ['running', 'flood_wait']:
                account = db.get_account(acc_id)
                acc_phone = account[1] if account else str(acc_id)
                progress = acc_data['sent'] / acc_data['total'] * 100 if acc_data['total'] > 0 else 0

                # Вычисляем оставшееся время для каждого аккаунта
                time_text = ""
                if acc_data.get('duration_minutes'):
                    elapsed = time.time() - acc_data['start_time']
                    total_seconds = acc_data['duration_minutes'] * 60
                    remaining_seconds = total_seconds - elapsed
                    if remaining_seconds > 0:
                        remaining_minutes = int(remaining_seconds // 60)
                        remaining_sec = int(remaining_seconds % 60)
                        time_text = f" | ⏳ Осталось: {remaining_minutes}м {remaining_sec}с"
                    else:
                        time_text = " | ⏰ Время вышло"

                if acc_data['status'] == 'flood_wait':
                    wait_until = acc_data.get('flood_wait_until', 0)
                    wait_left = int(wait_until - time.time())
                    if wait_left > 0:
                        text += f"👤 {acc_phone}: {acc_data['sent']}/{acc_data['total']} ({progress:.1f}%) ⏳ FloodWait {wait_left} сек{time_text}\n"
                    else:
                        text += f"👤 {acc_phone}: {acc_data['sent']}/{acc_data['total']} ({progress:.1f}%){time_text}\n"
                else:
                    text += f"👤 {acc_phone}: {acc_data['sent']}/{acc_data['total']} ({progress:.1f}%){time_text}\n"

    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(
                text,
                parse_mode=None,
                reply_markup=preset_menu_keyboard(preset[0])
            )
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e):
                raise e
    else:
        await target.answer(
            text,
            parse_mode=None,
            reply_markup=preset_menu_keyboard(preset[0])
        )

@dp.callback_query(lambda c: c.data.startswith("preset_menu_"))
async def preset_menu(query: CallbackQuery):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    preset = db.get_preset(preset_id)
    if not preset:
        await query.message.edit_text("Пресет не найден")
        return
    await preset_menu_display(query, preset)


# ==================== РЕДАКТИРОВАНИЕ ПРЕСЕТА ====================
@dp.callback_query(lambda c: c.data.startswith("update_forwarded_"))
async def update_forwarded(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_id=preset_id)
    await query.message.edit_text(
        "📎 **Перешлите новое сообщение для рассылки:**\n\n"
        "Просто перешлите любое сообщение (текст, фото, видео) в этот чат"
    )
    await state.set_state(PresetEdit.waiting_for_forwarded)


@dp.message(PresetEdit.waiting_for_forwarded)
async def process_new_forwarded(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    preset_id = data.get('edit_preset_id') or data.get('edit_id')

    # Если это изменение типа контента
    if 'new_content_type' in data:
        new_type = data['new_content_type']
        db.update_preset_content_type(preset_id, new_type)

    success, forwarded_data = await client_manager.save_forwarded_message(message, preset_id)

    if not success:
        await message.answer(f"❌ Ошибка сохранения сообщения: {forwarded_data}")
        await state.clear()
        return

    # Очищаем другие поля
    db.update_preset_text(preset_id, None)
    db.update_preset_media(preset_id, None)
    db.update_preset_forward_from(preset_id, None)

    await state.clear()

    if 'new_content_type' in data:
        await message.answer(
            f"✅ **Пресет обновлен!**\n\n"
            f"Тип контента: Пересланное сообщение\n"
            f"📝 Текст: {forwarded_data['text'][:100]}...\n"
            f"{'📎 Есть медиа' if forwarded_data['has_media'] else '📎 Без медиа'}"
        )
    else:
        await message.answer("✅ **Пересланное сообщение обновлено!**")

    preset = db.get_preset(preset_id)
    if preset:
        await preset_menu_display(message, preset)


@dp.callback_query(lambda c: c.data.startswith("edit_text_"))
async def edit_text(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_id=preset_id)
    await query.message.edit_text("📝 **Введите новый текст сообщения:**")
    await state.set_state(PresetEdit.waiting_for_new_text)


@dp.message(PresetEdit.waiting_for_new_text)
async def process_new_text(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    preset_id = data.get('edit_preset_id') or data.get('edit_id')

    # Если это изменение типа контента
    if 'new_content_type' in data:
        new_type = data['new_content_type']
        db.update_preset_content_type(preset_id, new_type)
        db.update_preset_text(preset_id, message.text)
        db.update_preset_media(preset_id, None)
        db.update_preset_forwarded_data(preset_id, None)
        db.update_preset_forward_from(preset_id, None)
        await state.clear()
        await message.answer(
            f"✅ **Пресет обновлен!**\n\n"
            f"Тип контента: Текст\n"
            f"Текст: {message.text[:100]}..."
        )
    else:
        db.update_preset_text(preset_id, message.text)
        await state.clear()
        await message.answer("✅ **Текст обновлен!**")

    preset = db.get_preset(preset_id)
    if preset:
        await preset_menu_display(message, preset)


@dp.callback_query(lambda c: c.data.startswith("edit_media_"))
async def edit_media(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_id=preset_id)
    await query.message.edit_text("📎 **Отправьте новый медиа-файл:**")
    await state.set_state(PresetEdit.waiting_for_media)


@dp.message(PresetEdit.waiting_for_media)
async def process_new_media(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return

    data = await state.get_data()
    preset_id = data.get('edit_preset_id') or data.get('edit_id')

    if message.photo:
        file = message.photo[-1]
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}.jpg"
        media_type = 'photo'
    elif message.video:
        file = message.video
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}.mp4"
        media_type = 'video'
    elif message.document:
        file = message.document
        file_path = f"media/{datetime.now().timestamp()}_{file.file_unique_id}_{file.file_name}"
        media_type = 'document'
    else:
        await message.answer("❌ Отправьте фото, видео или документ")
        return

    os.makedirs("media", exist_ok=True)
    await bot.download(file, file_path)

    # Если это изменение типа контента
    if 'new_content_type' in data:
        new_type = data['new_content_type']
        db.update_preset_content_type(preset_id, new_type)
        db.update_preset_media(preset_id, file_path)
        db.update_preset_text(preset_id, message.caption or "")
        db.update_preset_forwarded_data(preset_id, None)
        db.update_preset_forward_from(preset_id, None)
        await state.clear()
        await message.answer(
            f"✅ **Пресет обновлен!**\n\n"
            f"Тип контента: {media_type}\n"
            f"Медиа сохранено"
        )
    else:
        db.update_preset_media(preset_id, file_path)
        if message.caption:
            db.update_preset_text(preset_id, message.caption)
        await state.clear()
        await message.answer("✅ **Медиа обновлено!**")

    preset = db.get_preset(preset_id)
    if preset:
        await preset_menu_display(message, preset)


@dp.callback_query(lambda c: c.data.startswith("edit_delay_"))
async def edit_delay(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_id=preset_id)
    await query.message.edit_text("⏱ **Введите новую задержку (в секундах):**")
    await state.set_state(PresetEdit.waiting_for_new_delay)


@dp.message(PresetEdit.waiting_for_new_delay)
async def process_new_delay(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return
    try:
        delay = int(message.text)
        data = await state.get_data()
        db.update_preset_delay(data['edit_id'], delay)
        await state.clear()
        preset = db.get_preset(data['edit_id'])
        if preset:
            await preset_menu_display(message, preset)
    except ValueError:
        await message.answer("❌ Введите число")


@dp.callback_query(lambda c: c.data.startswith("edit_duration_"))
async def edit_duration(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    await state.update_data(edit_id=preset_id)
    await query.message.edit_text("⏳ **Введите новую длительность (в минутах):**")
    await state.set_state(PresetEdit.waiting_for_new_duration)


@dp.message(PresetEdit.waiting_for_new_duration)
async def process_new_duration(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return
    try:
        duration = int(message.text)
        data = await state.get_data()
        db.update_preset_duration(data['edit_id'], duration)
        await state.clear()
        preset = db.get_preset(data['edit_id'])
        if preset:
            await preset_menu_display(message, preset)
    except ValueError:
        await message.answer("❌ Введите число")


# ==================== УПРАВЛЕНИЕ ЧАТАМИ ====================
@dp.callback_query(lambda c: c.data.startswith("view_chats_"))
async def view_chats(query: CallbackQuery):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    chats = db.get_chats(preset_id)
    text = f"📋 Список чатов в пресете\n\nВсего чатов: {len(chats)}\n\n"
    kb = InlineKeyboardBuilder()
    if chats:
        for i, chat in enumerate(chats[:10]):
            # Безопасно получаем название чата
            chat_title = chat[3] if chat[3] else "Без названия"
            text += f"{i + 1}. {chat_title[:30]}...\n"
            kb.row(InlineKeyboardButton(text=f"❌ Удалить {i + 1}", callback_data=f"delchat_{chat[0]}_{preset_id}"))
        if len(chats) > 10:
            text += f"... и еще {len(chats) - 10} чатов\n"
    else:
        text += "Список чатов пуст.\n"
    kb.row(
        InlineKeyboardButton(text="➕ Добавить чат", callback_data=f"add_chat_menu_{preset_id}"),
        InlineKeyboardButton(text="🗑 Очистить все", callback_data=f"clear_chats_{preset_id}")
    )
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}"))
    await query.message.edit_text(text, parse_mode=None, reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("delchat_"))
async def delete_chat(query: CallbackQuery):
    await query.answer("✅ Чат удален")
    parts = query.data.split("_")
    chat_id = int(parts[1])
    preset_id = int(parts[2])
    db.delete_chat(chat_id)
    await view_chats(query)


@dp.callback_query(lambda c: c.data.startswith("clear_chats_") and not c.data.startswith("confirm_clear_"))
async def clear_chats_confirm(query: CallbackQuery):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Да", callback_data=f"confirm_clear_{preset_id}"),
        InlineKeyboardButton(text="❌ Нет", callback_data=f"view_chats_{preset_id}")
    )
    await query.message.edit_text("❓ **Очистить все чаты?**", parse_mode=None, reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("confirm_clear_"))
async def clear_chats(query: CallbackQuery):
    await query.answer("✅ Все чаты удалены")
    preset_id = int(query.data.split("_")[2])
    db.clear_chats(preset_id)
    await view_chats(query)


# ==================== ДОБАВЛЕНИЕ ЧАТА ====================
@dp.callback_query(lambda c: c.data.startswith("add_chat_menu_"))
async def add_chat_menu(query: CallbackQuery, state: FSMContext):
    await query.answer()
    preset_id = int(query.data.split("_")[3])
    await state.update_data(preset_id=preset_id)
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="🔤 По username", callback_data="add_by_username"),
        InlineKeyboardButton(text="📋 Из аккаунта", callback_data="add_from_account")
    )
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"view_chats_{preset_id}"))
    await query.message.edit_text("📥 **Выберите способ добавления чата:**", reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data == "add_by_username")
async def add_by_username(query: CallbackQuery, state: FSMContext):
    await query.answer()
    accounts = db.get_accounts()
    if not accounts:
        await query.message.edit_text("❌ Нет аккаунтов")
        return
    data = await state.get_data()
    preset_id = data['preset_id']
    kb = InlineKeyboardBuilder()
    for acc in accounts:
        kb.row(InlineKeyboardButton(text=f"📱 {acc[1]}", callback_data=f"select_acc_username_{acc[0]}"))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"add_chat_menu_{preset_id}"))
    await query.message.edit_text("📱 **Выберите аккаунт для поиска:**", reply_markup=kb.as_markup())
    await state.set_state(PresetEdit.waiting_for_account)


@dp.callback_query(lambda c: c.data.startswith("select_acc_username_"))
async def select_acc_username(query: CallbackQuery, state: FSMContext):
    await query.answer()
    account_id = int(query.data.split("_")[3])
    await state.update_data(account_id=account_id)
    await query.message.edit_text("🔤 **Введите username чата** (например @channel_name):")
    await state.set_state(PresetEdit.waiting_for_username)


@dp.message(PresetEdit.waiting_for_username)
async def process_username(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено", reply_markup=main_keyboard())
        return
    data = await state.get_data()
    preset_id = data['preset_id']
    account_id = data['account_id']
    username = message.text.strip()
    if not username.startswith('@'):
        username = '@' + username
    await message.answer("🔄 **Поиск чата...**")
    chat = await client_manager.resolve_username(account_id, username)
    if not chat:
        await message.answer("❌ **Чат не найден** или нет доступа", reply_markup=main_keyboard())
        await state.clear()
        return
    if db.chat_exists(preset_id, chat['id']):
        await message.answer("⚠️ **Этот чат уже добавлен в пресет!**", reply_markup=main_keyboard())
        await state.clear()
        return
    db.add_chat(preset_id, chat['id'], chat['title'])
    await state.clear()
    await message.answer(f"✅ **Чат добавлен!**\n\nНазвание: {chat['title']}", reply_markup=main_keyboard())


@dp.callback_query(lambda c: c.data == "add_from_account")
async def add_from_account(query: CallbackQuery, state: FSMContext):
    await query.answer()
    data = await state.get_data()
    preset_id = data['preset_id']
    accounts = db.get_accounts()
    if not accounts:
        await query.message.edit_text("❌ Нет аккаунтов")
        return
    kb = InlineKeyboardBuilder()
    for acc in accounts:
        kb.row(InlineKeyboardButton(text=f"📱 {acc[1]}", callback_data=f"import_chats_{preset_id}_{acc[0]}"))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"add_chat_menu_{preset_id}"))
    await query.message.edit_text("📱 **Выберите аккаунт для импорта чатов:**", reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("import_chats_"))
async def import_chats(query: CallbackQuery):
    await query.answer("🔄 Импорт чатов...", show_alert=False)

    parts = query.data.split("_")
    preset_id = int(parts[2])
    account_id = int(parts[3])

    await query.message.edit_text("🔄 **Импорт чатов...**\n\nПожалуйста, подождите.")

    chats = await client_manager.parse_chats(account_id)

    if not chats:
        await query.message.edit_text(
            "❌ **Нет чатов**",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data=f"add_chat_menu_{preset_id}")]
            ])
        )
        return

    added = 0
    already_exists = 0

    existing_chats = db.get_chats(preset_id)
    existing_ids = {chat[2] for chat in existing_chats}

    for chat in chats:
        try:
            if chat['id'] in existing_ids:
                already_exists += 1
                continue
            if db.add_chat(preset_id, chat['id'], chat['title']):
                added += 1
                existing_ids.add(chat['id'])
        except Exception as e:
            logger.error(f"Ошибка: {e}")

    result_text = f"✅ **Импорт завершен!**\n\n"
    result_text += f"➕ Добавлено: {added}\n"
    result_text += f"⏭️ Уже существовали: {already_exists}\n"
    result_text += f"📊 Всего чатов в аккаунте: {len(chats)}"

    await query.message.edit_text(
        result_text,
        parse_mode=None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К списку чатов", callback_data=f"view_chats_{preset_id}")]
        ])
    )


# ==================== ИМПОРТ ПАПОК ====================
@dp.callback_query(lambda c: c.data.startswith("from_folder_"))
async def from_folder(query: CallbackQuery, state: FSMContext):
    await query.answer()

    preset_id = int(query.data.split("_")[2])
    await state.update_data(preset_id=preset_id)

    accounts = db.get_accounts()
    if not accounts:
        await query.message.edit_text("❌ Нет аккаунтов")
        return

    kb = InlineKeyboardBuilder()
    for acc in accounts:
        kb.row(InlineKeyboardButton(
            text=f"📱 {acc[1]}",
            callback_data=f"select_folder_{acc[0]}"
        ))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}"))

    await query.message.edit_text(
        "📱 **Выберите аккаунт для просмотра папок:**",
        reply_markup=kb.as_markup()
    )


@dp.callback_query(lambda c: c.data.startswith("select_folder_"))
async def select_folder(query: CallbackQuery, state: FSMContext):
    await query.answer()

    account_id = int(query.data.split("_")[2])
    data = await state.get_data()
    preset_id = data['preset_id']

    await query.message.edit_text("🔄 **Загрузка папок...**")

    folders = await client_manager.parse_folders(account_id)

    if not folders:
        await query.message.edit_text(
            "❌ **Нет папок с чатами**",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}")]
            ])
        )
        return

    kb = InlineKeyboardBuilder()
    for i, folder in enumerate(folders):
        if folder['chats']:
            kb.row(InlineKeyboardButton(
                text=f"📁 {folder['title']} ({len(folder['chats'])} чатов)",
                callback_data=f"import_folder_{preset_id}_{account_id}_{i}"
            ))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}"))

    await query.message.edit_text(
        f"📂 **Найдено папок: {len([f for f in folders if f['chats']])}**\n\n"
        "Выберите папку для импорта:",
        reply_markup=kb.as_markup()
    )


@dp.callback_query(lambda c: c.data.startswith("import_folder_"))
async def import_folder(query: CallbackQuery):
    await query.answer("🔄 Импорт чатов...", show_alert=False)

    parts = query.data.split("_")
    preset_id = int(parts[2])
    account_id = int(parts[3])
    folder_index = int(parts[4])

    await query.message.edit_text("🔄 **Импорт чатов из папки...**\n\nПожалуйста, подождите.")

    folders = await client_manager.parse_folders(account_id)

    if not folders or folder_index >= len(folders):
        await query.message.edit_text(
            "❌ **Папка не найдена**",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}")]
            ])
        )
        return

    folder = folders[folder_index]
    added = 0
    already_exists = 0

    existing_chats = db.get_chats(preset_id)
    existing_ids = {chat[2] for chat in existing_chats}

    for chat in folder['chats']:
        try:
            if chat['id'] in existing_ids:
                already_exists += 1
                continue
            if db.add_chat(preset_id, chat['id'], chat['title']):
                added += 1
                existing_ids.add(chat['id'])
        except Exception as e:
            logger.error(f"Ошибка при добавлении чата {chat.get('title', 'Unknown')}: {e}")

    result_text = f"📁 **Импорт из папки: {folder['title']}**\n\n"
    result_text += f"✅ **Добавлено:** {added}\n"
    result_text += f"⏭️ **Уже существовали:** {already_exists}\n"
    result_text += f"\n📊 **Всего чатов в папке:** {len(folder['chats'])}"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 К списку чатов", callback_data=f"view_chats_{preset_id}")],
        [InlineKeyboardButton(text="🔙 Назад в меню", callback_data=f"preset_menu_{preset_id}")]
    ])

    await query.message.edit_text(result_text, parse_mode=None, reply_markup=kb)


# ==================== ЗАПУСК РАССЫЛКИ ====================
@dp.callback_query(lambda c: c.data.startswith("run_preset_"))
async def run_preset(query: CallbackQuery):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    chats = db.get_chats(preset_id)
    if not chats:
        await query.answer("❌ Нет чатов в пресете!", show_alert=True)
        return
    accounts = db.get_accounts()
    if not accounts:
        await query.answer("❌ Нет аккаунтов!", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    for acc in accounts:
        is_active = broadcast_manager.is_active(preset_id, acc[0])
        status_icon = "🟢" if is_active else "⚪"
        kb.row(
            InlineKeyboardButton(text=f"{status_icon} {acc[1]}", callback_data=f"start_broadcast_{preset_id}_{acc[0]}"))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}"))
    await query.message.edit_text(
        "👤 **Выберите аккаунт для запуска рассылки:**\n\n🟢 - активен\n⚪ - не запущен\n\nКаждый аккаунт работает независимо!",
        reply_markup=kb.as_markup()
    )


@dp.callback_query(lambda c: c.data.startswith("start_broadcast_"))
async def start_broadcast(query: CallbackQuery):
    parts = query.data.split("_")
    preset_id = int(parts[2])
    account_id = int(parts[3])
    if broadcast_manager.is_active(preset_id, account_id):
        await query.answer("❌ На этом аккаунте уже запущена рассылка!", show_alert=True)
        return
    chats = db.get_chats(preset_id)
    if not chats:
        await query.answer("❌ Нет чатов в пресете!", show_alert=True)
        return
    await query.answer(f"🚀 Запуск рассылки...", show_alert=False)
    asyncio.create_task(client_manager.run_broadcast(preset_id, account_id))
    accounts = db.get_accounts()
    kb = InlineKeyboardBuilder()
    for acc in accounts:
        is_active = broadcast_manager.is_active(preset_id, acc[0])
        status_icon = "🟢" if is_active else "⚪"
        kb.row(
            InlineKeyboardButton(text=f"{status_icon} {acc[1]}", callback_data=f"start_broadcast_{preset_id}_{acc[0]}"))
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=f"preset_menu_{preset_id}"))
    await query.message.edit_text(
        "👤 **Выберите аккаунт для запуска рассылки:**\n\n🟢 - активен\n⚪ - не запущен\n\n✅ Рассылка запущена!",
        reply_markup=kb.as_markup()
    )


# ==================== АКТИВНЫЕ РАССЫЛКИ ====================
@dp.message(F.text == "🚀 Активные рассылки")
async def active_broadcasts(message: Message):
    active = broadcast_manager.get_all_active()
    if not active:
        await message.answer("📭 **Нет активных рассылок**")
        return

    text = "🚀 **Активные рассылки:**\n\n"
    kb = InlineKeyboardBuilder()

    for preset_id, account_id, data in active:
        preset = db.get_preset(preset_id)
        account = db.get_account(account_id)
        if preset and account:
            progress = data['sent'] / data['total'] * 100 if data['total'] > 0 else 0
            status_text = ""

            # Вычисляем оставшееся время
            time_text = ""
            if data.get('duration_minutes'):
                elapsed = time.time() - data['start_time']
                remaining_seconds = (data['duration_minutes'] * 60) - elapsed
                if remaining_seconds > 0:
                    remaining_minutes = int(remaining_seconds // 60)
                    remaining_sec = int(remaining_seconds % 60)
                    time_text = f" | ⏳ Осталось: {remaining_minutes}м {remaining_sec}с"
                else:
                    time_text = " | ⏰ Время вышло"

            # Показываем статус flood wait
            if data.get('status') == 'flood_wait':
                wait_until = data.get('flood_wait_until', 0)
                wait_left = int(wait_until - time.time())
                if wait_left > 0:
                    status_text = f" ⏳ **FloodWait: {wait_left} сек**"

            text += f"📁 **{preset[1]}**\n"
            text += f"👤 Аккаунт: {account[1]}{status_text}\n"
            text += f"📊 Прогресс: {data['sent']}/{data['total']} ({progress:.1f}%){time_text}\n"
            text += f"❌ Ошибок: {data['errors']}\n"
            text += f"🔄 Циклов: {data['loop_count']}\n"

            # Показываем текущую позицию
            if data.get('current_index', 0) > 0:
                text += f"📍 Текущий чат: {data['current_index'] + 1}/{data['total']}\n"

            text += "\n"

            kb.row(InlineKeyboardButton(
                text=f"⏹ Остановить {preset[1]} ({account[1]})",
                callback_data=f"stop_broadcast_{preset_id}_{account_id}"
            ))

    await message.answer(text, parse_mode=None, reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("stop_broadcast_"))
async def stop_broadcast(query: CallbackQuery):
    parts = query.data.split("_")
    preset_id = int(parts[2])
    account_id = int(parts[3])
    if broadcast_manager.is_active(preset_id, account_id):
        broadcast_manager.stop(preset_id, account_id)
        await query.answer(f"⏹ Рассылка остановлена", show_alert=True)
    else:
        await query.answer("❌ Рассылка не найдена", show_alert=True)
    await active_broadcasts(query.message)


# ==================== УДАЛЕНИЕ ПРЕСЕТА ====================
@dp.callback_query(lambda c: c.data.startswith("delete_preset_"))
async def delete_preset_confirm(query: CallbackQuery):
    await query.answer()
    preset_id = int(query.data.split("_")[2])
    if any(broadcast_manager.is_active(preset_id, acc[0]) for acc in db.get_accounts()):
        await query.answer("❌ Сначала остановите рассылку!", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Да", callback_data=f"confirm_delete_{preset_id}"),
        InlineKeyboardButton(text="❌ Нет", callback_data=f"preset_menu_{preset_id}")
    )
    await query.message.edit_text("❓ **Удалить пресет?**\n\nВсе чаты будут удалены.", parse_mode=None,
                                  reply_markup=kb.as_markup())


@dp.callback_query(lambda c: c.data.startswith("confirm_delete_"))
async def delete_preset(query: CallbackQuery):
    await query.answer("✅ Пресет удален")
    preset_id = int(query.data.split("_")[2])
    db.delete_preset(preset_id)
    await list_presets(query.message)


# ==================== СТАТУС ====================
@dp.message(F.text == "📊 Статус")
async def status(message: Message):
    active = broadcast_manager.get_all_active()
    if active:
        text = "📊 **Активные рассылки:**\n\n"
        for preset_id, account_id, data in active:
            preset = db.get_preset(preset_id)
            if preset:
                progress = data['sent'] / data['total'] * 100 if data['total'] > 0 else 0

                # Вычисляем оставшееся время
                time_text = ""
                if data.get('duration_minutes'):
                    elapsed = time.time() - data['start_time']
                    remaining_seconds = (data['duration_minutes'] * 60) - elapsed
                    if remaining_seconds > 0:
                        remaining_minutes = int(remaining_seconds // 60)
                        remaining_sec = int(remaining_seconds % 60)
                        time_text = f" | Осталось: {remaining_minutes}м {remaining_sec}с"

                text += f"📁 {preset[1]} (акк {account_id}): {data['sent']}/{data['total']} ({progress:.1f}%){time_text} "
                text += f"🔄 {data['loop_count']} циклов\n"
    else:
        text = "📊 **Нет активных рассылок**"
    await message.answer(text, parse_mode=None)


# ==================== СТАТИСТИКА ====================
@dp.message(F.text == "📈 Статистика")
async def statistics(message: Message):
    accounts = db.get_accounts()
    presets = db.get_presets()
    total_chats = sum(len(db.get_chats(p[0])) for p in presets)
    text = f"📈 **Общая статистика**\n\n👤 Аккаунтов: {len(accounts)}\n📦 Пресетов: {len(presets)}\n💬 Всего чатов: {total_chats}\n"
    await message.answer(text, parse_mode=None)


# ==================== ОТМЕНА ====================
@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено", reply_markup=main_keyboard())


# ==================== ВОЗВРАТ К ПРЕСЕТАМ ====================
@dp.callback_query(lambda c: c.data == "back_to_presets")
async def back_to_presets(query: CallbackQuery):
    await query.answer()
    await list_presets(query.message)


# ==================== НЕИЗВЕСТНОЕ ====================
@dp.message()
async def unknown(message: Message):
    await message.answer("❓ Используйте меню", reply_markup=main_keyboard())


# ==================== ЗАПУСК ====================
async def main():
    print("🚀 Запуск бота...")
    os.makedirs("sessions", exist_ok=True)
    os.makedirs("media", exist_ok=True)

    dp.message.middleware(AuthMiddleware())
    dp.callback_query.middleware(AuthMiddleware())

    print("✅ Бот работает!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("❌ Бот остановлен")
    except Exception as e:
        print(f"❌ Ошибка: {e}")