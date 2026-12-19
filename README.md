# SACE Bot — ربات بله / تلگرام انجمن علمی مهندسی کامپیوتر

ربات تقویم و اطلاعرسانی انجمن، با مسیر میزبانی سهمرحلهای:

| مرحله | محیط | حالت اجرا |
|---|---|---|
| ۱ | Linux Mint | polling — بدون هاست و دامنه |
| ۲ | Android / Termux | polling در tmux + wake lock |
| ۳ | ابر اختصاصی | Docker + polling یا webhook / مینیاپ |

پیامرسانها: **بله** (اصلی، بدون فیلترشکن داخل ایران)، **تلگرام** (دوم)، **ایتا** (فقط ارسال یکطرفه به کانال).
همه چیز با **کتابخانه استاندارد پایتون** است — نیازی به pip نیست (PyPI روی این ماشین بسته است).

---

## ۱. شروع سریع (Mint)

```bash
cd projects/Uni/association/bot/sace-bot
cp .env.example .env
# .env را ویرایش کنید: BALE_TOKEN و ANNOUNCE_CHAT_ID را پر کنید
python3 -m sacebot doctor                 # بررسی آفلاین (بدون توکن هم کار میکند)
DRY_RUN=true PYTHONPATH=src python3 -m sacebot once   # تست ارسال بدون شبکه
bash scripts/run-mint.sh                  # اجرای polling
```

برای ساخت ربات: در **بله** با `@botfather` و در **تلگرام** با `@BotFather` صحبت کنید و توکن بگیرید.
ربات را مدیر کانال کنید و شناسه کانال (مثلاً `@sace_channel`) را در `ANNOUNCE_CHAT_ID` بگذارید.

نصب دائمی بهعنوان سروس کاربر:

```bash
bash scripts/setup-mint.sh
journalctl --user -u sace-bot -f
# اگر میخواهید بعد از خارج شدن از حساب هم روشن بماند:
sudo loginctl enable-linger "$USER"
```

---

## ۲. اندروید / Termux

```bash
bash scripts/setup-termux.sh
tmux attach -t sace          # دیدن لاگها
termux-wake-unlock           # وقتی میخواهید متوقف شود
```

اسکریپت `python` و `tmux` را نصب میکند (از طریق `pkg`)، wake lock میگیرد و پردازش را دریک session جدا نگه میدارد.
برای ارسال خودکار بدون پردازش دائمی، `cronie` نصب و این خط را اضافه کنید:

```
0 * * * * cd /home/shai/personal/projects/projects/Uni/association/bot/sace-bot && PYTHONPATH=src python3 -m sacebot once >> state/cron.log 2>&1
```

> نکته: polling روی تلفن به باتری و wake lock وابسته است. برای اطلاعرسانی صرف، حالت `once` + cron کافی و پایدارتر است.

---

## ۳. ابر اختصاصی

Environmental variables را در `.env` میگذارید؛ tokenها هرگز در کد نیستند.

**حالت polling (سادهترین):**

```bash
bash scripts/setup-cloud.sh
```

**حالت webhook + مینیاپ:**

```bash
# .env: WEBHOOK_BASE_URL=https://bot.example.ir , WEBHOOK_SECRET=<random>
SACE_COMMAND=webhook bash scripts/setup-cloud.sh
PYTHONPATH=src python3 -m sacebot setwebhook --url https://bot.example.ir/webhook/bale
```

- بله فقط پورتهای **۴۴۳ و ۸۸** را برای webhook میپذیرد.
- قبل از نهایی کردن، دسترسی متقابل را تست کنید: بله بتواند به URL شما برسد و شما بتوانید به `tapi.bale.ai` دسترسی داشته باشید.
- وب هوک بدون `WEBHOOK_SECRET` اصلاً بالا نمیآید (fail-closed).

---

## ۴. تقویم و مینیاپ ریسپانسیو

رویدادها در `config/events.json` (تاریخ میلادی ISO + زمان تهران) ذخیره میشوند؛ نمایش و یادآوری به **شمسی / فارسی / راستبهچپ** تبدیل میشود.

