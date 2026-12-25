# راهنمای اجرا

عملیات کنترلر generate-hostname و update-sshconfig هستند. برای تغییر نام سیستم set-hostname را انتخاب کنید. عملیات دیگر شامل ad-realm-join، lvm، install-nginx، install-openresty، install-haproxy، install-redis، app_server، keepalived، lsyncd و یکی از zabbix-config-base، zabbix-config-for-nginx، zabbix-config-for-openresty یا zabbix-config-for-haproxy است.

## مجوزها

در AWX دسترسی تغییر Template و Extra Vars را محدود کنید. ورودی فرم را به request_v2 محدود کنید. کاربران مجاز به اجرای Plan نباید بتوانند با تغییر ورودی، مجوز Apply بگیرند. برای اعمال این جداسازی، مجوزها و مرحله تأیید Workflow را در AWX تنظیم کنید. پلی‌بوک هویت تأییدکننده را احراز نمی‌کند. برای Apply هر سه مقدار request.execution_mode برابر apply، request.preflight برابر live و security.apply_acknowledgement برابر true لازم‌اند. از Check Mode استفاده نکنید.

Credentialهای مربوط به هر عملیات را جدا از Machine Credential با تزریق متغیر محیطی تأمین کنید.

| عملیات | متغیرهای محیطی |
|---|---|
| کنترلر | CONTROLLER_HOST، CONTROLLER_OAUTH_TOKEN، GITLAB_SSH_KEY_FILE |
| عضویت دامنه | AD_JOIN_USER، AD_JOIN_PASS |
| مانیتورینگ | ZABBIX_URL، ZABBIX_USER، ZABBIX_PASSWORD، ZABBIX_PROXY_MAP_JSON، ZABBIX_PROXY_MONITORING_HOSTS_JSON |

## Storage

روی مقصد Python سازگار، lvm2، util-linux با خروجی JSON، ابزارهای mount و ابزار فایل‌سیستم مانند xfsprogs و e2fsprogs را از قبل فراهم کنید. برای توسعه، ابزارهای رشد فایل‌سیستم نیز لازم‌اند. قبل از تست شناسه دیسک را مستقل از نام کوتاه آن بررسی کنید. نبود امضا به تنهایی خالی بودن دیسک را ثابت نمی‌کند.

- برای هر IP یک Plan مستقل بسازید. در حالت مستقیم volume_groups را داخل همان Plan قرار دهید. در حالت مشترک، profile را تعیین و physical_volumes را در overrides.volume_groups با کلید نام VG تنظیم کنید. چند Profile را در یک Plan ادغام نکنید.
- در هر VG اندازه ثابت مانند 1G را قبل از 100%FREE قرار دهید. فقط یک LV در پایان هر VG می‌تواند باقی‌مانده را مصرف کند. برای رشد LV موجود، allow_extend را روی همان LV برابر true بگذارید. بدون آن 100%FREE اندازه موجود را نگه می‌دارد. کوچک‌سازی مجاز نیست. برای XFS هنگام رشد، mount فعال لازم است.
- فقط دیسک یا پارتیشن آماده و خالی یا PV متعلق به همان VG را بدهید. دیسک پارتیشن‌دار به عنوان کل دیسک، PV بدون مالک، امضای ناسازگار، LV غیرفعال یا غیرخطی و مقصد mount متعارض پذیرفته نمی‌شوند. LV قبلی بدون فایل‌سیستم خودکار فرمت نمی‌شود. مجوز wipe حتی با فعال‌سازی فیلد مربوط صادر نمی‌شود.
- بررسی فقط‌خواندنی library/bootstrap_storage.py ابزارهای pvs، vgs، lvs، lsblk، wipefs -n، blkid و findmnt را بدون Shell فراخوانی می‌کند. قبل از تغییر، وضعیت با بررسی اولیه همان Job مقایسه می‌شود. Plan پیشین برای Apply قفل ایجاد نمی‌کند.
- تغییرات را community.general.lvg، community.general.lvol، community.general.filesystem و ansible.posix.mount انجام می‌دهند. PVهای اضافه حفظ می‌شوند. ظرفیت قبل از ساخت VG برآورد و پس از آن با extent واقعی محاسبه می‌شود. اندازه LV به عدد مطلق تبدیل می‌شود. فرمت صرفاً روی LV تازه‌ساخته و تأییدشده در همان اجرا انجام می‌شود.
- برای هر سرور اجرای هم‌زمان را متوقف کنید. خطای میانه Apply می‌تواند بخشی از منابع را باقی بگذارد. پیش از تلاش مجدد وضعیت واقعی VG، LV، فایل‌سیستم و fstab را بررسی کنید. بازگشت خودکار وجود ندارد.

## آزمایش اختیاری

فایل tests/integration/live_storage.py با آرگومان‌های --ip و --blank-disk و مسیر پایدار /dev/disk/by-id/... به صورت پیش‌فرض Plan زنده می‌گیرد. فقط روی ماشین دورریختنی با دیسک اختصاصی خالی، افزودن --commit-to-disposable-lab ذخیره‌سازی واقعی ایجاد می‌کند، دوباره Apply می‌گیرد و نبود تغییر جدید را بررسی می‌کند. این تست منابع را پاک نمی‌کند. هویت دیسک و قابلیت حذف کل ماشین آزمایشگاهی را پیش از اجرا تأیید کنید.
