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

## انتشار در گیت‌هاب

پس از ساخت، فایل اجرایی `github_publish\github_publish.bat` را اجرا کنید (یا از داخل `github_publish` دوبار کلیک کنید). این فایل:

- توکن گیت‌هاب را از متغیر `GITHUB_TOKEN` (یا `GH_TOKEN`) می‌خواند و اگر نبود می‌پرسد؛
- `package_url`، اندازه و SHA-256 را در `manifest.json` می‌نویسد و اگر کلید خصوصی (متغیر `SUPPORTBOT_UPDATE_PRIVATE_KEY` یا `exe_build\update_private_key.pem`) موجود باشد manifest را امضا می‌کند؛
- فایل ZIP و `manifest.json` را در GitHub Release با برچسب `release` در مخزن `ATAYEF/support-bot-bale` بارگذاری می‌کند (نسخه‌ی قبلی همان assetها جایگزین می‌شود).

برای بررسی بدون بارگذاری: `github_publish\github_publish.bat --dry-run`. مخزن و برچسب با `GITHUB_REPO` و `SUPPORTBOT_RELEASE_TAG` و متن انتشار با `SUPPORTBOT_RELEASE_NOTES` قابل تغییرند. ساخت دوباره (`exe_build\build_exe.bat`) فایل `github_publish.bat` را نگه می‌دارد.

در نصب مقصد، متغیر `SUPPORTBOT_UPDATE_MANIFEST_URL` باید به URL خام manifest همان Release اشاره کند:

```
https://github.com/ATAYEF/support-bot-bale/releases/download/release/manifest.json
```

کلید عمومی در `packaging/update_public_key.pem` داخل بسته قرار می‌گیرد و manifest بدون امضای معتبر نصب نمی‌شود.

## داده و بازگشت

داده‌های کاربر در `%LOCALAPPDATA%\SupportBot` ذخیره می‌شوند و در بروزرسانی جایگزین نمی‌شوند. نسخه‌ی قبلی در زیرپوشه‌ی `updates\backups` نگه داشته می‌شود و تاریخچه‌ی نصب در `update_history.json` ثبت می‌گردد. نسخه‌ی سورس، بروزرسانی خودکار را فعال نمی‌کند.
