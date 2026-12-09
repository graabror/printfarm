<!-- translated from docs/glossary.md at d508cadec065 -->
# Глосарій

Англійські терміни застосунку (`app/web/i18n/en.json`) з українськими відповідниками й норвезькими термінами з `nb.json`. Документація, інсталятор, командний рядок і журнал уживають ті самі слова. Якщо терміна немає, використайте відповідник із `en.json` і додайте його сюди.

## Принтери й ферма

| Українська (English) | Норвезька | Примітки |
|---|---|---|
| принтерна ферма, ферма (print farm, farm) | printfarm, farm | Назва продукту завжди **printfarm** (малими літерами) |
| принтер (printer) | skriver | Принтер ніколи не називають «машиною»; англійське «machine» означає комп'ютер, на якому працює printfarm |
| модель принтера, модель (printer model, model) | skrivermodell, modell | |
| код моделі (model key) | modellnøkkel | Код у нарізаному файлі, що позначає модель принтера (`C12`, `COREONE`, `XLP2T` …) |
| стелаж (rack) | reol | Стелажі групують принтери на стіні статусів |
| ряд стелажів (row (of racks)) | rad | Стелажі, що стоять поруч у визначеному порядку. Необов'язковий. Це не рівень — полиця всередині стелажа |
| функція (feature) | funksjon | Частина застосунку, яку адміністратор може ввімкнути чи вимкнути в Налаштування › Функції. Вимкнено — приховано, без видалення |
| стіна статусів, стіна (status wall, wall) | statusvegg, vegg | **Статус** у меню |
| повний екран (full screen) | fullskjerm | Сторінка «Статус» на весь настінний екран (раніше «TV view» і «wall view») |
| плитка, розмір плиток (tile, tile size) | flis, flisstørrelse | S/M/L/XL |
| тестовий принтер (test printer) | testskriver | Принтер, який оператор дозволив використовувати для тестів |
| виробничий принтер (production printer) | produksjonsskriver | |
| архівувати принтер, архівований (archive (a printer), archived) | arkivere (en skriver), arkivert | Не підключається й не показується на сторінці «Статус»; історія й код доступу зберігаються, **Повернути** повертає його. Раніше «disable». Це не архів файлів |
| шаблон імпорту принтерів (template (printer import)) | mal | Файл у Налаштування › Принтери › Імпорт з файлу; по одному принтеру на рядок |
| лише читання (read-only) | bare lesing | Принтер чи модель, яким застосунок ніколи не надсилає файлів або команд |
| перевірено / припускається / лише читання (tested / assumed / read-only) | testet / antatt / bare lesing | Рівні підтримки моделей (`support` у `app/models.py`) |
| сопло (nozzle) | dyse | |
| друкувальна головка, головка (tool head, head) | verktøyhode, hode | Prusa XL |
| котушка, зовнішня котушка (spool, external spool) | spole, ekstern spole | |
| слот (slot) | spor | Слот AMS |
| філамент, матеріал (filament, material) | filament, materiale | Матеріал — тип (PLA, PETG …) |
| потребує уваги, увага (needs attention, attention) | trenger tilsyn, tilsyn | |
| код помилки (error code) | feilkode | |

## Файли, завдання й запуски

| Українська (English) | Норвезька | Примітки |
|---|---|---|
| архів файлів, архів (file archive, archive) | filarkiv, arkiv | **Файли** у меню |
| нарізаний файл (sliced file) | slicet fil | |
| якість друку: Стандарт, Дрібні деталі, Міцний, Швидкий (print quality: Standard, Fine detail, Strong, Fast) | utskriftskvalitet: Standard, Fine detaljer, Sterk, Rask | Вибір за метою, що підбирає власний профіль процесу кожного типу принтера ([features/slicing.md](../features/slicing.md), «Print quality») |
| Налаштувати (Adjust) | Juster | Власні висота шару, стінки, заповнення, підтримки й облямівка користувача поверх якості друку |
| Додатково, точний профіль (Advanced, exact profile) | Avansert (eksakt profil) | Точний профіль процесу для одного типу принтера, поверх якості друку |
| нарізати, слайсер, служба слайсера (slice, slicer, slicer service) | slice, slicer, slicertjenesten | |
| перевірка файлу (file check) | filkontroll | Перевірка моделі, сопла й матеріалу щодо принтера |
| завдання (job) | jobb | **Завдання** у меню |
| передавання, передано (transfer, transferred) | overføring, overført | Копіювання файлу на принтер. Підтверджене передавання не є підтвердженим запуском |
| запуск, запущено (start, started) | start, startet | |
| запуск із невідомим результатом, у застосунку «Запуск неясний» (unresolved start) | uavklart start | Зупиніться та звіртеся зі станом самого принтера |
| підтвердження столу (plate confirmation) | platebekreftelse | Оператор підтверджує запуск вручну. Запитується для незапущеного завдання з його сторінки або з «Запуск …» на плитці; не під час надсилання з вікна друку |
| надсилання (send) | sending | Один файл одному принтеру з вікна друку. Надіслати означає запустити: друк починається, коли принтер готовий |
| утримання (hold) | hold | Черга припиняє надсилання на один принтер, доки оператор не звільнить його або не запустить примусово |
| черга, черга друку (queue, print queue) | kø, utskriftskø | |
| правила запуску (start rules) | startregler | |
| партія (batch) | pulje | |
| дозвіл на запуск (go-ahead) | klarsignal | Дозвіл оператора на запуск тестового принтера |

