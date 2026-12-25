# نگاشت فرم به request_v2

ریشه Extra Vars فقط یک کلید request_v2 دارد. ردیف‌های جدول را به صورت آرایه واقعی بفرستید. Booleanها را به رشته تبدیل نکنید. شماره نسخه را رشته نگه دارید.

| محدوده | مسیر | کاربرد |
|---|---|---|
| عمومی | api_version | '2.0' |
| عمومی | request.project_name و request.execution_mode | نام پروژه و plan یا apply |
| عمومی | request.preflight | live پیش‌فرض است. offline فقط برای plan مجاز است |
| عمومی | request.requested_by و request.change_ticket | اطلاعات اختیاری ثبت درخواست |
| عمومی | connection.ansible_user و connection.privilege_mode | root با direct_root یا کاربر دارای sudo با sudo |
| عمومی | operations_policy.fail_on_unassigned_operation | پیش‌فرض true، تخصیص‌های بلااستفاده شناسایی‌شده را خطا می‌کند |
| عمومی | operations_policy.fail_on_partial_execution | پیش‌فرض true، خطای جزئی پس از انتشار گزارش باعث شکست Job می‌شود |
| هر سرور | targets[].target_ip و hostname.mode | IP یکتا؛ manual با value، generated همراه generate-hostname، یا existing بدون تغییر نام |
| هر سرور | targets[].operations و stack | فهرست عملیات و سرویس سازگار با HA و مانیتورینگ |
| هر سرور | targets[].server_description | برای عملیات کنترلر لازم است |
| هر سرور | targets[].profiles.monitoring | ارجاع به شناسه profiles.monitoring[] |
| هر سرور | targets[].topology | ha_group و ha_role مطابق عضویت در گروه |
| گروه | topology.ha_groups[] | id، service، members.master و members.backup، تنظیمات keepalived و synchronization |
| مشترک | storage_profiles[] | id و volume_groups قابل استفاده در چند سرور |
| هر سرور | storage_plans[] | برای عملیات lvm یک رکورد با target_ip و تعریف مستقیم یا profile و overrides |
| عمومی | security | apply_acknowledgement برای Apply، sshconfig_acknowledgement برای update-sshconfig حتی در Plan، lvm_wipe_acknowledgement فقط ثبت سیاست |

جدول Target را بر اساس target_ip، جدول HA و Monitoring را بر اساس id و جدول Storage Plan را بر اساس target_ip به‌روز کنید. الگوهای مشترک Storage در storage_profiles نگهداری می‌شوند. نمونه ساختار تو در تو در awx-storage-plan.yml موجود است. selected_operations و server_roles و bootstrap_plan_only را ارسال نکنید.

وضعیت هر سرور در bootstrap_results شامل target_ip، status، operations و errors است. وضعیت‌های اصلی PLANNED، SUCCESS، SKIPPED، FAILED، PARTIAL_FAILURE و VALIDATION_FAILED هستند. برای ارزیابی تغییرات LVM از storage_actions و changed عملیات استفاده کنید. جزئیات پروکسی و OpenResty در دو راهنمای مجزا آمده است.
