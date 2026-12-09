<img src="https://frontend-cdn.perplexity.ai/_agi_assets/marketing/hub/brand/logos/2026-10-21/perplexity-horizontal-lockup-offblack.png" style="height:48px;margin-right:32px"/>

## کوتاه و ساده (ELI5)

برای یک انجمن علمی، **ربات بله** بهترین انتخاب اصلی است. این ربات تقریباً همان API تلگرام را دارد و برای کاربران داخل ایران بدون فیلترشکن در دسترس است. ایتا را فقط برای **ارسال خودکار اعلان به کانال** کنار آن بگذار. تلگرام را اگر اعضا استفاده می‌کنند، به‌عنوان کانال دوم نگه دار. برای حالت بدون هاست، از یک **Cron مبتنی بر GitHub Actions** یا یک سرویس سرورلس ایرانی استفاده کن (توضیحش پایین‌تر آمده).

تصویر ذهنی: تلگرام یک «پست‌خانه‌ی کامل» است. بله همان پست‌خانه را با کمی تفاوت دارد. ایتا بیشتر یک «صندوق ارسال یک‌طرفه» است.

## مقایسه زیرساخت

| ویژگی | تلگرام | بله | ایتا (ایتایار) |
| :-- | :-- | :-- | :-- |
| شکل API | Bot API کامل | شبیه تلگرام؛ دارای getUpdates و setWebhook و دکمه‌های inline و رسانه و پرداخت درون‌برنامه‌ای | آدرس به شکل `eitayar.ir/api/TOKEN/METHOD` |
| دریافت پیام کاربر | webhook و polling | webhook و polling | مستندات رسمی فقط getMe و sendMessage و sendDocument را نشان می‌دهند |
| کتابخانه‌ها | بسیار زیاد | python-bale-bot و SDK برای PHP | چند پکیج کوچک مثل eitaapy |
| مناسب برای | هر نوع ربات | ربات تعاملی (دستور، منو، یادآوری) | فقط انتشار اعلان در کانال یا گروه |
| پیام زمان‌بندی‌شده | با کد خودت | با کد خودت | زمان‌بندی ارسال از طریق ایتایار پشتیبانی می‌شود |

نکته‌ی مهم این است که ایتایار یک **ربات تعاملی کامل نیست**. باید ربات ایتا را مثل یک بلندگو ببینی، نه مثل یک دستیار که با کاربر گفتگو می‌کند. برای نظر قطعی درباره‌ی محدودیت‌ها، مستندات رسمی هر سرویس را هم ببین. من فقط مستندات و کتابخانه‌های متن‌باز را بررسی کردم.

## مسیر پیشنهادی (بدون هاست)

**معماری ساده:**

1. تقویم رویدادها را در یک Google Sheet یا یک فایل JSON/CSV در GitHub نگه دار.
2. یک اسکریپت کوچک (Python یا JS) بنویس. این اسکریپت رویدادهای نزدیک را می‌خواند و با `sendMessage` به کانال بله و ایتا می‌فرستد.
3. این اسکریپت را با **GitHub Actions** (زمان‌بندی cron) هر روز یا هر ساعت اجرا کن. هیچ سرور و هاستی لازم نیست.

این روش برای «اطلاع‌رسانی و یادآوری» کاملاً کافی است، چون اینجا ربات لازم نیست به پیام کاربر جواب بدهد.

**اگر دستور تعاملی می‌خواهی** (مثل `/events` یا `/remind`):

- از webhook استفاده کن. بله setWebhook دارد ، پس یک تابع سرورلس با آدرس HTTPS کافی است.
- در تلگرام الگوی رایج، Cloudflare Workers است. webhook را با یک درخواست setWebhook تنظیم می‌کنند .
- نکته‌ی مهم: سرویس‌های خارجی مثل Cloudflare برای بله معمولاً کار می‌کنند. ولی بله باید بتواند به آدرس تو برسد و تو هم باید بتوانی به API بله برسی. قبل از تصمیم نهایی، این را عملی تست کن، چون من اتصال واقعی را آزمایش نکردم.
- polling (getUpdates) به یک پردازش همیشه‌روشن نیاز دارد و برای حالت بدون هاست مناسب نیست. این روش بیشتر برای توسعه و تست است .


