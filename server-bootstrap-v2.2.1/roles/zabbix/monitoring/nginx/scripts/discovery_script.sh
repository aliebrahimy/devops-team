#!/bin/sh
exec /usr/bin/python3 /etc/zabbix/scripts/nginx-monitoring/nginx_auto_monitor.py --discover-response
