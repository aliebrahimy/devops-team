#!/usr/bin/env python3.10
import os
os.execv("/usr/bin/python3.10", ["/usr/bin/python3.10", "/etc/zabbix/scripts/uri-monitoring/zbx_haproxy_uri_stats.py", "--discover-uri"])
