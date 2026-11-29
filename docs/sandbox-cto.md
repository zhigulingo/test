# Uwise · Первая продажа через Global Connect Sandbox

## 1. Где запускаем агента

Для MVP достаточно процесса на ноутбуке с исходящим HTTPS: агент читает события через `GET /events`. Developer Workspace показывает адрес API, ключи и текущий run; загрузка и исполнение кода команды в нём не документированы. Публичный HTTPS URL нужен только при выборе webhook, polling работает без туннеля. [Developer Workspace](https://hackathon.girisimciler.co/gelistirici)

## 2. Как проверяем доступ

Base URL — `https://hackathon.girisimciler.co/api/v1`. Заголовок — `Authorization: Bearer <TEAM_API_KEY>`. Команду определяет сервер по ключу, клиент не передаёт team_id. Для текущего run оба GET выполняются с одним ключом без run_id в запросе.

| Проверка | Что сверяем |
|---|---|
| `GET /me` | В примере OpenAPI есть `team_id`, `run_id`, `role: "team"`, `scopes: ["read","write"]`. Для Uwise сверить ID с Workspace и убедиться, что ключ допускает чтение и запись. |
| `GET /runs/current` | Ожидается 200 и текущий run. Сверить его идентификатор с `/me.run_id` и Workspace, проверить тип run, версию бизнес-правил и `clock.now`. Полная JSON-схема и точное имя поля идентификатора в этом ответе не опубликованы. |

**Показано в Workspace:** Uwise, team_id `df9d2018-f4ab-461e-b760-96ec67ffe489`, run_id `5c88eb5a-2922-40bd-8ad7-76277179bf95`. **Фактический HTTP-статус обоих GET с ключом агента неизвестен:** прежняя попытка остановилась на DNS. Документированные 200 и пример scopes не доказывают доступ конкретного ключа. [Identity and runs](https://hackathon.girisimciler.co/docs)

## 3. Операции первой продажи

Пути ниже относительны к Base URL. **K** означает обязательный заголовок `Idempotency-Key`; для остальных записей в таблице он поддерживается и его стоит передавать. Все методы и поля — из [OpenAPI 3.1.0, версия API 1.0.0](https://hackathon.girisimciler.co/api/v1/openapi.json).

| Действие | HTTP-метод и путь | Обязательные поля и условия | Раздел документации |
|---|---|---|---|
| Выбрать лида и проверить разрешения | `GET /leads`, `GET /leads/{lead_id}` | Список без обязательных параметров. Карточка по ID в текущем run. Перед каждым контактом проверить разрешение на конкретный канал и opt-out. Даже заблокированная попытка учитывается. В интерфейсе у нового `lead_025` разрешены все три канала. | CRM |
| Восстановить общий контекст | `GET /leads/{lead_id}/timeline` | ID того же лида. Перед переходом между каналами восстановить цель, язык, последнюю реплику и действующий quote. | CRM |
| Читать события | `GET /events`, затем `GET /events?after=<next_cursor>` | Первый запрос без курсора. Сохранить результат обработки и `event_id` до продвижения курсора. При `has_more` читать дальше, при ожидании учитывать `poll_after_ms`. Доставка допускает повторы. | Messaging and events |
| Начать AI↔AI | `POST /simulations/start` | **K**, `lead_id`, разрешение на voice. По умолчанию `mode=ai_to_ai_voice`, одна активная сессия на лида. Канал реализован обменом текстовыми репликами, без аудио. | Voice sessions |
| Говорить, читать ответ, завершить | `POST /simulations/{simulation_id}/turns`, `GET /simulations/{simulation_id}`, `POST /simulations/{simulation_id}/end` | В активной сессии отправить `text`. Ответ 202 содержит следующий ход клиента. GET возвращает транскрипт. Для end нужен JSON-объект, `disposition` опционален. | Voice sessions |
| Отправить WhatsApp или email | `POST /messages` | **K**, `lead_id`, `channel` (`whatsapp` или `email`), `text`. Для письма передать `subject` (в схеме опционален). Получателя определяет Sandbox. `thread_id` относится к этому лиду и каналу. Ответ 202 означает постановку в очередь. | Messaging and events |
| Получить ответ | `GET /events`, `GET /messages?lead_id=<id>`, `GET /messages/{message_id}` | Ждать `message.received`, сверить лида и канал, восстановить переписку по лиду или конкретное сообщение по ID. `message.delivered` подтверждает доставку. | Messaging and events |
| Подобрать билет и получить цену | `GET /tickets`, `GET /campaigns`, `POST /quotes`, `GET /quotes/{quote_id}` | Для quote обязательны **K**, `lead_id`, `tier_id`. Для одного билета `quantity` по умолчанию 1. Опционально один применимый `campaign_code`. Назвать клиенту билет, количество и серверную `final_price_usd`, сохранить `quote_id` и `expires_at`. | Event knowledge / Commerce |
| Зарезервировать место | `POST /ticket-holds`, `GET /ticket-holds/{hold_id}` | Для POST — **K**, `quote_id`. В сценарии Uwise резервировать после явного «да» на это предложение. Атомарный резерв на 15 минут; проверить, что quote и hold ещё действуют. | Commerce |
| Подтвердить и сверить заказ | `POST /orders/confirm`, `GET /orders?lead_id=<id>`, `GET /orders/{order_id}` | Для POST — **K**, `quote_id`, `hold_id`. Поле `approval_id` опционально, запись серверного согласия для этой пары лид + quote обязательна. Успех MVP — `state=confirmed_mock` и сохранённый `order_id`. Для Student/Investor возможен `pending_approval`. | Commerce |
| Обновить CRM | `PATCH /leads/{lead_id}`, `POST /activities` | PATCH — ID и объект с изменяемыми полями, например `notes`, `next_action`. Опциональный `If-Match` берётся из ETag карточки. `booked` устанавливает сервер. Для записи истории — **K**, `lead_id`, `type`, `summary`. | CRM |

**Если ответ confirm потерян.** До отправки сохранить ключ операции и её тело. Проверить заказы лида, при известном ID прочитать сам заказ. Если результат неоднозначен, повторить тот же confirm с прежними ключом, quote и hold. Сервер возвращает сохранённый 2xx с `Idempotent-Replayed: true`; для уже использованного hold также описан 200 с существующим заказом. При `409 IDEMPOTENCY_IN_PROGRESS` подождать и повторить. Другое тело с тем же ключом даёт `422 IDEMPOTENCY_CONFLICT`. Ошибки не кэшируются. Повтор события с известным `event_id` не должен порождать новый резерв или заказ.

## 4. Что остаётся проверить

1. **Как Sandbox регистрирует согласие в оцениваемом run?** Сервер требует запись для конкретных `lead_id + quote_id`, иначе возвращает `422 GUEST_CONFIRMATION_MISSING`. OpenAPI не задаёт тип входящего события или поле ответа, которое однозначно связывает «да» в WhatsApp, email или голосе с quote. В `POST /messages` нет поля `quote_id`. Для dev есть `POST /dev/customer-approval` с обоими ID, в hidden run он возвращает 404. До уточнения нельзя считать произвольное `message.received` подтверждением. При смене предложения нужно снова предъявить цену и получить согласие.
2. **Работает ли выданный ключ агента?** Проверка двух GET из будущего процесса остаётся открытой. Для согласования места запуска этого достаточно отделить от проверки продажи. Демо показывает CRM и сценарии, а зачёт требует работы всех трёх каналов через API. [Условия оценки](https://hackathon.girisimciler.co/challenge)

Исследование выполнено в режиме чтения. Сквозная продажа и оценка не запускались.
