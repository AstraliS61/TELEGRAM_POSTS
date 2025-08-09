import os
import random
import requests
import json
import datetime
import asyncio
import threading
import logging
import csv
from collections import defaultdict
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CallbackContext,
    CallbackQueryHandler,
    MessageHandler,
    filters
)
from dotenv import load_dotenv
from enum import Enum
from flask import Flask, request, jsonify

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Загрузка переменных окружения
load_dotenv()

# Настройки ProTalk
PRO_TALK_BASE_URL = os.getenv("PRO_TALK_BASE_URL", "https://ai.pro-talk.ru/v1")
PRO_TALK_API_KEY = os.getenv("PRO_TALK_API_KEY")

class PostStatus(Enum):
    PENDING = 1
    APPROVED = 2
    REJECTED = 3

class AstroTelegramAssistant:
    def __init__(self):
        # Конфигурация
        self.telegram_token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.admin_chat_id = os.getenv("ADMIN_CHAT_ID")
        self.channel_id = os.getenv("TELEGRAM_CHANNEL_ID")
        self.api_secret = os.getenv("API_SECRET")
        self.post_storage = "posts.json"
        self.analytics_file = "analytics.csv"
        
        # Расписание публикации
        self.schedule = {
            "morning": datetime.time(9, 0),
            "evening": datetime.time(18, 0)
        }
        
        # Инициализация бота
        self.app = Application.builder().token(self.telegram_token).build()
        
        # Загрузка постов
        self.threads_posts = self.load_posts()
        
        # Инициализация аналитики
        self.analytics = self.load_analytics()

        # Создаем файл аналитики если нужно
        if not os.path.exists(self.analytics_file):
            with open(self.analytics_file, "w", encoding="utf-8") as f:
                f.write("timestamp,post_id,event\n")
        
        # Регистрация обработчиков
        self.app.add_handler(CallbackQueryHandler(self.button_handler))
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_text_message))
        self.app.add_handler(MessageHandler(filters.PHOTO, self.handle_photo))
        
        # Настройка планировщика
        self.setup_scheduler()
        
        # Список задач
        self.pending_tasks = []

    def setup_scheduler(self):
        job_queue = self.app.job_queue
        job_queue.run_daily(self.post_to_channel, self.schedule["morning"])
        job_queue.run_daily(self.post_to_channel, self.schedule["evening"])
        job_queue.run_daily(self.send_analytics_report, time=datetime.time(10, 0))
        
        # Запускаем обработчик задач при старте
        job_queue.run_once(self.process_pending_tasks, when=0)

    # =====================
    # ОБРАБОТКА ПОСТОВ
    # =====================
    
    def load_posts(self) -> list:
        try:
            if not os.path.exists(self.post_storage):
                return []
                
            with open(self.post_storage, "r", encoding='utf-8') as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return []
        except Exception as e:
            logger.error(f"Ошибка загрузки постов: {str(e)}")
            return []
    
    def save_posts(self):
        with open(self.post_storage, "w", encoding='utf-8') as f:
            json.dump(self.threads_posts, f, indent=2, ensure_ascii=False)
    
    async def add_threads_post(self, content: str):
         """Добавление и обработка нового поста"""
         # Начало отсчета времени
         start_time = datetime.datetime.now()
         post_id = len(self.threads_posts) + 1
         logger.info(f"🚀 Начало обработки поста #{post_id}")
    
         try:
             # Генерация вариантов поста
             telegram_variants = await self.generate_telegram_post(content)
        
             new_post = {
                 "id": post_id,
                 "content": content,
                 "status": PostStatus.PENDING.name,
                 "telegram_variants": telegram_variants,
                 "selected_variant": None,
                 "image_url": None,
                 "created_at": datetime.datetime.now().isoformat(),
                 "variant_types": []
             }
        
             self.threads_posts.append(new_post)
             self.save_posts()
        
             # Отправка на модерацию
             await self.send_to_moderation(new_post)
        
         except Exception as e:
             logger.error(f"⛔ Ошибка обработки поста #{post_id}: {str(e)}")
        
         finally:
             # Расчет и логирование времени выполнения
             end_time = datetime.datetime.now()
             duration = (end_time - start_time).total_seconds()
             logger.info(f"✅ Пост #{post_id} обработан за {duration:.2f} секунд")
    
    # =====================
    # ГЕНЕРАЦИЯ КОНТЕНТА (ОБНОВЛЕННЫЙ ПРОМПТ)
    # =====================
    
    async def generate_telegram_post(self, threads_content: str) -> list:
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # Упрощенный и более четкий промпт
                prompt = f"""
                СОЗДАЙ 3 УНИКАЛЬНЫХ ПОСТА ДЛЯ ТЕЛЕГРАМ-КАНАЛА ПО АСТРОЛОГИИ
                Исходный контент: "{threads_content}"

                ТРЕБОВАНИЯ К ПОСТАМ:
                1. 🔥 Диалог двух подруг:
                   - Одна описывает проблему ("У меня ничего не получается!")
                   - Вторая дает астрологическое объяснение и решение
                   - Завершение: "@ASTROARD_bot поможет разобраться!"

                2. ❓ Провокационный вопрос:
                   - Начни с жесткого вопроса ("Знаешь почему тебе не везет?")
                   - Дай шокирующее астрологическое объяснение
                   - Конкретный совет из 1-2 действий
                   - Завершение: "@ASTROARD_bot взломает твою судьбу!"

                3. ✅ Решение проблемы:
                   - Конкретная боль в первых словах ("Устал от финансовых провалов?")
                   - Практические шаги по астрологии (2-3 пункта)
                   - Завершение: "@ASTROARD_bot - твой персональный астрокоуч!"

                ОБЩИЕ ПРАВИЛА:
                - Только разговорный язык (яканье, сленг)
                - 3-5 релевантных эмодзи в каждом посте
                - Длина 400-600 знаков
                - Никаких общих фраз!
                - Избегать: "Меркурий в ретрограде", "гармония", "нейтральный день"
                """

                response = requests.post(
                    f"{PRO_TALK_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {PRO_TALK_API_KEY}"},
                    json={
                        "model": "gpt-4o-mini",
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 1.1,
                        "max_tokens": 1800
                    },
                    timeout=120
                )
            
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"].strip()
            
                # Логируем ответ для отладки
                logger.info(f"Ответ от нейросети:\n{content}")
            
                # Улучшенное извлечение вариантов
                variants = []
                current_variant = ""
            
                # Разделители вариантов
                delimiters = [
                    "1. 🔥 Диалог двух подруг",
                    "2. ❓ Провокационный вопрос",
                    "3. ✅ Решение проблемы"
                ]
            
                # Обработка каждой строки ответа
                for line in content.split('\n'):
                    # Проверяем начало нового варианта
                    if any(delim in line for delim in delimiters):
                        if current_variant:
                            variants.append(current_variant.strip())
                        current_variant = line + "\n"
                    else:
                        current_variant += line + "\n"
            
                # Добавляем последний вариант
                if current_variant:
                    variants.append(current_variant.strip())
            
                # Фильтрация пустых вариантов
                valid_variants = [v for v in variants if len(v) > 100]
            
                # Если вариантов меньше 3, пробуем разделить по другим признакам
                if len(valid_variants) < 3:
                    parts = content.split("\n\n")
                    valid_variants = [p.strip() for p in parts if len(p.strip()) > 100][:3]
            
                # Если все еще недостаточно - возвращаем как есть
                if not valid_variants:
                    valid_variants = [content]
            
                return valid_variants[:3]
        
            except requests.exceptions.Timeout:
                logger.warning(f"Таймаут генерации (попытка {attempt+1}/{max_retries})")
                if attempt < max_retries - 1:
                    await asyncio.sleep(5)
                continue
            
            except Exception as e:
                logger.error(f"Ошибка генерации: {str(e)}")
                if attempt == max_retries - 1:
                    return ["⚠️ Нейросеть не ответила, попробуйте позже"]
    
        return ["⚠️ Проверьте подключение к нейросети"]

    # =====================
    # МОДЕРАЦИЯ (ИСПРАВЛЕННАЯ)
    # =====================
    
    async def send_to_moderation(self, post: dict):
        # Сначала отправляем сообщение с инструкцией
        await self.app.bot.send_message(
            chat_id=self.admin_chat_id,
            text=f"✨ Пост #{post['id']} - выбери вариант:"
        )
        
        # Отправляем каждый вариант отдельным сообщением
        for i, variant in enumerate(post['telegram_variants']):
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ Выбрать этот вариант", callback_data=f"select_{post['id']}_{i}"),
                ],
                [
                    InlineKeyboardButton("🖼 Добавить изображение", callback_data=f"image_{post['id']}"),
                    InlineKeyboardButton("✏️ Свой текст", callback_data=f"custom_{post['id']}")
                ]
            ])
            
            # Форматируем текст для лучшей читаемости
            formatted_text = f"🔹 <b>Вариант {i+1}</b>:\n\n{variant}"
            
            try:
                # Пытаемся отправить с разметкой HTML
                await self.app.bot.send_message(
                    chat_id=self.admin_chat_id,
                    text=formatted_text,
                    parse_mode="HTML",
                    reply_markup=keyboard
                )
            except:
                # Если не получается, отправляем без разметки
                await self.app.bot.send_message(
                    chat_id=self.admin_chat_id,
                    text=f"🔹 Вариант {i+1}:\n\n{variant}",
                    reply_markup=keyboard
                )

    # =====================
    # ОБРАБОТКА ДЕЙСТВИЙ
    # =====================
    
    async def button_handler(self, update: Update, context: CallbackContext):
        query = update.callback_query
        await query.answer()
        
        data = query.data
        parts = data.split('_')
        action = parts[0]
        post_id = int(parts[1])
        
        post = next((p for p in self.threads_posts if p["id"] == post_id), None)
        if not post:
            await query.edit_message_text("⚠️ Пост не найден")
            return
        
        # Выбор варианта
        if action == "select":
            variant_index = int(parts[2])
            post["selected_variant"] = variant_index
            post["status"] = PostStatus.APPROVED.name
            self.save_posts()
            
            # Запись в аналитику
            variant_type = post["variant_types"][variant_index] if variant_index < len(post["variant_types"]) else -1
            self.log_analytics_event(post_id, "variant_selected", variant_type)
            
            await query.edit_message_text(f"✅ Выбран вариант {variant_index+1} для поста #{post_id}")
        
        # Запрос на добавление изображения
        elif action == "image":
            context.user_data["adding_image_to"] = post_id
            await query.edit_message_text(f"🖼 Отправьте изображение для поста #{post_id}")
        
        # Редактирование текста
        elif action == "custom":
            context.user_data["editing_post"] = post_id
            await query.edit_message_text(f"✏️ Отправьте свой текст для поста #{post_id}")

    async def handle_text_message(self, update: Update, context: CallbackContext):
        if "editing_post" in context.user_data:
            post_id = context.user_data["editing_post"]
            new_text = update.message.text
            
            post = next((p for p in self.threads_posts if p["id"] == post_id), None)
            if post:
                post["telegram_variants"] = [new_text]
                post["selected_variant"] = 0
                post["status"] = PostStatus.APPROVED.name
                post["variant_types"] = [-1]  # Пользовательский тип
                self.save_posts()
                
                # Запись в аналитику
                self.log_analytics_event(post_id, "custom_text")
                
                await update.message.reply_text(f"✅ Текст поста #{post_id} обновлен")
                del context.user_data["editing_post"]
    
    async def handle_photo(self, update: Update, context: CallbackContext):
        if "adding_image_to" in context.user_data:
            post_id = context.user_data["adding_image_to"]
            photo = update.message.photo[-1]  # Берем самое качественное изображение
            file = await photo.get_file()
            
            post = next((p for p in self.threads_posts if p["id"] == post_id), None)
            if post:
                post["image_url"] = file.file_path  # Сохраняем file_id
                self.save_posts()
                
                # Запись в аналитику
                self.log_analytics_event(post_id, "image_added")
                
                await update.message.reply_text(f"✅ Изображение добавлено к посту #{post_id}")
            
            del context.user_data["adding_image_to"]

    # =====================
    # ПУБЛИКАЦИЯ И АНАЛИТИКА
    # =====================
    
    async def post_to_channel(self, context: CallbackContext):
        try:
            approved_posts = [p for p in self.threads_posts 
                             if p.get("status") == PostStatus.APPROVED.name
                             and p.get("selected_variant") is not None]
            
            if not approved_posts:
                return
            
            # Берем случайный пост
            post = random.choice(approved_posts)
            text = post['telegram_variants'][post['selected_variant']]
            
            # Публикация
            if post.get("image_url"):
                await context.bot.send_photo(
                    chat_id=self.channel_id,
                    photo=post["image_url"],
                    caption=text,
                    parse_mode="Markdown"
                )
            else:
                await context.bot.send_message(
                    chat_id=self.channel_id,
                    text=text,
                    parse_mode="Markdown"
                )
            
            # Логируем публикацию
            self.log_analytics_event(post["id"], "published")
            
            # Удаляем опубликованный пост
            self.threads_posts.remove(post)
            self.save_posts()
            
        except Exception as e:
            logger.error(f"Ошибка публикации: {str(e)}")
            self.log_analytics_event(post["id"], "publish_error")

    # =====================
    # СИСТЕМА АНАЛИТИКИ
    # =====================
    
    def load_analytics(self) -> list:
        if not os.path.exists(self.analytics_file):
            return []
            
        try:
            with open(self.analytics_file, "r", encoding='utf-8') as f:
                reader = csv.DictReader(f)
                return list(reader)
        except Exception as e:
            logger.error(f"Ошибка загрузки аналитики: {str(e)}")
            return []
    
    def save_analytics(self):
        if not self.analytics:
            return
            
        with open(self.analytics_file, "w", encoding='utf-8', newline='') as f:
            fieldnames = self.analytics[0].keys()
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.analytics)
    
    def log_analytics_event(self, post_id: int, event_type: str):
        """Упрощенное логирование"""
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        with open(self.analytics_file, "a", encoding="utf-8") as f:
            f.write(f"{now},{post_id},{event_type}\n")

    async def send_analytics_report(self, context: CallbackContext):
        """Еженедельный отчет"""
        try:
            if not os.path.exists(self.analytics_file):
                return
                
            # Анализ данных
            with open(self.analytics_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
            
            if len(lines) < 2:  # Заголовок + как минимум 1 запись
                return
                
            # Статистика за последние 7 дней
            event_counts = {"published": 0, "variant_selected": 0}
            for line in lines[1:]:  # Пропускаем заголовок
                parts = line.strip().split(",")
                if len(parts) < 3:
                    continue
                event = parts[2]
                if event in event_counts:
                    event_counts[event] += 1
            
            # Формируем отчет
            report = (
                "📊 НЕДЕЛЬНАЯ СТАТИСТИКА:\n"
                f"• Опубликовано постов: {event_counts['published']}\n"
                f"• Выбрано вариантов: {event_counts['variant_selected']}\n"
                f"• Всего событий: {len(lines)-1}\n\n"
                "💡 Совет: Добавьте больше диалоговых постов"
            )
            
            await context.bot.send_message(
                chat_id=self.admin_chat_id,
                text=report
            )
            
        except Exception as e:
            logger.error(f"Ошибка отчета: {str(e)}")

    # =====================
    # ОБРАБОТКА ОЧЕРЕДИ ЗАДАЧ
    # =====================
    
    async def process_pending_tasks(self, context: CallbackContext):
        logger.info("Обработчик задач запущен")
        while self.pending_tasks:
            content = self.pending_tasks.pop(0)
            try:
                await self.add_threads_post(content)
                logger.info(f"Обработан пост: {content[:50]}...")
            except Exception as e:
                logger.error(f"Критическая ошибка: {str(e)}")
                # Уведомление админу об ошибке
                try:
                    await self.app.bot.send_message(
                        chat_id=self.admin_chat_id,
                        text=f"🚨 Ошибка обработки поста: {str(e)}"
                    )
                except:
                    pass

    # =====================
    # API ДЛЯ THREADS-БОТА
    # =====================
    
    def receive_threads_post(self, content: str, secret: str):
        """Добавление задачи в очередь"""
        if secret != self.api_secret:
            return {"status": "error"}
        
        # Просто добавляем в список ожидающих задач
        self.pending_tasks.append(content)
        
        # Запускаем обработчик задач
        self.app.job_queue.run_once(self.process_pending_tasks, when=0)
        
        return {"status": "success"}

    # =====================
    # ЗАПУСК СИСТЕМЫ
    # =====================
    
    def run(self):
        """Основной запуск"""
        logger.info("✨ Астробот запущен и готов к работе!")
        self.app.run_polling()

# Веб-сервер для API
def create_flask_app(assistant):
    flask_app = Flask(__name__)
    
    @flask_app.route('/add_post', methods=['POST'])
    def add_post():
        data = request.json
        response = assistant.receive_threads_post(
            content=data.get('content'),
            secret=data.get('secret')
        )
        return jsonify(response)
    
    return flask_app

if __name__ == "__main__":
    assistant = AstroTelegramAssistant()
    
    # Запуск Flask в отдельном потоке
    flask_app = create_flask_app(assistant)
    threading.Thread(
        target=lambda: flask_app.run(
            port=5000,
            use_reloader=False,
            debug=False,
            threaded=True
        ),
        daemon=True
    ).start()
    
    # Запуск Telegram-бота
    assistant.run()