## نقشه‌ی راه چهارمرحله‌ای

1. یک ربات در بله بساز، توکن را بگیر و اسکریپت ارسال پیام به کانال را بنویس.
2. اسکریپت را با GitHub Actions زمان‌بندی کن (توکن‌ها را در Secrets بگذار، نه در کد).
3. ایتایار را اضافه کن تا همان پیام به کانال ایتا هم برود.
4. فقط در صورت نیاز، webhook و دستورهای تعاملی را روی یک تابع سرورلس بیاور.

یک سؤال که مسیر را دقیق‌تر می‌کند: اعضای انجمن بیشتر کدام پیام‌رسان را استفاده می‌کنند؟ اگر بیشتر بله است، فقط مرحله‌های ۱ و ۲ را انجام بده.

<span style="display:none">[^1_1][^1_10][^1_11][^1_12][^1_13][^1_14][^1_15][^1_2][^1_3][^1_4][^1_5][^1_6][^1_7][^1_8][^1_9]</span>

<div align="center">⁂</div>

[^1_1]: https://github.com/usermp/eitaayar

[^1_2]: https://community.cloudflare.com/t/send-an-image-to-telegram-with-cloudflare-workers/118043

[^1_3]: https://docs.python-bale-bot.ir/en/v2.4.5/api.html

[^1_4]: https://pypi.org/project/eitaapy/

[^1_5]: https://eitaayar.ir/assets/download/API_eitaayar.ir.pdf

[^1_6]: https://eitaa.com/et_dev/

[^1_7]: https://harnes.ir/en/docs/modules/eitaa/

[^1_8]: https://wordpress.org/plugins/mesora/

[^1_9]: https://github.com/ErfanVahabpour/Bale-Bot-SDK

[^1_10]: https://github.com/snakeying/GPT-Telegram-Worker

[^1_11]: https://pypi.org/project/Eitaabot/

[^1_12]: https://github.com/sparkssssssssss/cf-workers-telegram-bot/blob/master/README.md

[^1_13]: https://github.com/programmEverything/eitaaapi

[^1_14]: https://github.com/hamidrezafarzin/Telegram-Worker-Bot

[^1_15]: https://deepwiki.com/chyyynh/newsence/7-telegram-bot-worker


---

# منابع و سرویس دهنده های رایگان ایرانی رو بهم معرفی کن در این مورد ... ( من دوست دارم حتی وب اپ هم بزاریم اگه بله ساپورت میکنه ) ( واسه وب اپ تلگرام هم فکر کن ) ( منظورم از وب اپ یه چیز ریسپانسیو هست

بله از وب‌اپ (Mini App) پشتیبانی می‌کند و ساختارش شبیه Mini App تلگرام است. بنابراین یک وب‌اپ ریسپانسیو می‌تواند هم در بله و هم در تلگرام کار کند. در منابعی که پیدا کردم، یک هاست رایگان دائمی ایرانی با مشخصات روشن ندیدم. رایگان‌های ایرانی بیشتر «اعتبار اولیه» هستند.

## وب‌اپ در بله و تلگرام

- **بله:** مستندات رسمی روی docs.bale.ai/miniapp است. اسکریپت `https://tapi.bale.ai/miniapp.js` باید ابتدای `head` بیاید تا `window.Bale.WebApp` ساخته شود. متدهایی مثل `ready()`، `expand()`، `openLink()` و `addToHomeScreen()` و ارسال داده به ربات با `sendData` وجود دارد .
- **نکته‌ی نسخه‌ی وب بله:** هدر CSP سایت تو باید `frame-src` با مقدار `https://*.bale.ai` داشته باشد، وگرنه مینی‌اپ در نسخه‌ی وب باز نمی‌شود .
- **لینک مستقیم:** `https://ble.ir/<bot_username>?startapp=...` مینی‌اپ اصلی ربات را بدون شروع گفتگو باز می‌کند .
- **تلگرام:** اسکریپت `telegram-web-app.js` و شیء `window.Telegram.WebApp` را دارد. راه‌های باز کردن آن شامل دکمه‌ی کیبورد، دکمه‌ی inline، دکمه‌ی منو و لینک مستقیم است .