```bash
PYTHONPATH=src python3 -m sacebot export-web   # میسازد web/events.json
```

پوشه `web/` (شامل `index.html` و `events.json` ساختهشده) را روی GitHub Pages یا Cloudflare Pages بگذارید.
پس از هر تغییر در تقویم، `export-web` را دوباره اجرا و فایل حاصل را کامیت کنید. همان صفحه در سه محیط کار میکند:

- بله: `window.Bale.WebApp` (اسکریپت `miniapp.js`)
- تلگرام: `window.Telegram.WebApp`
- مرورگر عادی: بدون شیء مخصوص، همان تقویم نمایش داده میشود

در `@botfather` بله مینیاپ اصلی را تنظیم کنید، یا از لینک `https://ble.ir/<bot_username>?startapp=menu` استفاده کنید و `WEB_APP_URL` را در `.env` پر کنید تا دکمهٔ «باز کردن تقویم» هم در پیامها ظاهر شود.

برای نسخهٔ وب بله، هدر `Content-Security-Policy: frame-src https://*.bale.ai` لازم است و نباید `X-Frame-Options` فرستاده شود — سرور داخل پروژهِ ما این را رعایت میکند.

---

### فید تقویم (`.ics`) — مسیر ماندگار

پیام ربات یک‌بار دیده و رد می‌شود؛ اشتراک تقویم یک‌بار انجام و برای همیشه در گوشی دانشجو می‌ماند.
هر رویداد یک `VALARM` دارد، پس یادآور از **تقویم گوشی** می‌آید، نه از پروسه‌ای که باید روشن بماند.

```bash
PYTHONPATH=src python3 -m sacebot export-ics   # می‌سازد web/calendar.ics
```

- در حالت webhook، همان فید روی `GET /calendar.ics` هم سرو می‌شود.
- لینک اشتراک را با دستور `/ics` در ربات بفرستید (از `CALENDAR_ICS_URL` یا `WEBHOOK_BASE_URL/calendar.ics`).
- زمان‌ها به **UTC** نوشته می‌شوند (`DTSTART:...Z`) نه با `TZID`؛ بلوک `VTIMEZONE` ناقص باعث می‌شود کل فید بی‌صدا غلط باشد.
- خطوط در **۷۵ اکتت** تا می‌خورند، نه ۷۵ کاراکتر — متن فارسی UTF-8 است و تا‌زدن بر اساس کاراکتر خط را نامعتبر می‌کند.
- `UID` از `id` ساخته می‌شود نه از تاریخ، پس جابه‌جا کردن یک کارگاه رویداد را جابه‌جا می‌کند و نسخهٔ دوم نمی‌سازد.
- فیلد اختیاری `end` (`"HH:MM"`) طول رویداد را تعیین می‌کند؛ پیش‌فرض ۹۰ دقیقه است.

---

### یک تقویم، چند خروجی — `sync` و `check`

`config/events.json` تنها منبع حقیقت است. هر چیز دیگری مشتق است:

| خروجی | چه کسی مصرف می‌کند |
|---|---|
| `web/events.json` | مینی‌اپ و صفحهٔ وب |
| `web/calendar.ics` | تقویم گوشی (اشتراک یک‌بار) |
| `SACE-calendar/calendar.json` → کلید `schedule` | صفحهٔ رسمی انجمن |

```bash
PYTHONPATH=src python3 -m sacebot sync     # بازتولید
PYTHONPATH=src python3 -m sacebot check    # آیا چیزی drift کرده؟
```

`check` همان چیزی است که در CI اجرا می‌شود: اگر کسی `events.json` را عوض کند و`sync` را نه،
build قرمز می‌شود — نه اینکه دانشجو سر کلاس اشتباهی برود.

### خواندن درگاه و تقویم — `sources`

`sync` به سمت آن دو مخزن می‌نویسد. `sources` برعکس است: فقط می‌خواند و می‌گوید
الان چه چیزی آن‌جاست. عمداً فقط‌خواندنی است — رباتی که هم می‌نویسد و هم می‌خواند،
وقتی چیزی خراب شود نمی‌تواند بگوید کدام طرف مشکل داشته.