## Проєкти (P10)

Етап 1 реалізовано ([features/projects.md](features/projects.md)); проєктування описано в [design/projects.md](../design/projects.md). Норвезькі слова для прибирання, оцінок і спільної групи оператор обрав 2026-12-08. Дверцята використовують ті самі слова: «Ryddet via døra» (прибрано за дверцятами). Українською plate — «стіл», як і в інших текстах застосунку.

| Українська (English) | Норвезька | Примітки |
|---|---|---|
| проєкт (project) | prosjekt | Одне замовлення: деталі, цільові кількості, принтери й пріоритет («Високий», «Середній», «Низький») |
| деталь (part) | del | Те, що виготовляє проєкт, із цільовою кількістю й одним файлом для кожного типу принтера |
| цільова кількість, ціль (target count, target) | målantall, mål | Потрібна кількість добрих деталей |
| тип принтера (printer type) | skrivertype | Модель разом із соплом (P1S 0.4). Деталь має один файл для кожного типу |
| деталей на стіл (parts per plate) | deler per plate | Скільки деталей дає один успішний стіл. Зараховуються лише цілі столи |
| стіл (plate) | plate | Один друк файлу проєкту, від запуску до прибирання |
| прибрати стіл, прибрано (clear the plate, cleared) | rydd platen, ryddet | Натискання оператора після завершення друку: стіл порожній, оцінку записано, принтер звільнено й отримано наступний стіл. **Чекає на прибирання** («Venter på rydding») у розділі «Увага» |
| оцінка: Прийнято / Відхилено (verdict: Accepted / Rejected) | vurdering: Godtatt / Forkastet | Лише «Прийнято» зараховується до цілі. Невдалий чи скасований друк автоматично отримує «Відхилено». Це не «Затверджено» для файлу. Норвезькою «Godtatt», щоб не плутати з «Godkjent» (оператор, 2026-12-08) |
| затвердити файл, Затверджено (approve a file, Approved) | godkjenn en fil, Godkjent | Файл проєкту, перевірений людиною до отримання принтерами. Це не оцінка столу |
| спільна група (pool) | fellesgruppe | Спільні принтери для всіх активних проєктів; у вільний час можуть приймати звичайні надсилання (вирішено) |
| зарезервований (dedicated) | reservert | Принтери, відведені лише одному проєкту |

## Експлуатація

| Українська (English) | Норвезька | Примітки |
|---|---|---|
| оператор (operator) | operatør | Також роль між спостерігачем і адміністратором |
| адміністратор, адміністрування (administrator, administration) | administrator, administrasjon | |
| налаштування (settings) | innstillinger | **Налаштування** у меню |
| резервна копія (backup) | sikkerhetskopi | |
| відновлення, повернути (restore) | gjenoppretting, ta inn | |
| парольна фраза (passphrase) | passordfrase | Захищає ключ у резервній копії |
| код доступу (access code) | tilgangskode | Bambu Lab |
| оновлення (update) | oppdatering | |
| інсталятор (installer) | installasjonsfil | `printfarm-installer.sh` на USB-флешці |
| USB-флешка (USB stick) | minnepinne | Саме флешка, не довільний USB-диск |
| увійти (log in) | logge inn | Англійською «log in», не «sign in» |
| немає зв'язку (no connection) | ingen kontakt | Застосунок не може зв'язатися з принтером; плитка каже «Ingen kontakt» (оператор, 2026-12-08). Англійською не «no contact» |
| застарілий (out of date) | utdatert | Стан, який принтер не оновив вчасно. Англійською не «stale» |
| віддалений доступ (remote access) | tilgang utenfra | |
| склад, запчастини (stock, spare parts) | lager, reservedeler | **Склад** у меню |
| відгук (feedback) | tilbakemelding | |
| реле живлення (power relays) | strømreléer | |
| отримувач (receiver) | mottaker | Куди надсилається сповіщення (ntfy, Gotify, Home Assistant) |
| шлюз (gate) | port | Невелика служба перед повним OrcaSlicer; використовує вхід printfarm |
| одноразове посилання (ticket) | billett | Одноразове посилання із застосунку, що відкриває шлюз |
| тека обміну (exchange folder) | utvekslingsmappe | Тека, спільна для printfarm і повного OrcaSlicer |
| симульований / перевірений на принтері (simulated / physically verified) | simulert / fysisk verifisert | Як позначається підтримка |