**راهکار پیشنهادی:** یک وب‌اپ ریسپانسیو معمولی (HTML/JS یا React/Vue) بساز. در کدش بررسی کن کدام شیء وجود دارد (`window.Bale?.WebApp` یا `window.Telegram?.WebApp`) و بر اساس آن رفتار کن. اگر هیچ‌کدام نبود، همان سایت در مرورگر عادی هم کار می‌کند. یک کد و یک دیپلوی برای هر سه محیط.

## سرویس‌دهنده‌های ایرانی

| سرویس | نکته |
| :-- | :-- |
| لیارا (liara.ir) | پلتفرم ابری ایرانی با هاست و سرور مجازی. گزارش‌های کانال رسمی‌اش از اعتبار اولیه‌ی رایگان برای کاربران جدید می‌گوید و این مبلغ در پست‌ها بین ۲۰۰ تا ۵۰۰ هزار تومان ذکر شده است. مبلغ فعلی را در سایت بررسی کن . |
| ایتایار (eitaayar.ir) | برای ارسال به کانال ایتا، نه میزبانی . |
| مستندات بله (docs.bale.ai) | مرجع رسمی ربات و مینی‌اپ . |
| نمونه‌ی ربات بله | مخزن نمونه در GitHub به نام baleSampleBotApp . |

درباره‌ی بقیه‌ی سرویس‌های ایرانی (مثل ابرآروان، فندق و...) در این جستجو چیزی تأییدشده پیدا نکردم و حدس نمی‌زنم. قبل از انتخاب، شرایط رایگان بودن را از سایت خودشان بخوان.

## پیشنهاد عملی

1. **فرانت وب‌اپ:** صفحه‌ی ایستا (تقویم رویدادها) را روی GitHub Pages یا Cloudflare Pages بگذار. ایستا و بدون سرور است. قبل از اتکا، دسترسی از داخل ایران را تست کن، چون ممکن است در شبکه‌های مختلف فرق کند.
2. **بک‌اند سبک:** اگر پایدارتر و داخلی می‌خواهی، یک سرویس کوچک روی لیارا با اعتبار اولیه اجرا کن.
3. **ربات:** همان طرح قبلی. اعلان‌ها با زمان‌بندی، و دکمه‌ی «باز کردن تقویم» که وب‌اپ را باز کند.

برای انتخاب بین «کاملاً رایگان و خارجی» و «داخلی با اعتبار محدود»، به من بگو دسترسی بدون فیلترشکن برای اعضا چقدر برایت حیاتی است.

<span style="display:none">[^2_1][^2_10][^2_11][^2_12][^2_13][^2_14][^2_15][^2_2][^2_3][^2_4][^2_5][^2_6][^2_7][^2_8][^2_9]</span>

<div align="center">⁂</div>

[^2_1]: https://liara.ir/blog/category/سرور-ابری/page/3/

[^2_2]: https://core.telegram.org/bots/webapps

[^2_3]: https://context7.com/websites/bale_ai

[^2_4]: https://liara.ir/blog/category/سرور-ابری/page/10/

[^2_5]: https://core.telegram.org/api/bots/webapps

[^2_6]: https://github.com/Telegram-Mini-Apps/telegram-apps

[^2_7]: https://habr.com/en/amp/publications/990338/

[^2_8]: https://t.me/s/liara_cloud?before=253

[^2_9]: https://metricgram.com/blog/telegram-mini-apps-guide

[^2_10]: https://woocommerce.com/document/telegram-mini-apps/

[^2_11]: https://liara.ir/blog/category/سرور-ابری/page/8/