```bash
PYTHONPATH=src python3 -m sacebot sources \
  --hub      https://shaiinarab.github.io/sace-hub/manifest.json \
  --calendar https://shaiinarab.github.io/sace-calendar/calendar.json \
  --days 7            # --json برای خروجی ماشینی، --offline برای فقط‌کش
```

چه چیزهایی را بررسی می‌کند (و با exit code ۱ برمی‌گردد، چون بررسی‌ای که فقط چاپ
می‌کند، بررسی نیست):

- تعداد فایل‌های manifest با فهرست `files` می‌خواند و مسیر یادگیری وجود دارد؛
- هر تاریخ جلالیِ پیشنهاد با میلادی‌اش می‌خواند (اختلاف یک‌روزه شایع‌ترین اشتباه است)؛
- هیچ پیشنهادی داخل پنجرهٔ ممنوعه (blackout) نیفتاده باشد؛
- رویداد تأییدشده‌ای `proposed_slots` نداشته باشد؛
- هر سندی که manifest در فیلدهای ساختاری نام می‌برد (`communities`, `four_year_roadmap`)
  در فهرست فایل‌های خودش باشد.

نکتهٔ واقعی: `schedule[].track` یک برچسب فارسی است، نه slug. اولین نسخهٔ این بررسی
آن را با شناسهٔ مسیرها مقایسه می‌کرد و روی دادهٔ واقعی دو هشدار کاذب داد. برچسب،
کلید نیست — آن بررسی حالا یک نابرابریِ واقعی را می‌سنجد.

### لبه — `worker/` (Cloudflare)

برای شبکه‌هایی که GitHub Pages را نمی‌بینند، همان دو سند از یک Worker سرو می‌شود:
`/programs`، `/calendar`، `/health`، و نسخهٔ خام `/manifest` و `/calendar.json`.
روی کش لبه با TTL ۹۰۰ ثانیه و کرانِ ۳۰ دقیقه‌ برای گرم نگه‌داشتن کش.

نکتهٔ طراحی: هیچ مسیری یک پیشنهاد را به «رویداد قطعی» تبدیل نمی‌کند. تا وقتی انسان
در `calendar.json` تاریخ را تأیید نکند، پاسخ همان `date: null` و
`status: "proposed-unconfirmed"` است.

- `.github/workflows/sources-sync.yml` — هر ۶ ساعت منابع را می‌خواند، خروجی JSON را
  به‌عنوان artifact نگه می‌دارد، و در صورت بروز مشکل job را قرمز می‌کند.
- `.github/workflows/deploy-worker.yml` — فقط وقتی `worker/**` عوض شود؛ بدون
  `CLOUDFLARE_API_TOKEN` با یک notice رد می‌شود، نه با خطای قرمز.

#### ربات‌های دوگانهٔ v2 — `bots/telegram/` و `bots/bale/` (وضعیت فعلی)

معماری فعلی دو Worker جدا است، هر کدام با KV، رازها و وب‌هوک مستقل:

- تلگرام: `https://sace-telegram-bot.shahino3ozone1353.workers.dev`
- بله: `https://sace-bale-bot.shahino3ozone1353.workers.dev`

هر دو با تک‌کران `*/10 * * * *` اجرا می‌شوند؛ یادآوری و پایش پیشنهادها در هر تیک و
خلاصهٔ روزانه فقط یک بار در ساعت ۰۶:۰۰ UTC. کد مشترک در `shared/` است و هر دو ربات
از همان استفاده می‌کنند.

موضوع‌های قابل دنبال کردن در `/topics` از منبع حقیقت هاب خوانده می‌شوند:
`internal/site/site.go` (مسیرهای یادگیری)، `bootcamps.md` (بوت‌کمپ‌ها) و
`sace-calendar` (رویدادهای پیشنهادی). پیشنهادها فقط «موضوع قابل دنبال کردن» هستند و تا
پذیرش و رزرو زمان در `/events` نمایش داده نمی‌شوند.

