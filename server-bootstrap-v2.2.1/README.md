# Server Bootstrap 2.2.1 برای تست در AWX

نسخه قرارداد ورودی ۲٫۰ است. ورودی عملیاتی Job فقط `request_v2` است؛ در اجرای AnsibleForms، هویت سرور-تولیدشده `ansibleforms_user.username` نیز برای audit در اولویت است. نمونه‌ها با Plan آفلاین شروع می‌شوند و برای اجرای مستقیم روی سرور واقعی تنظیم نشده‌اند.

1. محتوای پوشه Server-Bootstrap-V2 را در ریشه پروژه Git قرار دهید تا AWX فایل ansible.cfg و پوشه‌های library و plugins را پیدا کند. وابستگی‌های requirements.yml و requirements.txt را در Execution Environment نصب کنید.
2. در یک Job Template آزمایشی، Playbook را روی bootstrap-v2.yml و Job Type را روی Run قرار دهید. Job Tags، Skip Tags و Limit خالی باشند. Privilege Escalation روی Template خاموش باشد. گروه srvb_v21 را از قبل نسازید.
3. محتوای کامل awx-storage-plan.yml را در Extra Variables بگذارید. برای دو سرور، هرکدام دو VG، سه PV و سه LV تعریف شده است. هر دو از یک Profile استفاده می‌کنند. انتظار می‌رود دو نتیجه PLANNED بگیرید. این مرحله ظرفیت دیسک‌ها را بررسی نمی‌کند.
4. روی سرورهای آزمایشی، IP و مسیر دیسک‌ها را با مقادیر واقعی جایگزین کنید. ترجیحاً از /dev/disk/by-id استفاده کنید. Machine Credential و known_hosts را در محیط اجرا آماده کنید. فقط preflight را به live تغییر دهید و دوباره Plan بگیرید. storage_actions هر میزبان را بازبینی کنید.
5. Apply را فقط روی محیط آزمایشگاهی و با مجوز اجرا کنید. قبل از آن بخش Storage در docs/OPERATIONS.md را بخوانید. تأیید کاربر جایگزین مجوز AWX یا پشتیبان‌گیری نیست.

برای تست محلی از ریشه پروژه در محیط آماده اجرا کنید.

```bash
ansible-playbook -i localhost, bootstrap-v2.yml -e @awx-storage-plan.yml
python tests/run.py --full
```

نمونه‌های دیگر در awx-extra-vars-v2-example.yml و awx-openresty-plan.yml قرار دارند. جزئیات معماری، متغیرها، عملیات و نتایج تست در docs آمده است. فرم سازگار V4.5.8.27 به صورت فایل YAML جداگانه ارائه می‌شود. تغییرات V2.2.1 و قرارداد مسیرها در docs/V2.2.1-FA.md آمده‌اند.

## V2.2.3
See [opt-in LVM data migration and recovery](docs/V2.2.3-MIGRATION.md).
