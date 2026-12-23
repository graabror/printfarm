<!-- translated from README.md at 2689a0e944ff -->
# printfarm

Локальний вебзастосунок для ферми принтерів Bambu Lab і Prusa. Він безпосередньо зв'язується з принтерами в локальній мережі: з Bambu Lab — через локальні інтерфейси (Developer Mode), з Prusa — через PrusaLink. Хмарний обліковий запис та інтернет не потрібні: запуск, вхід і все, що завантажує браузер, надходить із комп'ютера самої ферми.

Версія 1.0.27 у розробці; найновіший випуск — 1.0.26. Завантажте його з [Releases](https://github.com/graabror/printfarm/releases). Що ще не перевірено на справжніх пристроях, описано в [docs/release-1.0.md](../release-1.0.md). Типова мова застосунку — англійська; українську можна обрати окремо на кожному пристрої.

> **Безпека.** 3D-принтер, що друкує без нагляду, створює ризик пожежі. printfarm не є засобом безпеки: він показує дані принтерів і може помилятися чи запізнюватися. Дотримуйтеся інструкцій виробника принтера й установіть виявлення диму там, де стоять принтери. Програма надається без жодних гарантій.

## Можливості

- **Стіна статусів:** усі принтери на стелажах, розміри плиток S/M/L/XL і «Повний екран» для телевізора на стіні: дошки з блоків, які ви складаєте самі, як-от принтери, черга, камера й годинник. Невідомі дані показуються як невідомі, без припущень.
- **Файли й завдання:** архів із перевіркою файлу (модель, сопло й матеріал щодо принтера). Надісланий файл запускається, коли принтер готовий; застосунок спершу попереджає, якщо є ознаки неготовності, наприклад завершена деталь може залишатися на столі. Підтверджене передавання відрізняється від підтвердженого запуску; запуск із невідомим результатом звіряється зі станом самого принтера.
- **Черга:** надсилання очікує в черзі до запуску. Правила запуску розподіляють запуски в часі, а в разі проблем черга утримує принтер і просить втручання людини.
- **Нарізання:** необов'язкова служба слайсера з OrcaSlicer для файлів, які не підходять принтеру, куди їх надсилають.
- **Проєкти:** замовлення з деталями й цільовою кількістю; принтер бере наступний стіл, коли його стіл звільнено, а одне натискання каже «Прийнято» чи «Відхилено».
- **Робота ферми:** резервні копії, встановлення підписаних оновлень із застосунку, користувачі з ролями й віддалений доступ. Частини, потрібні не кожній фермі, як-от склад, статистика, проєкти, сповіщення й реле живлення, вмикаються в Налаштування › Функції.

Які моделі перевірені, підтримка яких припускається та які лише для читання: [docs/compat-matrix.md](../compat-matrix.md).

## Встановлення

Два способи. Обирайте за комп'ютером printfarm, тобто комп'ютером, на якому працюватиме printfarm: чи є в нього інтернет? Не за комп'ютером, на якому ви це читаєте, і не за тим, що готує USB-флешку.

### 1. Комп'ютер printfarm має інтернет

**ПК з Linux або Raspberry Pi 4 чи 5** (Ubuntu 24.04 або 26.04, Debian 12 або 13, Raspberry Pi OS 64-bit). printfarm працює там у Docker, а інсталятор сам установлює Docker, якщо його немає. Відкрийте Terminal на комп'ютері й вставте:

```bash
wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh
```

Натисніть Enter для `1`, «Install printfarm on this machine». Він покаже, що знайшов на комп'ютері, порекомендує доповнення для нього, які приймає натискання Enter (автоматичне нарізання: так; повний OrcaSlicer у браузері: ні; камера для принтерів X1, H2 і P2S: так) і перелічить, що завантажить з інтернету. Доки ви не натиснете там Enter, нічого не завантажується й не змінюється. Покроково й що робити в разі зупинки: [docs/operations/install-linux.md](operations/install-linux.md).

**Mac або ПК з Windows** запускає printfarm у Docker. Коли Docker Desktop установлено й запущено, на Mac у Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

На Windows у PowerShell (ще не перевірено на комп'ютері з Windows):

```powershell
irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
```

Той самий рядок працює на Linux з Docker. Покроково, а також інші порти й теки: [docs/operations/install-docker.md](operations/install-docker.md). Під Docker Desktop він типово пропонує «Потрібен вхід». Якщо на тому комп'ютері немає інтернету, програма підготовки USB-флешки має варіант для Mac або ПК з Windows: [docs/operations/install-usb.md](operations/install-usb.md).

### 2. Комп'ютер printfarm не має інтернету: скористайтеся USB-флешкою

Для ПК з Linux або Raspberry Pi з тими самими системами, що й вище.

1. На будь-якому іншому комп'ютері з інтернетом завантажте програму для флешки й двічі клацніть її: [для Mac](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-mac.zip) (відкрийте zip, потім `printfarm-stick.command`) або [для Windows](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-windows.zip) (відкрийте zip, потім `printfarm-stick.cmd`). На Linux: `sh printfarm-install-linux.sh` з [printfarm-install-linux.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh) і `2`, «Make an installer USB stick for another machine». Вона завантажує потрібне для флешки, перевіряє кожен файл і записує все на USB-флешку.
2. Вона питає, на які комп'ютери флешка має встановлювати printfarm, а потім які доповнення взяти; саме натискання Enter обидва рази дає рекомендовану відповідь. **Усі** (рекомендовано): флешка підходить для кожної системи й процесора, на яких працює printfarm, тож не треба знати, що має комп'ютер printfarm. Автоматичне нарізання означає, що printfarm сам створює файл для друку з 3D-моделі (STL або 3MF без налаштувань друку); без нього ви надсилаєте файли, які самі нарізали в OrcaSlicer, Bambu Studio чи PrusaSlicer. **Так** (рекомендовано, типово). Повний OrcaSlicer у браузері: ні, якщо ви самі його не виберете. Камера, для знімків із принтерів X1, H2 і P2S: так. Флешка містить printfarm у Docker, сам Docker і доповнення: близько 1,9 ГБ з автоматичним нарізанням; програма показує розмір, перш ніж завантажувати щось велике. Використовуйте флешку щонайменше на 4 ГБ з FAT32 або exFAT, як більшість нових флешок.
3. Вставте флешку в комп'ютер printfarm, відкрийте там Terminal і вставте рядок. Якщо на цьому комп'ютері є вікна й миша:

```bash
sudo sh /media/*/*/printfarm-install-linux.sh
```

Лише текст, без вікон: рядок для цього — у кроці 3 в [install-usb.md](operations/install-usb.md#встановлення-з-флешки-на-linux).

Натисніть Enter для `1`, «Install printfarm on this machine», і ще раз Enter для рекомендованих доповнень. З інтернету нічого не завантажується.

printfarm без Docker, з пакета `.deb`: самі скопіюйте [printfarm-deb-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-deb-installer.sh) безпосередньо на USB-флешку ([docs/operations/deb.md](../operations/deb.md)). Доповнень він не має: автоматичному нарізанню потрібен Docker, також без мережі.

Покроково, з пам'яткою для друку: [docs/operations/install-usb.md](operations/install-usb.md).

### Після встановлення

Кожен спосіб наприкінці показує адресу printfarm, наприклад `http://printfarm.local:8000` або `http://192.168.1.50:8000`. Відкрийте її в браузері й одразу створіть там першого адміністратора: поки адміністратора немає, його може створити перший, хто відкриє printfarm. Перший візит відкриває майстер налаштування: мова, назва ферми, кому потрібен вхід, перші принтери й які функції використовувати; кожен крок можна пропустити, а принтери можна додати й пізніше в Налаштування › Принтери. Якщо сторінка входу просить код налаштування, виконайте `docker compose exec printfarm printfarm setup-code` у теці printfarm на комп'ютері printfarm (`/opt/printfarm-docker`, із `sudo`; з `.deb`: `sudo printfarm setup-code`). Далі допоможе [посібник користувача](../../app/web/help/user-guide.uk.md).

- Оновлення: [docs/operations/update.md](operations/update.md). Зміни за версіями: [CHANGELOG.md](../../CHANGELOG.md).
- Усі налаштування: [docs/operations/configuration.md](../operations/configuration.md).
- Щоденна робота, відкат і видалення: [docs/operations/deb.md](../operations/deb.md) без Docker, [docs/operations/docker.md](../operations/docker.md) з Docker. Там само описано ручне встановлення Docker із файлів випуску й пакета `.deb`. Усі файли є на сторінці [Releases](https://github.com/graabror/printfarm/releases).

Нове встановлення впускає лише локальну мережу, і пристроям у ній вхід не потрібен. Інсталятор для Linux задає це без запитання; рядок Docker для Mac чи Windows і `printfarm-deb-installer.sh` питають, чи має натомість локальна мережа вимагати вхід (рядок Docker під Docker Desktop пропонує «Потрібен вхід», бо там кожен пристрій може виглядати локальним). Пізніше це можна змінити в Налаштування › Віддалений доступ двома запитаннями: доступ ззовні локальної мережі, «Вимкнено» чи «Увімкнено» (ті, хто ззовні, завжди входять зі своїм обліковим записом), і в локальній мережі — «Без входу» чи «Потрібен вхід». «Без входу» означає, що кожен пристрій у мережі є адміністратором і може змінити все, тож використовуйте це лише в закритій мережі принтерів. Усередині чи ззовні визначає адреса пристрою: VPN, що дає своїм пристроям приватні адреси, — це локальна мережа. Дії записуються із пристроєм і мережею. Для фахівців: початкове значення задає `PRINTFARM_REQUIRE_LOGIN`, див. [configuration.md](../operations/configuration.md). Пакет `.deb` або Docker Compose, налаштований вручну, а не інсталятором, починає з `PRINTFARM_REQUIRE_LOGIN=off`, де кожен пристрій у мережі є адміністратором: задайте значення або виберіть у Налаштування › Віддалений доступ, перш ніж комп'ютер опиниться в мережі, якій ви не довіряєте.

## Розробка

Типово застосунок використовує симульовані принтери.

```bash
./scripts/start-sim.sh
```

Перший запуск створює `.venv` і встановлює зафіксовані залежності з `requirements.txt` (для цього один раз потрібна мережа). Створіть першого адміністратора:

```bash
.venv/bin/python -m app.cli create-admin
```

Потім відкрийте <http://127.0.0.1:8000>.

Демонстрація з 96 симульованими принтерами на 6 стелажах, з файлами в архіві для друку, принтерами з кількома блоками AMS, друками, що на ваших очах завершуються, зупиняються й закінчуються невдачею, і одним попередженням, спільним для восьми принтерів:

```bash
PRINTFARM_SIM_FLEET=config/demo-fleet.json PRINTFARM_DATA_DIR=/tmp/pf-demo ./scripts/start-sim.sh
```

Необов'язкові змінні середовища:

| Змінна | Типове значення | Значення |
|---|---|---|
| `PRINTFARM_SIM_FLEET` | `config/sim-fleet.json` | Файл із симульованими принтерами. Задайте порожнє значення, щоб працювати без них |
| `PRINTFARM_DATA_DIR` | `data/` | База даних і файл ключа (ніколи не в Git) |
| `PRINTFARM_SECRET_KEY_FILE` | `data/secret.key` | Ключ шифрування секретів принтерів |
| `PRINTFARM_COOKIE_SECURE` | `0` | Задайте `1` за HTTPS |
| `PRINTFARM_HOST` | `0.0.0.0` | Адреса прослуховування. `0.0.0.0` відповідає в кожній мережі, до якої під'єднано комп'ютер; `127.0.0.1` залишає застосунок лише для цього комп'ютера (`scripts/start-sim.sh` використовує її, якщо змінну не задано) |
| `PRINTFARM_PORT` | `8000` | Порт або кілька портів через кому (`8000,80`) |

### Тести

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

Тести працюють із симульованими принтерами й імітаціями серверів протоколів (TLS-MQTT і FTPS для Bambu Lab, PrusaLink із Digest). Навантажувальний тест:

```bash
.venv/bin/python scripts/loadtest.py --printers 700 --clients 10 --seconds 60
```

### Структура

```
app/domain/      status model, printer manager, jobs, queue, stock, statistics
app/adapters/    one adapter per protocol: bambu/ (MQTT, FTPS), prusalink/ (HTTP), sim/ (simulated printers)
app/files/       file profile from .gcode.3mf, .bgcode and .gcode, and the check against the printer
app/web/         FastAPI, Jinja templates, local CSS and JavaScript, translations in i18n/
app/orca_gate.py the gate in front of the full OrcaSlicer (optional, Docker only)
app/cli.py       the command line (sudo printfarm …)
slicer/          the optional slicer service (OrcaSlicer)
packaging/       .deb, Docker images, USB installer, signed update packages
docs/            operations, compatibility, design and plans
```

### Документи проєкту

- Для користувачів: [app/web/help/user-guide.md](../../app/web/help/user-guide.uk.md), [docs/operations/configuration.md](../operations/configuration.md)
- Перед випуском: [docs/release-checklist.md](../release-checklist.md)
- Що таке printfarm та його незмінні вимоги: [docs/requirements.md](../requirements.md). Що ще не вирішено: [docs/roadmap.md](../roadmap.md)
- Участь у розробці: [CONTRIBUTING.md](../../CONTRIBUTING.md). Проблеми безпеки: [SECURITY.md](../../SECURITY.md)
- Терміни: [docs/glossary.md](glossary.md)
- Перевірки оператором: [docs/operations/checklist.md](../operations/checklist.md)

Репозиторій ведеться англійською.

## Ліцензія

printfarm — вільне програмне забезпечення за GNU Affero General Public License версії 3 або пізнішої: [LICENSE](../../LICENSE). Використані компоненти перелічено в [THIRD_PARTY.md](../../THIRD_PARTY.md).

printfarm не пов'язаний із Bambu Lab чи Prusa Research. Їхні назви вказують лише на те, з якими принтерами він працює.

Повідомлення про помилки й запити: <https://github.com/graabror/printfarm/issues>.