```bash
python3 scripts/deploy-bots.py --skip-secrets          # فقط کد دو Worker را deploy کن
python3 scripts/deploy-bots.py                         # deploy + تنظیم رازها
python3 scripts/setup-webhooks.py                      # ثبت وب‌هوک هر دو ربات
cd bots/telegram && node --test test/
cd ../bale && node --test test/
```

اگر اتصال مستقیم به Cloudflare برقرار نشد (اینترنت ایران)، deploy را با پروکسی اجرا کنید:
`HTTPS_PROXY=http://127.0.0.1:10808 python3 scripts/deploy-bots.py --skip-secrets`.
جزئیات معماری: `docs/architecture-v2.md`.

#### نسخهٔ قدیمی روی Cloudflare — `worker-bot/` (تاریخی)

همان منطق پایتون (`src/sacebot`) منبع حقیقت رویدادها و قالببندی است؛ اجرای
همیشهروبش در Worker دوم (`worker-bot/`) است: وب هوک بله و تلگرام، خلاصهٔ روزانه
(۰۶:۰۰ UTC = ۰۹:۳۰ تهران) و یادآوریها (هر ۱۰ دقیقه) با Cron، و حالت در KV
(`bot:subscribers`، `bot:reminders`، `bot:runs`). پیامرسانها از طریق همان توکنهای
`.env` بهعنوان Worker secret تنظیم میشوند؛ توکن Cloudflare تنها برای deploy است.

```bash
python3 scripts/deploy-cloudflare.py --dry-run  # بررسی تنظیمات بدون deploy
python3 scripts/deploy-cloudflare.py            # deploy هر دو Worker + secretها
python3 scripts/setup-webhooks.py               # ثبت /webhook/bale و /webhook/telegram
cd worker-bot && npm test                        # ۸ تست رفتاری، بدون شبکه و توکن
```

`notify.yml` حالا فقط یک چک سلامت پایتون با `DRY_RUN=true` است تا پیام تکراری
ارسال نشود؛ ارسال زنده بر عهدهٔ Cron همان Worker است. جزئیات و محدودیتهای
احراز تحویل زنده در `worker-bot/README.md`.

نشانیهای مستقرشده: `https://sace-sources.sace-bot.workers.dev` و
`https://sace-bot.sace-bot.workers.dev` — هر دو در مسیر `/health` پاسخ ۲۰۰ میدهند.
وب هوک بله و تلگرام روی مسیرهای `/webhook/{bale,telegram}` همان Worker ثبت شدهاند
(`python3 scripts/setup-webhooks.py`). منابع از `raw.githubusercontent.com` خوانده
میشوند چون نسخهٔ Pages مانیفست درگاه ۴۰۰/۴۰۴ میدهد.

`/programs` لینکهای مسیرها را به صفحات GitHub Pages میدهد (مانیفست از `raw main`
خوانده میشود چون نسخهٔ Pages آن ۴۰۴ است): ۱۴ مسیر، از جمله `Ai`، `Quantum` و
`IoT & Embedded`. `/subscribe` اکنون همهٔ موضوعها **و** تمام ۱۴ مسیر را فهرست
میکند؛ کاربر میتواند مثلاً `Quantum` را دنبال کند و قبل از ساخته شدن بنر رویداد،
وقتی رویدادی در این ماه برای آن مسیر پیشنهاد شود، پیام بگیرد. چنین پیامی فقط به
مشترکهای مرتبط میرود، عبارت «پیشنهاد است، نه تاریخ قطعی» دارد و با امضای ذخیرهشده
در KV دوباره ارسال نمیشود.

نکتهٔ تازه: `sacebot sync` پیشتر `calendar.ics` را فقط از رویدادهای محلی مینوشت
و رویدادهای خوراک مشترک را حذف میکرد. حالا همان ادغام `export-ics` را انجام میدهد
و اگر خوراک در دسترس نباشد، انتشار را متوقف میکند (نه اینکه تقویم ناقص بدهد).

دو نکته که با آزمون واقعی پیدا شدند و در کد محافظت شده‌اند:

