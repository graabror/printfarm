<!-- translated from docs/operations/install-docker.md at 213b818fe801 -->
# Встановлення з Docker Compose

**Для:** комп'ютера, де вже працює Docker, або розміщення printfarm поруч з іншими застосунками Docker.
**Потрібно:** Docker із Docker Compose 2.24 або новішим та інтернет для завантаження образу (близько 60 МБ).
**Час:** близько однієї хвилини.

Інші способи: [на Linux з інтернетом](install-linux.md) і [з USB-флешки без інтернету](install-usb.md).

Оберіть систему й вставте один рядок. Результат однаковий на всіх системах: тека `printfarm` у домашній теці й printfarm на порту 8000.

## Linux

Відкрийте Terminal, вставте рядок і натисніть Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

Він один раз запитає ваш пароль, щоб передати теку даних користувачеві застосунку.

## Mac

Запустіть Docker Desktop і дочекайтеся його готовності. Відкрийте Terminal (натисніть `Cmd` і пробіл, введіть `Terminal`, натисніть Enter), вставте рядок і натисніть Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

## Windows

Запустіть Docker Desktop і дочекайтеся його готовності. Відкрийте PowerShell (натисніть клавішу Windows, введіть `PowerShell`, натисніть Enter), вставте рядок і натисніть Enter:

```powershell
irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
```

## Після завершення

Останні рядки показують адресу printfarm:

```
==> printfarm is running
    On this machine:         http://localhost:8000
    From other devices:      http://192.168.1.50:8000
```

Відкрийте адресу в браузері й додайте принтери в Налаштування › Принтери. Далі допоможе [посібник користувача](../../../app/web/help/user-guide.uk.md).

## Що робить рядок

- Перевіряє, чи Docker відповідає та чи Docker Compose достатньо новий.
- Створює теку `printfarm` у домашній теці з `compose.yaml`, `printfarm.env` (налаштування) і `data` (усе, що зберігає printfarm).
- Завантажує образ `ghcr.io/graabror/printfarm` і запускає його. Образ публічний: вхід не потрібен.
- Чекає відповіді printfarm і показує адресу.

Нічого не запитує й ніколи не змінює наявні файли в теці. Зупиняється без дій, якщо тека містить printfarm, встановлений із файлів, або Docker уже запускає printfarm з іншої теки.

## Оновлення

Знову вставте той самий рядок. Він завантажить найновіший образ і запустить його; налаштування й дані збережуться, а printfarm створить копію бази даних перед її зміною. Вручну в теці: `docker compose pull && docker compose up -d`.

## Інші варіанти

Задайте їх перед виконанням рядка. На Linux і Mac — між `|` і `sh`:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | PRINTFARM_HOST_PORT=8080 sh
```

У PowerShell спершу окремим рядком: `$env:PRINTFARM_HOST_PORT = "8080"`.

| Налаштування | Значення | Типово |
|---|---|---|
| `PRINTFARM_HOST_PORT` | порт на цьому комп'ютері | `8000` |
| `PRINTFARM_DIR` | тека | `printfarm` у домашній теці |
| `PRINTFARM_TAG` | певна версія | найновіша |

## Якщо не працює

| Що ви бачите | Що робити |
|---|---|
| «Docker is not installed» | Спершу встановіть Docker: [Get Docker](https://docs.docker.com/get-started/get-docker/). Потім знову вставте рядок. |
| «Docker is installed, but it does not answer» | Запустіть Docker Desktop і дочекайтеся повідомлення про готовність. На Linux: `sudo systemctl start docker`. |
| «Docker Compose … is too old» | Оновіть Docker і знову вставте рядок. |
| Порт зайнятий | Оберіть інший через `PRINTFARM_HOST_PORT`, див. вище. |
| Адреса не відкривається з іншого пристрою | Перевірте, чи пристрій у тій самій мережі та чи брандмауер комп'ютера пропускає порт 8000. |

## Варто знати

- **Перевірено на Mac із Docker Desktop (2026-12-07).** Рядок для Linux використовує той самий сценарій, перевірений з імітацією Docker, але ще не на комп'ютері з Linux. Рядок для Windows має робити те саме, але на комп'ютері з Windows його ще ніхто не запускав.
- **Сон ПК або Mac зупиняє printfarm.** Для цілодобової ферми використайте комп'ютер, який залишається ввімкненим, бажано з Linux.
- **Без інтернету на комп'ютері** Docker може запускати printfarm із файлів: [docker.md](../../operations/docker.md) або USB-флешка з текою Docker ([usb.md](../../operations/usb.md)).
- **Автоматичне нарізання** — необов'язковий додатковий контейнер: [ghcr.md](../../operations/ghcr.md), «The slicer».

## Подальші дії

- Щоденна робота, розташування даних, відкат і видалення: [docker.md](../../operations/docker.md).
- Оновлення: [update.md](update.md).
- Усі налаштування: [configuration.md](../../operations/configuration.md).
