#!/usr/bin/env python3
# Compatibility entry point for the existing nginx.stats[*] UserParameter.
import os, sys
os.execv('/usr/bin/python3', ['/usr/bin/python3', '/etc/zabbix/scripts/nginx-monitoring/nginx_auto_monitor.py'] + sys.argv[1:])