- **`DTSTAMP` را از ساعت دیواری نمی‌گیریم.** قبلاً `now()` بود، پس فایل در هر اجرا یک بایت تفاوت
  داشت و `check` همیشه قرمز بود. یک بررسی که همیشه شکست می‌خورد، بررسی‌ای است که کسی نگاهش نمی‌کند.
  حالا `DTSTAMP` از شروع خود رویداد می‌آید.
- **فایل را بایتی می‌خوانیم، نه متنی.** `read_text` در پایتون `CRLF` را به `LF` تبدیل می‌کند، پس
  فایل `.ics` هرگز با خروجی رندرر برابر نمی‌شد.

#### پنجرهٔ ممنوعه (blackout)

سیاست انجمن در `SACE-calendar/calendar.json` → `policy.blackout_periods` با تاریخ **شمسی**
نوشته شده. `sync` آن را می‌خواند، به میلادی تبدیل می‌کند و اگر رویدادی داخل پنجره بیفتد
**از انتشار امتناع می‌کند**:

```text
refusing to publish events inside a blackout window:
  ai-talk (2027-01-10) is inside winter-exam-and-nowruz-blackout
```

همین بررسی یک رویداد واقعی در همین مخزن را گرفت (سخنرانی `ai-talk` که وسط امتحانات افتاده بود).
`--force` هست، ولی دلیل وجودش این است که گاهی باید آگاهانه رد کرد، نه اینکه پیش‌فرض باشد.

سیاست در فایل خودشان می‌ماند و اینجا تکثیر نمی‌شود — یک قانون، یک خانه.

#### چرا رویدادهای ما به `events` آن‌ها نمی‌روند

اسکیمای آن‌ها می‌گوید فقط `status=confirmed` می‌تواند تاریخ دقیق داشته باشد، و آن هم
`approved_by` + `approval_reference` + `confirmed_at` می‌خواهد. ما این متادیتا را **از خودمان
نمی‌سازیم** تا از validator رد شویم؛ یک تأییدِ جعلی در یک سند عمومی دروغ است. به‌جایش یک کلید
جداگانهٔ `schedule` می‌نویسیم و `events` و `policy` و `change_log` آن‌ها دست‌نخورده می‌ماند.

---

### اشتراک موضوعی — `/subscribe`

کانال اعلان بلندگوست: یا همه‌چیز یا هیچ. دانشجو سریع از آن بیرون می‌رود. اشتراک یعنی
«دو کارگاهی که ثبت‌نام کردم»، نه «هرچه انجمن گفت».

```bash
/subscribe            # فهرست موضوع‌ها با دکمه
/subscribe AI         # اشتراک مستقیم
/unsubscribe AI
/mytracks
/stop                 # حذف کامل
```

- موضوع هر رویداد از فیلد `track` می‌آید و اگر نبود از `kind` — پس فایل‌های قدیمی دست‌نخورده کار می‌کنند.
- `*` یعنی همهٔ رویدادها.
- یادآورها **هدفمند** می‌روند: کسی که فقط `AI` را دنبال می‌کند برای کارگاه گیت بیدار نمی‌شود.
  کانال اعلان همیشه پیام را می‌گیرد.
- ذخیره در `state/subscribers.json` با همان قفل اتمیک `reminders.json`.

### پنل مدیریت — `/admin`

```bash
ADMIN_PANEL_TOKEN=<یک-رشتهٔ-تصادفی> PYTHONPATH=src python3 -m sacebot webhook --host 0.0.0.0 --port 8080
# سپس: https://<host>/admin
```

برای کسی که کد نمی‌نویسد (مثلاً مسئول فرهنگی): افزودن/ویرایش/حذف رویداد، ارسال پیام همگانی،
دیدن تعداد مشترکین، و دکمهٔ «انتشار».

- **fail closed**: اگر `ADMIN_PANEL_TOKEN` خالی باشد، `/admin` کد **503** می‌دهد، نه یک پنل باز.
- احراز هویت با `Authorization: Bearer` یا هدر `X-Admin-Token`.
- صفحه هیچ منبع خارجی بار نمی‌کند (بدون CDN، بدون فونت وب، بدون فریم‌ورک) — روی شبکهٔ دانشگاه
  که به اینترنت آزاد دسترسی ندارد هم کار می‌کند.
