#!/usr/bin/env python3

import subprocess
import sys
import json
import re

def clean_offset(offset):
    """تمیز کردن مقدار offset برای استخراج عدد صحیح"""
    match = re.search(r'([-+]?\d+)', offset)  # استفاده از regex برای استخراج عدد
    return match.group(0) if match else "0"  # برگشت به صورت رشته

def main(command, peer_ip=None):
    # دستور Chrony
    cmd = ["chronyc", "sources", "-h"]

    try:
        # اجرای دستور و دریافت خروجی
        pout = subprocess.check_output(cmd, stderr=subprocess.STDOUT, universal_newlines=True)
    except subprocess.CalledProcessError as e:
        print(f"Error executing chronyc command: {e.output}", file=sys.stderr)
        sys.exit(1)

    # پردازش خروجی
    data = []
    for line in pout.splitlines():
        line = line.strip()
        # بررسی اینکه آیا خط شامل داده‌های معتبر است
        if line and line[0] in ['^', '*', '+', '~', '-']:
            parts = line.split()
            if len(parts) >= 9:  # اطمینان از اینکه حداقل نه بخش داریم
                peer = parts[1]  # IP address
                stratum = parts[2]  # Stratum
                offset = clean_offset(parts[6])  # Offset در ستون ششم
                jitter = re.search(r'\+/-\s*(\d+)', line)
                jitter_value = jitter.group(1) if jitter else "0"  # مقدار jitter

                # محاسبه Delay به صورت مستقیم
                delay_value = 2 * float(offset)  # محاسبه Delay
                # اضافه کردن هر سرور به داده
                data.append({
                    "{#PEER}": peer,
                    "{#STRATUM}": stratum,
                    "{#DELAY}": f"{delay_value}",  # مقدار Delay فقط عدد
                    "{#OFFSET}": offset,
                    "{#JITTER}": jitter_value
                })

    # پردازش بر اساس دستور
    if command == "discovery":
        discovery_data = [{"{#PEER}": item["{#PEER}"], "{#STRATUM}": item["{#STRATUM}"]} for item in data]
        print(json.dumps({"data": discovery_data}, ensure_ascii=False))
    elif command == "stratum":
        if peer_ip:
            for item in data:
                if item["{#PEER}"] == peer_ip:
                    print(item["{#STRATUM}"])
                    return
            print("Peer not found.")
    elif command == "delay":
        print(calculate_metric(peer_ip, data, metric="delay"))
    elif command == "offset":
        print(calculate_metric(peer_ip, data, metric="offset"))
    elif command == "jitter":
        print(calculate_metric(peer_ip, data, metric="jitter"))
    else:
        print("Invalid command.")

def calculate_metric(peer_ip, data, metric):
    for item in data:
        if item["{#PEER}"] == peer_ip:
            if metric == "delay":
                offset_value = clean_offset(item["{#OFFSET}"])
                # بررسی وجود علامت '+' یا '-' و تبدیل به عدد
                if offset_value.startswith('+'):
                    offset_value = offset_value[1:]  # حذف علامت '+'
                elif offset_value.startswith('-'):
                    offset_value = offset_value  # علامت '-' باقی بماند
                else:
                    offset_value = '+' + offset_value  # اگر بدون علامت باشد، '+' اضافه می‌شود
                # فقط عدد بدون واحد برگردانده می‌شود
                return str(2 * float(offset_value))  # به فرمت عددی
            return item[f"{{#{metric.upper()}}}"]
    return "Peer not found."

if __name__ == "__main__":
    if len(sys.argv) < 2 or len(sys.argv) > 3:
        print("Usage: chrony-peers.py command [peer_ip]")
        sys.exit(1)

    command = sys.argv[1]
    peer_ip = sys.argv[2] if len(sys.argv) == 3 else None
    main(command, peer_ip)
