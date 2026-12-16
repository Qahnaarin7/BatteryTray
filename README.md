# BatteryTray

Заряд Bluetooth- і USB-пристроїв у треї Windows 10 та 11 x64.

[Завантажити інсталятор](https://github.com/Qahnaarin7/BatteryTray/releases/latest/download/BatteryTray-Setup-1.1.0-x64.exe) · [Портативна версія](https://github.com/Qahnaarin7/BatteryTray/releases/latest/download/BatteryTray.exe) · [Усі релізи](https://github.com/Qahnaarin7/BatteryTray/releases)

![Значки у світлій і темній темах](tray-themes.png)

### Як користуватися

1. Встановіть програму або запустіть портативну версію. Перед переходом з портативної версії закрийте її через меню в треї.
2. Наведіть курсор на значок, щоб переглянути заряд. Лівий клік відкриває панель пристроїв, правий — меню.
3. Виберіть пристрій і задайте пороги сповіщень. Порожнє поле вимикає відповідний поріг.
4. За бажанням увімкніть автозапуск і режим «Цифри в треї».

Програма зчитує дані локально. Доступність показників залежить від моделі та способу підключення. Окремі рівні заряду навушників і футляра відображаються, якщо пристрій їх передає.

### Збірка у Windows

Потрібні Python 3.10 x64 з Tk та Inno Setup 6 з українським перекладом. У PowerShell з кореня репозиторію виконайте

~~~powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm BatteryTray.spec
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" BatteryTray.iss
~~~

Портативна програма з’явиться в папці `dist`, інсталятор у `Output`.