- **تاریخ را میلادی می‌گیرد و صریح می‌گوید.** اگر کسی تاریخ شمسی وارد کند، پیام خطای فارسی
  می‌گیرد. این یک باگ واقعی بود: `strptime(%Y)` عدد `1405` را به‌عنوان سال ۱۴۰۵ میلادی قبول می‌کرد،
  پس رویداد در هیچ نمایی دیده نمی‌شد.
- نوشتن روی `config/events.json` اتمیک است؛ «انتشار» مرحلهٔ جداست چون همان قدمی است که می‌تواند
  آبروریزی کند.

---

## ۵. دستورها

| دستور | کار |
|---|---|
| `/start` | معرفی و دکمهها |
| `/help` | راهنما |
| `/events` | رویدادهای پیش رو |
| `/next` | نزدیکترین رویداد |
| `/programs` | مسیرهای یادگیری درگاه — از `manifest.json` خوانده می‌شود، نه فهرست ثابت |
| `/calendar` | دکمهٔ مینیاپ |
| `/ics` | لینک اشتراک تقویم (Google/Apple Calendar) |
| `/subscribe` | انتخاب موضوع‌های مورد علاقه |
| `/unsubscribe` | حذف یک موضوع |
| `/mytracks` | موضوع‌های من |
| `/stop` | قطع کامل اشتراک |
| `/ping` | سلامت ربات |
| `/broadcast <متن>` | فقط ادمینهای `ADMIN_IDS` |

یادآورها پیشفرض ۲۴ ساعت و ۱ ساعت قبلاند (`REMINDER_MINUTES`). جلوگیری از ارسال تکراری با `state/reminders.json`.

### قابلیتهای Bot API تلگرام (فراتر از `sendMessage`)

تنظیمات ربات یکبار ثبت میشوند، نه در هر آپدیت:

```bash
PYTHONPATH=src python3 -m sacebot setup-bot
# منوی دستورها (پیشفرض + فارسی) و دکمه منو را روی تلگرام ثبت میکند.
# --menu-url <URL> دکمه منو را به مینیاپ متصل میکند.
```

- **inline mode**: کاربر در هر چتی مینویسد `@zandcebot python` و رویدادها را بدون
  اضافه کردن ربات میبیند. جستوجو روی عنوان، نوع، موضوع، مکان و توضیح است؛ پاسخها
  `cache_time=0` دارند تا تاریخ کهنه به خورده نرسد.
- **ویرایش در محل**: فشردن دکمهٔ رویداد، همان پیام را ویرایش میکند بهجای اینکه
  هر بار پیام تازهای بفرستد.
- **منوی دستورها**: فهرست دستورها با توضیح فارسی کنار جعبه ورودی ظاهر میشود.
- **دکمه منو**: با `WEB_APP_URL` یا `--menu-url` دکمهٔ ثابت تقویم را باز میکند؛
  بدون آدرس، به حالت پیشفرض `commands` برمیگردد تا لینک مرده باز نشود.
- **دیپ‌لینک**: `/start next`، `/start subscribe`، `/start ev_<id>` و مانند آن
  مستقیم به همان صفحه می‌روند.
- **دکمه‌های رنگی و کپی**: دکمه‌های اصلی `style` دارند (پشتیبانی تلگرام و بله) و
  `/ics` دکمهٔ «کپی لینک تقویم» (`copy_text`) نشان می‌دهد.
- `setMyCommands` و `setChatMenuButton` تنها روی آداپتر تلگراماند؛ بله پارامتر
  ناشناخته دریافت نمیکند.

---

## ۶. اضافه کردن پیامرسان یا تغییر رفتار

- هر پیامرسان یک فایل در `src/sacebot/messaging/` است که از `Adapter` ارثبری میکند.
- سپس آنرا در `messaging/__init__.py` اضافه کنید و نامش را در `ADAPTERS` بگذارید.
- ایتا یکطرفه است (`EitaaAdapter` فقط `send_message` دارد) — آنرا «بلندگو» ببینید نه دستیار.

