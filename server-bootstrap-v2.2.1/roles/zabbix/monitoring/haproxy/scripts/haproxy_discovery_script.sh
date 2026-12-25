#!/bin/bash
exec /usr/bin/python3.10 /etc/zabbix/scripts/uri-monitoring/zbx_haproxy_uri_stats.py --discover-response
