#!/usr/bin/env python3
import os
os.execv('/usr/bin/python3', ['/usr/bin/python3', '/etc/zabbix/scripts/nginx-monitoring/nginx_auto_monitor.py', '--discover-uri'])