[^2_12]: https://soheil-abadi.ir/en/projects/bale-mini-app

[^2_13]: https://dev.to/victorgold/telegram-mini-app-template-how-to-build-and-launch-faster-in-2025-gbc

[^2_14]: https://github.com/MohammadSadeghMehrafzoon/baleSampleBotApp

[^2_15]: https://github.com/ErfanVahabpour/Bale-Bot-SDK


---

## جواب کوتاه

یک «سازمان کوچک» از عامل‌ها بساز: **BMAD** برای برنامه‌ریزی و فرآیند، **ECC** برای مهارت‌ها و حفاظ‌های اجرایی، و چهار پنج MCP برای دسترسی به دنیای واقعی. کار را با یک **مصاحبه‌ی ۱۰ دقیقه‌ای** شروع کن تا نیازهای انجمن روشن شود.

## نقش هر ابزار

- **BMAD:** چهار مرحله دارد که هر مرحله سندی می‌سازد برای مرحله‌ی بعد. در مرحله‌ی پیاده‌سازی، کار «story به story» جلو می‌رود (`create-story`، `dev-story`، `code-review`) . نقش‌هایش PM و PO و UX و معمار و توسعه‌دهنده است . برای کارهای کوچک `quick-dev` هست .
- **ECC:** مجموعه‌ی متن‌باز از زیرعامل‌ها و مهارت‌ها (هر مهارت یک پوشه با `SKILL.md`) برای Claude Code و Codex و Cursor . مثلاً `/ecc:plan` عامل planner را صدا می‌زند ، و مهارت‌هایی مثل `deep-research`، `e2e-testing` و `documentation-lookup` (با Context7) دارد . تعداد دقیق عامل‌ها و مهارت‌ها بین نسخه‌ها فرق می‌کند، پس نسخه‌ی خودت را نصب کن و فهرستش را ببین.
- **MCPها:** منابع می‌گویند بیشتر توسعه‌دهنده‌ها فقط شش سرور لازم دارند: GitHub، Git، مستندات (Context7)، فایل‌سیستم، یک دیتابیس در حالت فقط‌خواندنی، و Playwright .


## گام صفر: مصاحبه

از عامل بخواه قبل از نوشتن کد، این‌ها را از تو بپرسد (BMAD این را با مرحله‌ی تحلیل/PRD پوشش می‌دهد):

1. اعضا کدام پیام‌رسان را بیشتر استفاده می‌کنند؟ بله، ایتا یا تلگرام؟
2. رویدادها را چه کسی و کجا وارد می‌کند؟ (Google Sheet، خود ربات، یا پنل ادمین)
3. چه یادآورهایی لازم است؟ مثلاً ۲۴ ساعت و ۱ ساعت قبل از رویداد.
4. تقویم شمسی/میلادی؟ زبان فارسی و راست‌به‌چپ؟
5. چه کسی ربات را بعد از تو نگهداری می‌کند؟ (پایداری انجمن بعد از فارغ‌التحصیلی)
6. حریم خصوصی: ذخیره‌ی شناسه‌ی کاربران مجاز است؟
7. بودجه و محدودیت دسترسی بدون فیلترشکن.

خروجی مصاحبه یک PRD یک‌صفحه‌ای است.

## نقشه‌ی خلاقانه‌ی عامل‌ها

| مرحله | عامل/ابزار | خروجی |
| :-- | :-- | :-- |
| مصاحبه و PRD | BMAD PM + مهارت مصاحبه | سند نیازها |
| معماری | BMAD معمار + `architect` در ECC | طرح بدون سرور (GitHub Actions + مینی‌اپ) |
| UX | BMAD UX | طرح ریسپانسیو و راست‌به‌چپ |
| کد | `bmad-build` یا `dev-story` | کد و تست |
| کنترل | `code-review` + security reviewer | تأیید یا درخواست تغییر |
| تست مرورگر | Playwright MCP | تست مینی‌اپ در موبایل و دسکتاپ |
| مستندات | Context7 | مستندات به‌روز بله و تلگرام |
| انتشار | GitHub MCP | issueها، PRها، Actions |

