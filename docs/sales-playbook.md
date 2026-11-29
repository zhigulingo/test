# Uwise · Одна продажа Global Connect

**Лид — Gizem Yıldırım (`lead_025`).** В CRM Uwise это новый синтетический лид из Майами. Gizem указала турецкий язык, интерес к Community Pass и бюджет 300 USD. В истории нет контактов, все три канала разрешены. Рабочая гипотеза — она хочет познакомиться с участниками и посетить открытые сессии. Агент проверяет это в первом разговоре. Ниже — пример диалога на языке клиента, а не состоявшаяся продажа.

| Шаг | Реплика агента | Ожидаемый ответ Gizem | Следующее действие |
|---|---|---|---|
| 1. AI↔AI · выяснить цель | «Merhaba Gizem, ben Global Connect’in sanal asistanıyım. Formu doldurduğunuz için teşekkürler. Türkçe devam edelim mi? İstanbul’daki etkinlikten neyle dönmek istersiniz?» | «Türkçe lütfen. Yeni insanlarla tanışmak ve birkaç oturuma katılmak istiyorum.» | Записать язык и цель в карточку. Уточнить, какой доступ ей нужен. |
| 2. AI↔AI · подобрать билет | «Açık oturumlar ve katılımcılarla tanışma imkânı yeterli mi, yoksa özellikle katılmak istediğiniz bir oturum var mı?» | «Açık oturumlar yeterli. Bir biletin fiyatını WhatsApp’tan gönderir misiniz?» | Выбрать Community Pass. Проверить наличие и запросить `POST /quotes` для этого лида и одного билета. По каталогу билет стоит 169 USD. Обе кампании для Founder Pass к нему неприменимы. |
| 3. WhatsApp · ответить на вопрос о цене | «Gizem, telefonda sorduğunuz Community Pass’in fiyatı **169 USD**. Biletle ana sahneye, açık oturumlara ve Community Networking’e katılabilirsiniz.» | «Teşekkürler. Tarihleri ve bu teklifi e-postayla da gönderir misiniz?» | Отправить сумму из действующего предложения. Здесь и далее 169 USD используется, только если сервер вернул эту цену. Сохранить просьбу о письме и тот же `quote_id`. |
| 4. Email · получить решение | **Тема:** «Global Connect İstanbul — Community Pass». «Gizem merhaba, WhatsApp’ta istediğiniz özet burada. Etkinlik 15–16 Mayıs 2027’de İstanbul’da. Açık oturumlar ve networking için seçtiğiniz bir Community Pass’in toplam fiyatı **169 USD**. Bu fiyatla bir bilet sipariş etmemi onaylıyor musunuz?» | «Evet, 169 USD’ye bir Community Pass sipariş etmenizi onaylıyorum.» | Проверить, что Sandbox зарегистрировал согласие именно для этого лида и актуального предложения. Создать 15-минутный резерв через `POST /ticket-holds`, затем вызвать `POST /orders/confirm`. При изменении цены или предложения запросить новое явное согласие. |
| 5. Email · сообщить результат | Только после `confirmed_mock` — «Gizem, bir Community Pass için test siparişiniz onaylandı. Sipariş numaranız: [order_id]. Herhangi bir ödeme alınmadı.» | Ответ не требуется. | Подставить номер заказа из Sandbox. Сохранить его в истории лида и завершить продажу. |

**Две развилки**

| Ситуация | Реплика агента | Ожидаемый ответ | Следующее действие |
|---|---|---|---|
| Во время звонка Gizem говорит «WhatsApp’tan yazmayın» — запрещает WhatsApp | В том же звонке: «Anladım. Teklifi burada mı konuşalım, yoksa e-postayla mı almak istersiniz?» | «E-postayla lütfen.» | Немедленно зафиксировать запрет и отменить ожидающие отправки в WhatsApp. После проверки разрешения на email перейти к письму. При отказе от всех каналов завершить контакт. |
| В ответ на предложение Gizem пишет «İlgimi çekti, biraz düşüneyim» — хочет подумать | «Tabii. Karar vermeden önce biletle ilgili öğrenmek istediğiniz bir şey var mı?» | «Şimdilik yok, ben size dönerim.» | Зафиксировать интерес и ждать входящего сообщения. Резерв и заказ не создавать. При возвращении проверить актуальность цены и отдельно спросить согласие на конкретный билет. |

**Контекст между каналами.** Перед каждым контактом перечитать разрешения и историю по `lead_025`. После ответа сохранить цель, язык, предпочтительный канал, последний вопрос, действующее предложение и решение клиента. Повторы входящего события отсеивать по `event_id`, при повторе той же операции использовать прежний `Idempotency-Key`. Если заказ уже подтверждён, использовать его номер.

**Открытый вопрос для CTO.** Какое входящее событие в оцениваемом run подтверждает, что ответ на email привязан к нужному `quote_id` и принят Sandbox как согласие? В документации отсутствие такой записи даёт `GUEST_CONFIRMATION_MISSING`. Тестовый `dev/customer-approval` доступен только в dev-run. Эту связку голос → WhatsApp → email → заказ предстоит проверить на интеграции.

**Материалы Sandbox:** [Карточка Gizem](https://hackathon.girisimciler.co/crm?lead=lead_025) · [Билеты](https://hackathon.girisimciler.co/etkinlik?sekme=biletler) · [Кампании](https://hackathon.girisimciler.co/etkinlik?sekme=kampanyalar) · [Подтверждение заказа](https://hackathon.girisimciler.co/docs#tag/Commerce/operation/postOrdersConfirm)
