# انتشار نسخه‌ی مستقل SupportBot

برنامه برای سیستم‌هایی که Python ندارند با PyInstaller در حالت `onedir` ساخته می‌شود. خروجی نهایی در `github_publish/SupportBot/` و فایل فشرده‌ی قابل انتشار در `github_publish/SupportBot-<version>-win64.zip` قرار می‌گیرد. کاربر فقط `SupportBot.exe` را از همین پوشه اجرا می‌کند؛ `SupportBotUpdater.exe` برای جایگزینی امن نسخه‌ها استفاده می‌شود.

## ساخت

روی سیستم سازنده‌ی ویندوز که Python دارد اجرا کنید:

```bat
exe_build\build_exe.bat
```

این فرمان وابستگی‌های سازنده را نصب می‌کند، رابط کاربری و داده‌های اولیه را داخل `_internal` قرار می‌دهد، فایل اجرایی را با نسخه‌ی `backend/version.py` می‌سازد و `github_publish/manifest.json` را تولید می‌کند. هیچ Python یا PowerShellی روی سیستم مقصد لازم نیست.

## امضای انتشار

یک‌بار کلید بسازید و کلید خصوصی را بیرون از مخزن نگه دارید:

```bat
py -3 exe_build\generate_update_key.py
```

پس از ساخت، آدرس دانلود ZIP را در `SUPPORTBOT_PACKAGE_URL` قرار دهید و manifest را با `SUPPORTBOT_UPDATE_PRIVATE_KEY` امضا کنید:

```bat
py -3 exe_build\sign_manifest.py
```

فایل ZIP و `manifest.json` را در یک GitHub Release در شاخه‌ی انتشار `release` قرار دهید. در نصب مقصد، متغیر `SUPPORTBOT_UPDATE_MANIFEST_URL` باید به URL خام manifest همان Release اشاره کند. کلید عمومی در `packaging/update_public_key.pem` داخل بسته قرار می‌گیرد و manifest بدون امضای معتبر نصب نمی‌شود.

## داده و بازگشت

داده‌های کاربر در `%LOCALAPPDATA%\SupportBot` ذخیره می‌شوند و در بروزرسانی جایگزین نمی‌شوند. نسخه‌ی قبلی در زیرپوشه‌ی `updates\backups` نگه داشته می‌شود و تاریخچه‌ی نصب در `update_history.json` ثبت می‌گردد. نسخه‌ی سورس، بروزرسانی خودکار را فعال نمی‌کند.