ایده‌های خلاقانه:

- **عامل «سفیر بله/تلگرام/ایتا»:** یک لایه‌ی adapter که یک پیام را به هر سه قالب می‌فرستد، تا اضافه کردن پیام‌رسان جدید فقط یک فایل باشد.
- **«سند تحویل انجمن»:** عامل در پایان یک راهنمای یک‌صفحه‌ای فارسی برای دبیر بعدی می‌نویسد.
- **عامل نقش‌دار مخالف (red team):** یک زیرعامل که فقط دنبال خرابی می‌گردد: منطقه‌ی زمانی، تقویم شمسی، قطعی API.
- **داشبورد سلامت:** یک Action که هر روز بررسی می‌کند توکن‌ها و ارسال‌ها سالم‌اند.


## ایمنی مهم

- فقط MCPهای رسمی را نصب کن و ابتدا GitHub را در حالت فقط‌خواندنی بگذار .
- توکن بله و ایتا را هرگز در پرامپت یا مخزن نگذار؛ فقط در GitHub Secrets.
- منابع من درباره‌ی MCP یا مهارت اختصاصی برای بله و ایتا چیزی نشان ندادند. برای این دو، عامل باید مستقیم از `docs.bale.ai` و مستندات ایتایار بخواند و از مخازن نمونه‌ی بله الگو بگیرد.


## راه‌اندازی در یک نگاه

1. ابزار عامل (مثلاً Claude Code) را نصب کن، سپس BMAD و ECC را.
2. سه MCP را اضافه کن: GitHub، Context7، Playwright.
3. فایل `AGENTS.md` یا `CLAUDE.md` بنویس: هدف، محدودیت «بدون هاست»، فارسی بودن، و قاعده‌ی «هیچ راز در کد نباشد».
4. مصاحبه، PRD، معماری، سپس story به story جلو برو.

برای اینکه نقشه را دقیق‌تر کنم: از کدام ابزار عامل استفاده می‌کنی (Claude Code، Cursor، Codex یا چیز دیگر)؟

<span style="display:none">[^3_1][^3_10][^3_11][^3_12][^3_13][^3_14][^3_15][^3_16][^3_17][^3_18][^3_19][^3_2][^3_20][^3_3][^3_4][^3_5][^3_6][^3_7][^3_8][^3_9]</span>

<div align="center">⁂</div>

[^3_1]: http://docs.bmad-method.org/reference/workflow-map/

[^3_2]: https://docs.bmad-method.org/start/how-bmad-works/

[^3_3]: https://unpkg.com/bmad-buff-system@2.0.0/docs/user-guide.md

[^3_4]: https://github.com/tborys/BMAD/blob/main/docs/user-guide.md

[^3_5]: https://docs.bmad-method.org/explanation/build/

[^3_6]: https://github.com/kevlingo/BMAD-METHOD

[^3_7]: https://github.com/samseclog/bmad-method/blob/main/docs/user-guide.md

[^3_8]: https://awesomeclaude.ai/everything-claude-code

[^3_9]: https://github.com/VKostenc/ECC-Everything-Claude-Code

[^3_10]: https://www.datacamp.com/tutorial/everything-claude-code

[^3_11]: https://github.com/AiAgencyNow/ECC-Everything-Claude-Code

[^3_12]: https://github.com/elainesmithburkel-code/everything-claude-code

[^3_13]: https://ecc.tools/

[^3_14]: https://github.com/utechnext/Everything-Claude-Code-ECC

[^3_15]: https://scrimba.com/articles/best-mcp-servers-for-developers-2026/

[^3_16]: https://travis.media/blog/best-mcp-servers-developers/

[^3_17]: https://scalar.com/learn/mcp/mcp-server-examples

[^3_18]: https://interfere.com/guides/best-mcp-servers

[^3_19]: https://theaiengineering.com/articles/best-mcp-servers

