# dreaming-bot

Telegram-бот, который следит за YouTube-каналами, создаёт черновики видео и после одобрения
в Telegram добавляет их на сайт DreamingEnglish (таблицы `"Video"` и `"VideoTranscript"` в
прод-БД).

- Один процесс: python-telegram-bot (long polling) + JobQueue для синка по расписанию.
- Запускается на домашнем ПК как systemd user service: с домашнего IP YouTube отдаёт субтитры
  (с облачных IP блокирует).
- Две БД в Neon: своя `dreaming_bot` (каналы, черновики) и прод сайта (только `SELECT, INSERT`
  на две таблицы, схема прода не меняется).

## Как это работает

1. `/addchannel` — канал сохраняется с его uploads-плейлистом.
2. Синк (каждые `SYNC_INTERVAL_HOURS`, при старте — сразу, если последний синк просрочен; или
   `/sync`): последние 50 видео канала → минус уже известные боту и уже есть на сайте →
   `videos.list` → фильтр (трансляции, < 60 с, > `MAX_DURATION_SECONDS`; при первом синке канала
   не больше 20 видео) → английские субтитры (ручные, иначе автоматические, до 50 000 символов) →
   черновик.
3. Черновик приходит фото с кнопками: уровень, ✅ Approve, ❌ Reject, 📄 транскрипция файлом,
   🔄 повторно скачать субтитры. Уровень угадывается по названию (`super beginner`/`A0`/`pre-A1`,
   `beginner`/`elementary`/`A1`/`A2`, `intermediate`/`B1`/`B2`, `advanced`/`C1`/`C2`), иначе берётся
   уровень канала по умолчанию.
4. Approve: в одной прод-транзакции `INSERT "Video"` + `"VideoTranscript"` (id — cuid2, url вида
   `https://www.youtube.com/watch?v=<id>`), затем черновик помечается `APPROVED`. Перед вставкой бот
   проверяет, нет ли уже этого видео в проде, поэтому повторный Approve дубль не создаёт.
5. Нет субтитров — ответьте (reply) на сообщение черновика текстом или файлом `.txt`.

### Субтитры и блокировка IP

Каждая транскрипция — ~3 запроса к youtube.com, и при частых запросах YouTube временно блокирует
IP (`IpBlocked`, обычно от минут до нескольких часов). Поэтому:

- между запросами субтитров случайная пауза 10–20 с (`TRANSCRIPT_PAUSE_MIN_SECONDS` /
  `TRANSCRIPT_PAUSE_MAX_SECONDS`), общая для синка, `/add` и кнопки 🔄. 50 новых видео — это
  ~10–15 минут синка; черновики приходят по мере готовности, сводка — в конце. 🔄 и `/add`
  работают в фоне, результат приходит сообщением;
- после первой блокировки синк больше не запрашивает субтитры до конца — черновики создаются с
  ❌, в сводке синка есть предупреждение;
- каждый синк начинается с повтора до 5 черновиков с ❌ (сначала те, что дольше не проверялись) и
  обновляет их сообщения, а уже потом берёт новые видео;
- кнопка 🔄 во время блокировки отвечает «попробуйте через час».

Если блокировки повторяются, можно указать прокси для субтитров в `TRANSCRIPT_PROXY_URL`
(датацентровые прокси YouTube обычно блокирует сразу).

Бот отвечает только в чате `ADMIN_CHAT_ID`, всё остальное молча игнорирует.

### Команды

| Команда | Что делает |
| --- | --- |
| `/channels` | список каналов; кнопки: вкл/выкл, уровень по умолчанию (по кругу), удалить |
| `/addchannel <url \| @handle \| UC id>` | добавить канал |
| `/add <ссылка на видео>` | одно видео вручную → обычный черновик |
| `/pending` | переотправить все черновики |
| `/sync` | синк сейчас (не запускается параллельно с идущим) |
| `/start`, `/help` | справка |

## Настройка

### 1. Telegram-бот

