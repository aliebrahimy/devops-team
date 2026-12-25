# اتصال فرم به مانیتورینگ OpenResty

فایل awx-openresty-plan.yml ورودی کامل دو سرور آزمایشی است. در AWX ورودی اصلی bootstrap-v2.yml را با Job Tags و Skip Tags خالی اجرا کنید. در AnsibleForms فقط request_v2 ارسال شود. پلی‌بوک selected_operations را محاسبه می‌کند.

| مسیر در request_v2 | مقدار |
|---|---|
| targets[].stack | openresty |
| targets[].operations[] | zabbix-config-for-openresty |
| targets[].profiles.monitoring | شناسه پروفایل، مثلاً web-monitoring |
| profiles.monitoring[].id | همان شناسه |
| profiles.monitoring[].type | openresty |
| profiles.monitoring[].openresty.uri_checks | فهرست، پیش‌فرض [] |
| topology.ha_groups[].service | openresty در صورت استفاده از HA |

برای نصب، install-openresty را جداگانه اضافه کنید. برای تنظیم مانیتورینگ روی سرویس موجود نیازی به نصب مجدد نیست. برای هر میزبان یک عملیات Zabbix بفرستید. در صورت ثبت میزبان، نام واقعی آن را در hostname.value وارد کنید یا از جریان تولید نام استفاده کنید. فقط با انتخاب set-hostname نام سیستم تغییر می‌کند.

نمونه ردیف URI برای قالب مدیریت‌شده به شکل زیر است. نام ستون nginx_log_file_path برای سازگاری حفظ شده است.

```yaml
openresty:
  uri_checks:
    - uri_name: /health
      nginx_log_file_path: logs/access.log
      log_format: bootstrap
```

برای میزبان دارای stack برابر openresty، عملیات قدیمی zabbix-config-for-nginx به عملیات جدید تبدیل می‌شود. پروفایل قدیمی نوع nginx و فیلد nginx.uri_checks هم پذیرفته می‌شوند. اگر هر دو بخش وجود داشته باشند، openresty.uri_checks اولویت دارد. در HA قدیمی، تنها وقتی هر دو عضو OpenResty باشند، service برابر nginx به openresty تبدیل می‌شود. مسیرهای سفارشی همگام‌سازی تغییر نمی‌کنند. این سازگاری مربوط به درخواست‌های V2 است. فرم‌هایی که فقط target_servers قدیمی می‌فرستند همچنان به تبدیل قرارداد ورودی نیاز دارند.

## تنظیمات اجرا

گزینه‌های زیر در متغیرهای مورد اعتماد Role یا پروژه قابل تنظیم‌اند. مسیر فایل اجرایی از جدول فرم خوانده نمی‌شود.

| متغیر | پیش‌فرض |
|---|---|
| openresty_monitor_binary | /usr/local/openresty/bin/openresty |
| openresty_monitor_prefix | /usr/local/openresty/nginx |
| openresty_monitor_config | /usr/local/openresty/nginx/conf/nginx.conf |
| openresty_monitor_status_url | خالی، تشخیص خودکار |
| nginx_monitor_binary | /usr/sbin/nginx |
| nginx_monitor_prefix | /etc/nginx |
| nginx_monitor_config | /etc/nginx/nginx.conf |
| nginx_monitor_status_url | مقدار stats_stat_url یا تشخیص خودکار |

سه مسیر OpenResty از openresty_prefix مشتق می‌شوند. برای نصب سفارشی، پیش از Apply تطابق مسیرها را کنترل کنید. اگر Binary انتخابی یا اجرای فرمان بررسی پیکربندی شکست بخورد، جمع‌آورنده به سرویس دیگر سوییچ نمی‌کند. وضعیت از واحد systemd همان سرویس خوانده می‌شود. کلیدها، قالب‌های Zabbix، مسیر اسکریپت و Cron مشترک‌اند. این طراحی برای یک سرویس منتخب در هر میزبان است.

openresty_manage_config به‌صورت پیش‌فرض false است. فعال‌کردن آن هنگام نصب، کانفیگ اصلی را با قالب پروژه جایگزین می‌کند. در این قالب، مسیر /stub_status به loopback محدود شده و متغیر request_time در لاگ ثبت می‌شود. گزینه openresty_stub_status_enabled فقط در همین قالب عمل می‌کند. برای سرویس موجود ابتدا دسترسی محلی به stub_status و وجود request_time در قالب لاگ واقعی را بررسی کنید. اگر نشانی قابل کشف نیست openresty_monitor_status_url را تعیین کنید. نمونه از پورت 8080 استفاده می‌کند. برای کانفیگ واقعی پورت و مسیرهای HA را با سرویس تطبیق دهید.

فیلد zabbix_add فقط اجازه ایجاد میزبان جدید را تعیین می‌کند. در حالت no هم پروکسی میزبان موجود بررسی و در صورت نیاز اصلاح می‌شود. راهنمای ZABBIX-PROXY-FA.md را ببینید.

## آزمون

با ansible-core 2.18.20، ورودی نمونه Nginx، نمونه جدید OpenResty و درخواست V2 قدیمی در حالت Plan اجرا شدند. در آزمون Apply جداگانه وظایف سیستم‌عامل و ارتباط‌های بیرونی با پاسخ آزمایشی جایگزین شدند. فایل‌های پیکربندی دو OpenResty و یک Nginx با Jinja پردازش شدند. سرویس واقعی، API و نصب روی سرور آزموده نشده‌اند. گزارش‌های SIMULATION مربوط به نسخه پایه‌اند.

```bash
python tests/validate_package.py
python tests/local_smoke.py
python tests/openresty.py
ansible-playbook -i localhost, bootstrap-v2.yml -e @awx-openresty-plan.yml
```