[^3_20]: https://www.wearefounders.uk/best-mcp-servers-for-developers-in-2026-10-worth-installing/


---

## ۲۰ مهارت برای تصمیم‌گیری عامل

عامل باید برای هر مورد خودش تصمیم بگیرد که لازم است یا نه. موارد دارای ارجاع در منابع ECC یا BMAD هستند. بقیه پیشنهاد خودم هستند و در منابع نیامده‌اند.

**فرآیند (BMAD)**

1. `create-epics-and-stories`: شکستن نیازها به کارهای قابل اجرا
2. `sprint-planning`: راه‌اندازی پیگیری پروژه، فقط یک بار
3. `create-story` و `dev-story`: آماده‌سازی و پیاده‌سازی هر story
4. `code-review`: تأیید کیفیت یا درخواست تغییر
5. `correct-course`: مدیریت تغییر بزرگ وسط کار
6. `quick-dev`: برای اصلاح‌های کوچک بدون برنامه‌ریزی کامل
7. `bmad-qa-generate-e2e-tests`: تولید تست سرتاسری
8. `bmad-retrospective`: مرور بعد از هر epic

**مهارت‌های ECC**
9\. `deep-research`: پژوهش چندمنبعی با ذکر منبع
10\. `documentation-lookup`: مستندات به‌روز از طریق Context7
11\. `e2e-testing`: تست با Playwright
12\. `eval-harness`: توسعه‌ی مبتنی بر ارزیابی
13\. `architect`: تصمیم‌های معماری و مقیاس‌پذیری
14\. `code-reviewer`: بازبینی کیفیت و امنیت
15\. `build-error-resolver`: رفع خطاهای بیلد
16\. `a11y-architect`: دسترس‌پذیری WCAG برای وب‌اپ
17\. `agent-introspection-debugging`: اشکال‌زدایی رفتار خود عامل

**مهارت‌های پیشنهادی من (دامنه‌ی این پروژه)**
18\. `persian-rtl-i18n`: متن فارسی، راست‌به‌چپ، ارقام فارسی. ECC یک بازبین مشابه برای متن بنگالی دارد ، پس عامل می‌تواند الگویش را برای فارسی تقلید کند.
19\. `jalali-calendar-timezone`: تبدیل شمسی/میلادی و منطقه‌ی زمانی تهران، برای یادآورها
20\. `secrets-and-rate-limit-hygiene`: نگهداری توکن‌ها در Secrets، تکرار با تأخیر در خطای API، و جلوگیری از ارسال تکراری

## ۷ MCP برای تصمیم‌گیری عامل

| MCP | کاربرد در این پروژه | یادداشت |
| :-- | :-- | :-- |
| GitHub | مخزن، issue، PR و اجرای Actions زمان‌بندی‌شده | سرور رسمی؛ ابتدا فقط‌خواندنی |
| Context7 | مستندات به‌روز کتابخانه‌ها | فقط مستندات عمومی |
| Playwright | تست مینی‌اپ ریسپانسیو در مرورگر | ساخته‌ی مایکروسافت، اجرای محلی |
| Cloudflare | دیپلوی Pages یا Workers برای وب‌اپ و webhook | سرور راه‌دور با OAuth |
| Git | تاریخچه و شاخه‌ها به‌صورت محلی | جزو شش سرور پایه |
| Filesystem | خواندن و نوشتن فایل‌های پروژه | جزو شش سرور پایه |
| Google Calendar | خواندن یا ساخت رویداد و خروجی ICS برای تقویم انجمن | پیشنهاد من؛ در منابع بالا نیامده و باید جدا بررسی شود |

برای بله و ایتا MCP یا مهارت مخصوصی در منابعم ندیدم. عامل باید مستقیم از مستندات رسمی بله و ایتایار کار کند. دیتابیس را عمداً کنار گذاشتم، چون با Google Sheet یا یک فایل JSON در مخزن شروع می‌کنی. اگر بعداً دیتابیس لازم شد، یک سرور دیتابیس را فقط‌خواندنی اضافه کن .