---

## ۷. امنیت

- `.env` و `state/` در `.gitignore`اند؛ توکنها فقط در env / GitHub Secrets.
- `/broadcast` محدود به `ADMIN_IDS` است.
- وب هوک فقط با `WEBHOOK_SECRET` کار میکند.
- دادههای مینیاپ با HMAC-SHA256 مطابق مستندات بله (`WebAppData`) اعتبارسنجی میشوند.
- خطاها بهگونهای چاپ میشوند که توکن در لاگها نمایان نشود.

---

## ۸. تست

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 -m compileall -q src
python3 scripts/verify-live.py          # حلقهٔ کامل، بدون توکن
```

۱۵۶ تست: تقویم شمسی، انتخاب رویداد، یادآورها، وب‌هوک، اعتبارسنجی `initData`،
فید `.ics` (تا‌خوردن اکتتی، فرار کاراکترها، تبدیل UTC، `VALARM`)، مسیرهای دستورها،
اشتراک موضوعی، پنل مدیریت، قرارداد سیم‌کشی پیام‌رسان و قفل‌شدن یادآور.

۱۴ تست از آنها (`tests/test_telegram_bot_api.py`) قابلیتهای Bot API تلگرام را
با شکل دقیق درخواست میسنجند: inline mode، منوی دستورها، دکمه منو، ویرایش در محل
و `answerWebAppQuery`.

۲۵ تست از این‌ها مخصوص **تلگرام به‌عنوان یک کانال کامل** است
(`tests/test_telegram_channel.py`، `tests/test_verify_live_transport.py`):
پذیرفتن `TELEGRAM_BOT_TOKEN` در کنار `TELEGRAM_TOKEN`، ساخت آداپتر از تنظیمات،
کنارِ هم کار کردن بله و تلگرام، رد شدن کانال بدون توکن بدون آنکه کانال اصلی را
بخواباند، تجزیهٔ `message` و `callback_query` و `edited_message`، و ورودی
`/webhook/telegram` با هدر بومی `X-Telegram-Bot-Api-Secret-Token`.

### حلقهٔ پیام را واقعاً بسنجید — `scripts/verify-live.py`

تست‌ها شبکه را stub می‌کنند، پس هیچ‌کدام نمی‌توانند بگویند ربات **می‌تواند** با بله حرف
بزند یا نه. این اسکریپت همان حلقهٔ واقعی را می‌بندد:

```
آپدیت بله → وب‌هوک واقعی روی سوکت → بررسی secret → dispatcher → adapter → API بله
```

بدون توکن اجرا می‌شود: یک API جعلی بله جای `tapi.bale.ai` می‌نشیند و هر درخواست را
ثبت می‌کند؛ ۲۷ بررسی (ورودی وب‌هوک، `/subscribe`، callback، `/mytracks`، یادآور واقعی
با قفل ضدتکرار، `/stop`، `calendar.ics`، `/health`، `/admin`، شکل درخواست‌ها و
نشت‌نکردن توکن). با توکن:

```bash
# توکن را در محیط یا .env بگذارید، سپس:
BALE_TOKEN=...      python3 scripts/verify-live.py --live
TELEGRAM_TOKEN=...  python3 scripts/verify-live.py --live --adapter telegram
```

`--chat` لازم نیست: chat id از `getUpdates` پیدا می‌شود. اگر `WEBHOOK_BASE_URL` و
`WEBHOOK_SECRET` تنظیم شده باشند، ورودی وب‌هوک عمومی هم آزموده می‌شود.

پیش از جست‌وجوی chat، یک بررسی **حمل‌ونقل** انجام می‌شود که هیچ پیامی نمی‌فرستد:
آداپتر به chat id ساختگی `1` پیام می‌دهد و انتظار رد شدن دارد. نوع خطا مهم است —
`chat not found` یعنی POST و بدنه‌اش خوانده شد؛ `chat_id is empty` یعنی همان باگ
`GET` برگشته است. این تفاوت همان چیزی است که تست نمی‌تواند ببیند.

این اسکریپت در اولین اجرا یک باگ واقعی پیدا کرد: همهٔ فراخوانی‌ها به‌صورت `GET` با
بدنهٔ JSON می‌رفتند و API بله `chat_id` و `text` را نادیده می‌گرفت؛ یعنی هیچ پیامی
واقعاً ارسال نمی‌شد. حالا `_call` صریحاً `POST` می‌فرستد، و همین اصلاح با API
واقعی هم تأیید شد: پاسخ دیگر `chat_id is empty` نیست.

---

## ۹. محدودیتهای شناختهشده

- ایتا از طریق eitaayar فقط ارسال به کانال را پوشش میدهد؛ ربات تعاملی ایتا نیست.
- الگوریتم شمسی برای سالهای ۱۲۰۶–۱۴۹۸ شمسی معتبر است (پوشش کامل کار انجمن).
- **تحویل واقعی به یک chat هنوز اثبات نشده — برای هیچ‌کدام از دو پیام‌رسان.**
  آنچه با توکن واقعی تلگرام سنجیده شد (۲۰۲۶-۱۲-۰۹): توکن معتبر است (`getMe`)،
  API در دسترس است، و `sendMessage` واقعاً بدنه را می‌خواند — به chat id ساختگی
  پاسخ `chat not found` آمد، نه `chat_id is empty`. یعنی فرض «پارامترها نادیده
  گرفته می‌شوند» دیگر برقرار نیست. اما `getUpdates` خالی بود: تا کسی به ربات
  `/start` ندهد chat id وجود ندارد، پس «پیام رسید» هنوز اندازه‌گیری نشده است.
  برای بستن این مورد: به ربات پیام بدهید و `--live` را دوباره اجرا کنید، یا با
  `--chat <id>` یک مقصد مشخص بدهید. تا آن زمان این مورد باز است — نه تأییدشده.
- ایتا عمداً دست نخورد: API مستندش `GET` با query است، برخلاف بله و تلگرام.
- سند تحقیقاتی اصلی (`کوتاه و ساده (ELI5)(1).md`) دستنخورده نگه داشته شده است؛ این README پیادهسازی است، نه جایگزین آن.

جزئیات معماری: `docs/architecture.md` · تحویل به دبیر بعدی: `docs/handover-fa.md`

## The shared programme feed (`sace-api`)

`config/events.json` holds what the association typed. The build deadline, the
release and each circle session also live in `sace-api`, which the hub and the
roadmaps read. Keeping a second copy here is how a corrected deadline reaches the
website and stays wrong in the chat.

So the bot can read that feed instead of retyping it:

```bash
export SACE_API_URL="https://sace-api.<subdomain>.workers.dev/v1/calendar.ics"
sacebot programme            # merge the feed with local events and print them
sacebot programme --url file:///path/to/sace.ics   # offline, from a checkout
```

- The feed is iCalendar, so `sacebot.api` parses `VEVENT`/`DTSTART`/`SUMMARY`/
  `CATEGORIES` and maps each event onto the existing `Event` model. No new
  dependency: `unittest` covers it with inline ICS text and `file://` URLs.
- **UIDs are preserved.** Re-emitting a shared event keeps its upstream UID, so a
  student subscribed to both feeds sees one entry that updates, not two copies of
  the same milestone.
- **Local wins a clash**, and the clash is reported: a date an organiser typed is
  a decision; a feed is a copy of one.
- An unreadable feed is an error, never a guess — a chat that says the feed is
  broken is better than a chat that announces the wrong deadline.
- `sacebot export-ics` folds the same feed into the published `web/calendar.ics`,
  reading it **before** writing: if the feed is unreachable the command fails and
  the previous calendar stays published. All-day milestones are written as
  `DTSTART;VALUE=DATE`, so a deadline is an all-day entry rather than a
  90-minute meeting at midnight.
- The feed's English `CATEGORIES` slugs are translated on the way in (`deadline`
  → مهلت), because every string a student reads from this bot is Persian.