1. Напишите [@BotFather](https://t.me/BotFather) → `/newbot` → получите токен → `BOT_TOKEN`.
2. Свой chat id: напишите боту [@userinfobot](https://t.me/userinfobot) (поле `Id`), или напишите
   своему боту что-нибудь и откройте `https://api.telegram.org/bot<TOKEN>/getUpdates` —
   `message.chat.id`. Это `ADMIN_CHAT_ID`.
3. Рекомендуется включить 2FA (облачный пароль) в Telegram: кто получит доступ к аккаунту, сможет
   публиковать видео на сайт.

### 2. Neon

Бот-БД (в консоли Neon или через SQL от владельца проекта):

```sql
CREATE DATABASE dreaming_bot;
```

Её pooled connection string (хост с `-pooler`) → `BOT_DATABASE_URL`. Таблицы бот создаёт сам
при старте (`migrations/*.sql`, учёт в таблице `schema_version`).

Роль для прод-БД сайта (выполнить в прод-базе от владельца):

```sql
CREATE ROLE bot LOGIN PASSWORD '...';
GRANT USAGE ON SCHEMA public TO bot;
GRANT SELECT, INSERT ON "Video", "VideoTranscript" TO bot;
```

Pooled connection string прод-базы с пользователем `bot` → `PROD_DATABASE_URL`.

Neon засыпает после простоя — бот держит пул без постоянных соединений, проверяет соединение
перед использованием и повторяет запрос при обрыве.

### 3. YouTube Data API key

Google Cloud Console → новый проект → *APIs & Services* → включить **YouTube Data API v3** →
*Credentials* → *Create credentials → API key* → в *API restrictions* ограничить ключ только
YouTube Data API v3. → `YOUTUBE_API_KEY`.

Квота по умолчанию 10 000 единиц/сутки; синк одного канала стоит ~2 единицы.

### 4. Запуск

Нужен [uv](https://docs.astral.sh/uv/) (`sudo dnf install uv` или
`curl -LsSf https://astral.sh/uv/install.sh | sh`).

```bash
cp .env.example .env   # заполнить
uv sync
uv run python -m dreaming_bot
```

Переменные окружения:

| Переменная | Обязательна | По умолчанию |
| --- | --- | --- |
| `BOT_TOKEN` | да | |
| `ADMIN_CHAT_ID` | да | |
| `YOUTUBE_API_KEY` | да | |
| `BOT_DATABASE_URL` | да | |
| `PROD_DATABASE_URL` | да | |
| `SYNC_INTERVAL_HOURS` | нет | `48` |
| `MAX_DURATION_SECONDS` | нет | `7200` |
| `TRANSCRIPT_PAUSE_MIN_SECONDS` | нет | `10` |
| `TRANSCRIPT_PAUSE_MAX_SECONDS` | нет | `20` |
| `TRANSCRIPT_PROXY_URL` | нет | — (прокси только для субтитров) |

`.env` читается из корня репозитория; уже заданные переменные окружения имеют приоритет.

### 5. systemd user service

```bash
mkdir -p ~/.config/systemd/user
cp deploy/dreaming-bot.service ~/.config/systemd/user/
# при необходимости поправить WorkingDirectory и путь к uv (command -v uv)
systemctl --user daemon-reload
systemctl --user enable --now dreaming-bot
journalctl --user -u dreaming-bot -f      # логи
```

Чтобы бот запускался при загрузке ПК без входа в систему: `sudo loginctl enable-linger $USER`.

## Разработка

```bash
uv run pytest
uv run ruff check
uv run ruff format
```

Структура:

```
dreaming_bot/
  __main__.py      запуск: миграции, polling, job синка
  config.py        переменные окружения / .env
  bot_db.py        БД бота + раннер миграций
  prod_db.py       прод-БД: youtube id существующих видео, вставка Video + VideoTranscript
  db.py            пул соединений и ретраи для Neon
  youtube.py       YouTube Data API v3 (httpx)
  transcripts.py   субтитры (youtube-transcript-api 1.x, в отдельном потоке)
  levels.py        уровень по названию
  durations.py     ISO 8601 → секунды, форматирование
  youtube_ids.py   id видео из url, разбор url/@handle/UC id канала
  sync.py          синк каналов, /add, approve
  messages.py      подписи и клавиатуры
  services.py      общие объекты для хендлеров
  handlers/        candidates.py, channels.py, commands.py
migrations/        SQL-миграции БД бота
deploy/            systemd unit
```

Новая миграция — файл `migrations/NNN_name.sql`; применяется автоматически при старте.
