#!/usr/bin/env python3
# Read-only Nginx/OpenResty discovery and Zabbix sender. Python 3 standard library only.
from __future__ import print_function
import os, re, sys, json, time, socket, struct, hashlib, subprocess, shutil, glob, shlex
import urllib.request, urllib.error, ssl
from urllib.parse import urlsplit

CONFIG = '/etc/zabbix/scripts/nginx-monitoring/config.json'
GLOBAL_CODES = [200, 201, 202, 204, 301, 302, 304, 400, 401, 403, 404, 412, 424, 499, 500, 502, 503, 504]
URI_CODES = [200, 201, 204, 301, 302, 304, 400, 401, 403, 404, 429, 499, 500, 502, 503, 504]


def load_config():
    try:
        with open(CONFIG, 'r') as f:
            return json.load(f)
    except Exception:
        return {}


def log(msg):
    print('[nginx-auto-monitor] ' + str(msg), file=sys.stderr)


def tokenize_nginx(text):
    """Small lexer: preserves quoted directive arguments and ignores comments."""
    tokens, buf = [], []
    quote, escaped, comment = None, False, False
    for ch in text:
        if comment:
            if ch == '\n':
                comment = False
            continue
        if quote:
            if escaped:
                buf.append(ch); escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == quote:
                tokens.append(''.join(buf)); buf = []; quote = None
            else:
                buf.append(ch)
            continue
        if ch in ('"', "'"):
            if buf:
                tokens.append(''.join(buf)); buf = []
            quote = ch
        elif ch == '#':
            if buf:
                tokens.append(''.join(buf)); buf = []
            comment = True
        elif ch in '{};':
            if buf:
                tokens.append(''.join(buf)); buf = []
            tokens.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append(''.join(buf)); buf = []
        else:
            buf.append(ch)
    if buf:
        tokens.append(''.join(buf))
    return tokens


def parse_nginx_config(text):
    tokens = tokenize_nginx(text)
    stack, args, directives = [], [], []
    server_counter = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == ';':
            if args:
                directives.append((tuple(stack), args[:]))
            args = []
        elif tok == '{':
            if args:
                name = args[0]
                if name == 'server':
                    server_counter += 1
                    label = 'server#%d' % server_counter
                else:
                    label = name + (' ' + ' '.join(args[1:]) if len(args) > 1 else '')
                stack.append((name, label, args[1:]))
                # Preserve empty blocks (notably `location /path {}`) for LLD.
                directives.append((tuple(stack), ['__block__']))
            args = []
        elif tok == '}':
            if args:
                directives.append((tuple(stack), args[:]))
                args = []
            if stack:
                stack.pop()
        else:
            args.append(tok)
        i += 1
    return directives


def find_binary_and_args(cfg):
    # A configured service is authoritative. Never fall through to the other daemon.
    if cfg.get('service') in ('nginx', 'openresty'):
        exe = cfg.get('nginx_binary', '')
        config = cfg.get('nginx_config', '')
        if not (os.path.isabs(exe) and os.path.isabs(config)):
            return None, [], ''
        opts = ['-c', config]
        try:
            proc = subprocess.run([exe] + opts + ['-T'], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, universal_newlines=True, timeout=30)
            if proc.returncode == 0 and '# configuration file ' in proc.stdout:
                return exe, opts, proc.stdout
        except (OSError, subprocess.SubprocessError):
            pass
        return exe, opts, ''

    candidates = []
    for proc in glob.glob('/proc/[0-9]*/cmdline'):
        try:
            raw = open(proc, 'rb').read().replace(b'\x00', b' ').decode('utf-8', 'ignore').strip()
            if ('nginx: master process' in raw or 'openresty' in raw.lower()) and raw:
                try:
                    title = raw.split('master process', 1)[1].strip() if 'master process' in raw else raw
                    argv = shlex.split(title)
                    # Preserve the active master process binary and its -c/-p/-g options.
                    opts, j = [], 0
                    while j < len(argv):
                        if argv[j] in ('-c', '-p', '-g') and j + 1 < len(argv):
                            opts.extend([argv[j], argv[j+1]]); j += 2
                        else:
                            j += 1
                    exe = argv[0]
                    if not os.path.isabs(exe):
                        exe = shutil.which(exe) or exe
                    candidates.append((exe, opts))
                except Exception:
                    pass
        except Exception:
            pass
    if cfg.get('nginx_binary'):
        candidates.insert(0, (cfg['nginx_binary'], []))
    for name in ('nginx', '/usr/sbin/nginx', '/usr/local/nginx/sbin/nginx',
                 '/usr/local/openresty/nginx/sbin/nginx', 'openresty'):
        path = shutil.which(name) if not os.path.isabs(name) else name
        if path and os.path.exists(path):
            candidates.append((path, []))
    seen = set()
    for exe, opts in candidates:
        key = (exe, tuple(opts))
        if key in seen or not os.path.exists(exe):
            continue
        seen.add(key)
        try:
            p = subprocess.run([exe] + opts + ['-T'], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, universal_newlines=True, timeout=30)
            if 'configuration file' in p.stdout or p.returncode == 0:
                return exe, opts, p.stdout
        except Exception:
            continue
    return None, [], ''


def extract_config_dump(output):
    # nginx -T emits diagnostics and then the concatenated active configuration.
    lines = []
    in_config = False
    for line in output.splitlines():
        if line.startswith('# configuration file '):
            in_config = True
            continue
        if in_config:
            lines.append(line)
    return '\n'.join(lines) if lines else output


def discover_servers(directives):
    """Build vhost metadata from the effective nginx -T directive stream."""
    formats = {}
    for ctx, a in directives:
        if a[0] == 'log_format' and len(a) >= 3:
            fmt_parts = [x for x in a[2:] if not x.startswith('escape=')]
            formats[a[1]] = ' '.join(fmt_parts)

    servers = {}
    http_logs = []
    for ctx, a in directives:
        server = next((b for b in reversed(ctx) if b[0] == 'server'), None)
        if a[0] == 'access_log' and len(a) >= 2 and a[1] != 'off':
            fmt = a[2] if len(a) >= 3 and not a[2].startswith('if=') else 'combined'
            entry = {'path': a[1], 'format': fmt}
            if server:
                servers.setdefault(server[1], {'names': [], 'listens': [], 'logs': [], 'stubs': [], 'locations': []})
                servers[server[1]]['logs'].append(entry)
            else:
                http_logs.append(entry)
        elif server and a[0] == 'server_name':
            servers.setdefault(server[1], {'names': [], 'listens': [], 'logs': [], 'stubs': [], 'locations': []})
            servers[server[1]]['names'].extend([x for x in a[1:] if x != '_'])
        elif server and a[0] == 'listen':
            servers.setdefault(server[1], {'names': [], 'listens': [], 'logs': [], 'stubs': [], 'locations': []})
            servers[server[1]]['listens'].append(' '.join(a[1:]) if len(a) > 1 else '80')
        elif server and a[0] == 'stub_status':
            loc = next((b for b in reversed(ctx) if b[0] == 'location'), None)
            if loc:
                servers.setdefault(server[1], {'names': [], 'listens': [], 'logs': [], 'stubs': [], 'locations': []})
                servers[server[1]]['stubs'].append(loc[2][-1] if loc[2] else '/')

    # Locations are block contexts in the parsed directive tree. Only literal URI
    # prefixes/exact locations are suitable for deterministic endpoint discovery.
    for ctx, a in directives:
        server = next((b for b in reversed(ctx) if b[0] == 'server'), None)
        loc = next((b for b in reversed(ctx) if b[0] == 'location'), None)
        if not server or not loc:
            continue
        args = list(loc[2] or [])
        path = args[-1] if args else ''
        modifier = args[0] if len(args) > 1 else ''
        if modifier in ('~', '~*', '=') and len(args) > 1:
            path = args[-1]
        if not path.startswith('/') or '$' in path or re.search(r'[()|]', path):
            continue
        item = {'path': path, 'modifier': modifier}
        if a[0] == 'proxy_pass' and len(a) > 1:
            item['proxy_pass'] = a[1]
        elif a[0] == 'fastcgi_pass' and len(a) > 1:
            item['fastcgi_pass'] = a[1]
        bucket = servers.setdefault(server[1], {'names': [], 'listens': [], 'logs': [], 'stubs': [], 'locations': []})
        if item not in bucket['locations']:
            bucket['locations'].append(item)

    for sid, s in servers.items():
        if not s['logs']:
            s['logs'] = list(http_logs)
        if not s['names']:
            s['names'] = ['localhost']
        s['primary'] = s['names'][0]
        if not s['listens']:
            s['listens'] = ['80']
        for entry in s['logs']:
            entry['format_text'] = formats.get(entry['format'], '')
            entry['server_name'] = s['primary']
    return servers, formats


def format_regex(fmt):
    if not fmt:
        fmt = '$remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent "$http_referer" "$http_user_agent"'
    parts = re.split(r'(\$[a-zA-Z_][a-zA-Z0-9_]*)', fmt)
    pattern, fields, idx = '', {}, 0
    for part in parts:
        if not part:
            continue
        if part.startswith('$'):
            name = part[1:]
            group = 'v%d' % idx; idx += 1
            pattern += '(?P<' + group + '>.*?)'
            fields[name] = group
        else:
            pattern += re.escape(part)
    try:
        return re.compile('^' + pattern + '$'), fields
    except re.error:
        return None, fields


def normalize_uri_path(path):
    """Collapse per-request numeric and UUID path segments to stable placeholders."""
    if not isinstance(path, str) or not path:
        return None
    path = path.split('?', 1)[0] or '/'
    if not path.startswith('/'):
        path = '/' + path
    uuid_re = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$')
    segments = []
    for segment in path.split('/'):
        if segment.isdigit() or uuid_re.match(segment):
            segments.append('{id}')
        else:
            segments.append(segment)
    normalized = '/'.join(segments)
    return normalized or '/'


def parse_request_uri(fields):
    raw = fields.get('request') or fields.get('uri') or fields.get('request_uri') or fields.get('document_uri')
    if not raw:
        return None
    if ' ' in raw:
        raw = raw.split(' ', 2)[1]
    try:
        path = urlsplit(raw).path or '/'
    except Exception:
        path = raw.split('?', 1)[0] or '/'
    return normalize_uri_path(path)


def service_id(server_name, uri):
    # Stable, Zabbix-key-safe identifier; no commas, brackets, quotes or spaces.
    host = re.sub(r'[^A-Za-z0-9_.-]+', '_', server_name)[:48] or 'unknown'
    slug = re.sub(r'[^A-Za-z0-9]+', '_', uri.strip('/')).strip('_')[:32] or 'root'
    token = hashlib.sha256(uri.encode('utf-8')).hexdigest()[:20]
    return host + '__' + slug + '__' + token


def resolve_log_path(path, prefix):
    if path == 'stderr' or path == 'syslog' or path.startswith('syslog:') or '$' in path:
        return None
    if not os.path.isabs(path):
        path = os.path.join(prefix or '/etc/nginx', path)
    return os.path.normpath(path)


def detect_master_process(cfg=None):
    if cfg and cfg.get('service') in ('nginx', 'openresty'):
        try:
            return subprocess.run(['systemctl', 'is-active', '--quiet', cfg['service'] + '.service'],
                                  timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    for proc in glob.glob('/proc/[0-9]*/cmdline'):
        try:
            raw = open(proc, 'rb').read().replace(b'\x00', b' ').decode('utf-8', 'ignore')
            if 'master process' in raw.lower():
                return True
        except Exception:
            continue
    return False


def extract_config_files(output):
    paths = []
    for line in output.splitlines():
        match = re.match(r'^# configuration file (.+):$', line.strip())
        if match and match.group(1) not in paths:
            paths.append(match.group(1))
    return paths


def binary_version(exe):
    if not exe:
        return ''
    try:
        proc = subprocess.run([exe, '-v'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=10)
        return (proc.stdout + proc.stderr).strip().splitlines()[0]
    except Exception:
        return ''


def make_discovery(cfg):
    exe, opts, output = find_binary_and_args(cfg)
    if not output:
        if not exe and not detect_master_process(cfg) and not cfg.get('nginx_binary'):
            return {'servers': {}, 'formats': {}, 'binary': None, 'version': '',
                    'running': False, 'config_files': [], 'status': 'not_detected', 'error': None}
        return {'servers': {}, 'formats': {}, 'binary': exe, 'version': '',
                'running': detect_master_process(cfg), 'config_files': [],
                'status': 'configuration_unavailable', 'error': 'Could not execute nginx/openresty -T'}
    dump = extract_config_dump(output)
    directives = parse_nginx_config(dump)
    servers, formats = discover_servers(directives)
    prefix = cfg.get('nginx_prefix') or '/etc/nginx'
    # Best-effort prefix from active master process options.
    for i, opt in enumerate(opts[:-1]):
        if opt == '-p':
            prefix = opts[i+1]
    for sid, server in servers.items():
        names = server['names'] or ['localhost']
        server['primary'] = names[0]
        logs = []
        for entry in server['logs']:
            p = resolve_log_path(entry['path'], prefix)
            if p and p not in [x['path'] for x in logs]:
                entry['path'] = p
                logs.append(entry)
        server['logs'] = logs
    return {'servers': servers, 'formats': formats, 'binary': exe,
            'version': binary_version(exe), 'running': detect_master_process(cfg),
            'config_files': extract_config_files(output), 'error': None}


def read_stub_status(url, cfg, host_header=None, timeout=3):
    try:
        headers = {'User-Agent': 'zabbix-nginx-monitor/1.0'}
        if host_header:
            headers['Host'] = host_header
        login, passwd = cfg.get('stats_username', ''), cfg.get('stats_password', '')
        if login and passwd:
            import base64
            headers['Authorization'] = 'Basic ' + base64.b64encode((login + ':' + passwd).encode()).decode('ascii')
        req = urllib.request.Request(url, headers=headers)
        context = ssl._create_unverified_context()
        with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
            lines = r.read().decode('utf-8', 'replace').splitlines()
        # Active connections: N; server accepts handled requests; Reading/Writing/Waiting
        active = int(re.search(r':\s*(\d+)', lines[0]).group(1))
        a, h, rqs = [int(x) for x in re.findall(r'\d+', lines[2])[:3]]
        reading, writing, waiting = [int(x) for x in re.findall(r'\d+', lines[3])[:3]]
        return {'active_connections': active, 'accepted_connections': a,
                'handled_connections': h, 'handled_requests': rqs,
                'header_reading': reading, 'body_reading': writing,
                'keepalive_connections': waiting}
    except Exception as e:
        log('stub_status unavailable at %s: %s' % (url, e))
        return {}


def stub_urls(discovery, cfg):
    if cfg.get('stat_url'):
        return [(cfg['stat_url'], None)]
    result = []
    for s in discovery.get('servers', {}).values():
        if not s.get('stubs'):
            continue
        listen = s.get('listens', ['80'])[0]
        hostport = listen.split()[0]
        if hostport in ('80', 'default_server'):
            host, port, scheme = '127.0.0.1', '80', 'http'
        elif hostport == '443':
            host, port, scheme = '127.0.0.1', '443', 'https'
        elif ':' in hostport:
            host, port = hostport.rsplit(':', 1); scheme = 'https' if 'ssl' in listen else 'http'
            if host in ('*', '0.0.0.0', '[::]', '::', ''): host = '127.0.0.1'
        else:
            host, port, scheme = '127.0.0.1', hostport, 'https' if 'ssl' in listen else 'http'
        for loc in s['stubs']:
            path = loc if loc.startswith('/') else '/' + loc
            result.append(('%s://%s:%s%s' % (scheme, host, port, path), s.get('primary')))
    return list(dict.fromkeys(result))


def sender(metrics, cfg):
    if not metrics:
        return True
    host = cfg.get('zabbix_server', '127.0.0.1')
    port = int(cfg.get('zabbix_port', 10053))
    zhost = cfg.get('zabbix_hostname') or socket.gethostname().split('.')[0]
    data = []
    for key, value, clock in metrics:
        data.append({'host': zhost, 'key': key, 'value': value, 'clock': int(clock or time.time())})
    body = json.dumps({'request': 'sender data', 'data': data}, separators=(',', ':')).encode('utf-8')
    packet = b'ZBXD\x01' + struct.pack('<Q', len(body)) + body
    try:
        s = socket.create_connection((host, port), timeout=5)
        s.sendall(packet)
        hdr = b''
        while len(hdr) < 13:
            part = s.recv(13-len(hdr))
            if not part: break
            hdr += part
        if len(hdr) != 13 or not hdr.startswith(b'ZBXD\x01'):
            raise RuntimeError('Invalid Zabbix sender response header')
        length = struct.unpack('<Q', hdr[5:])[0]
        resp = b''
        while len(resp) < length:
            part = s.recv(length-len(resp))
            if not part: break
            resp += part
        s.close()
        answer = json.loads(resp.decode('utf-8'))
        if answer.get('response') != 'success':
            raise RuntimeError(str(answer))
        return True
    except Exception as e:
        log('sender failed: %s' % e)
        return False


def state_dir(cfg):
    p = cfg.get('state_dir', '/var/lib/zabbix/nginx-monitoring')
    os.makedirs(p, mode=0o750, exist_ok=True)
    return p


def load_state(path):
    try:
        with open(path, 'r') as f: return json.load(f)
    except Exception: return {}


def atomic_json(path, obj):
    tmp = path + '.tmp.%d' % os.getpid()
    with open(tmp, 'w') as f:
        json.dump(obj, f, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def tail_fingerprint(path, offset, length=256):
    if offset <= 0:
        return ''
    try:
        with open(path, 'rb') as f:
            start = max(0, int(offset) - length)
            f.seek(start)
            return hashlib.sha256(f.read(max(0, int(offset) - start))).hexdigest()
    except Exception:
        return ''


def _normalise_uri(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    try:
        value = urlsplit(value).path or '/'
    except Exception:
        value = value.split('?', 1)[0] or '/'
    if '$' in value:
        return None
    return normalize_uri_path(value)


def configured_registry(discovery, cfg):
    """Seed LLD from literal config locations and existing AWX Survey inputs."""
    result = {}
    for server in discovery.get('servers', {}).values():
        vhost = server.get('primary') or 'nginx'
        locations = server.get('locations', [])
        # A server block without explicit locations still represents a service;
        # model its implicit default route as '/' for the existing URI LLD contract.
        if not locations:
            locations = [{'path': '/'}]
        log_entry = next((entry for entry in server.get('logs', [])
                          if entry.get('format_text') or entry.get('path')), {})
        log_format = log_entry.get('format', '')
        log_format_text = log_entry.get('format_text', '')
        for loc in locations:
            uri = _normalise_uri(loc.get('path'))
            if not uri:
                continue
            sid = service_id(vhost, uri)
            result[sid] = {
                'uri': uri, 'server': vhost, 'logfile': log_entry.get('path', ''),
                'format': log_format, 'format_text': log_format_text,
                'has_request_time': '$request_time' in log_format_text,
                'source': 'nginx-config'
            }

    # The existing Survey variables are passed through config.json; no new
    # AWX Survey fields are introduced. Accept both legacy list representations.
    survey_sets = []
    for key in ('survey_uris', 'survey_uri_mon'):
        value = cfg.get(key, [])
        if isinstance(value, list):
            survey_sets.extend(value)
    for item in survey_sets:
        if not isinstance(item, dict):
            continue
        supplied_id = str(item.get('uri_name') or '')
        uri = _normalise_uri(item.get('uri') or item.get('path') or (supplied_id if supplied_id.startswith('/') else None))
        if not uri and supplied_id:
            # Survey-defined labels are valid LLD entities even when they are not URI paths.
            uri = '/'
        if not uri:
            continue
        vhost = str(item.get('server_name') or item.get('server') or 'survey')
        sid = supplied_id if re.match(r'^[A-Za-z0-9_.-]{1,180}$', supplied_id) else service_id(vhost, uri)
        logfile = str(item.get('nginx_log_file_path') or item.get('logfile') or '')
        fmt = str(item.get('log_format') or item.get('format') or '')
        fmt_text = discovery.get('formats', {}).get(fmt, fmt if '$' in fmt else '')
        if logfile and not os.path.isabs(logfile):
            logfile = resolve_log_path(logfile, cfg.get('nginx_prefix') or '/etc/nginx') or ''
        result[sid] = {
            'uri': uri, 'server': vhost, 'logfile': logfile,
            'format': fmt, 'format_text': fmt_text,
            'has_request_time': '$request_time' in fmt_text or 'request_time=' in fmt_text,
            'source': 'awx-survey'
        }
    # Prefer AWX Survey IDs when the same URI is monitored
    # from the same access log. Keep separate log files independent.
    survey_pairs = {
        (item.get('logfile'), item.get('uri'))
        for item in result.values()
        if item.get('source') == 'awx-survey'
        and item.get('logfile') and item.get('uri')
    }

    for sid, item in list(result.items()):
        if (item.get('source') == 'nginx-config'
                and (item.get('logfile'), item.get('uri')) in survey_pairs):
            del result[sid]

    return result


def process_logs(discovery, cfg):
    root = state_dir(cfg)
    offsets_path = os.path.join(root, 'offsets.json')
    offsets = load_state(offsets_path)
    registry_path = os.path.join(root, 'discovery.json')
    registry = load_state(registry_path)

    # Reconcile previously discovered Nginx IDs with current Survey entries.
    # Remove only auto-generated IDs matching the same logfile and URI.
    configured = configured_registry(discovery, cfg)
    survey_pairs = {
        (item.get('logfile'), item.get('uri'))
        for item in configured.values()
        if item.get('source') == 'awx-survey'
        and item.get('logfile') and item.get('uri')
    }

    for sid, item in list(registry.items()):
        is_auto_id = (
            item.get('source') == 'nginx-config'
            or sid == service_id(
                item.get('server') or 'nginx',
                item.get('uri') or '/'
            )
        )
        if (is_auto_id
                and item.get('source') != 'awx-survey'
                and (item.get('logfile'), item.get('uri')) in survey_pairs):
            del registry[sid]

    # Configuration and Survey endpoints remain discoverable even before
    # the first access-log event. Previously discovered entries are retained.
    registry.update(configured)
    metrics = []
    global_counts = {str(c): 0 for c in GLOBAL_CODES}
    global_rps = {}
    uri_counts = {}
    next_offsets = dict(offsets)
    logs = {}
    for server in discovery.get('servers', {}).values():
        for entry in server.get('logs', []):
            path = entry['path']
            if path not in logs:
                logs[path] = dict(entry)
                continue
            current = logs[path]
            if current.get('format_text') != entry.get('format_text'):
                log('shared access log %s has multiple log_format definitions; using the first discovered format' % path)
                continue
            fmt = current.get('format_text') or ''
            if '$host' not in fmt and '$server_name' not in fmt and '$http_host' not in fmt:
                current['server_name'] = 'shared-vhosts'
    for item in registry.values():
        path = item.get('logfile')
        if path and path not in logs:
            logs[path] = {'path': path, 'format': item.get('format', ''),
                          'format_text': item.get('format_text', ''),
                          'server_name': item.get('server', 'survey')}
    for logpath, entry in logs.items():
        try:
            st = os.stat(logpath)
            key = hashlib.sha256(logpath.encode()).hexdigest()
            old = offsets.get(key, {})
            offset = int(old.get('offset', 0))
            if old.get('dev') != st.st_dev or old.get('ino') != st.st_ino or st.st_size < offset:
                offset = 0
            elif offset and old.get('tail_hash'):
                # Detect copytruncate even when the replacement file has the same size/inode.
                if tail_fingerprint(logpath, offset) != old.get('tail_hash'):
                    offset = 0
            regex, fields_map = format_regex(entry.get('format_text') or ('$remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent "$http_referer" "$http_user_agent"'))
            with open(logpath, 'r', errors='replace') as f:
                f.seek(offset)
                while True:
                    line = f.readline()
                    if not line: break
                    if regex:
                        match = regex.match(line.rstrip('\n'))
                        if not match: continue
                        vals = {name: match.group(group) for name, group in fields_map.items()}
                    else:
                        vals = {}
                    if not vals:
                        req_match = re.search(r'\"([^\"]+)\"', line)
                        status_match = re.search(r'\"\s+(\d{3})\s', line)
                        time_match = re.search(r'\brequest_time[= ]([0-9.]+)', line)
                        local_match = re.search(r'\[([^\]]+)\]', line)
                        uri_match = re.search(r'\b(?:uri|request_uri)=([^,\s]+)', line)
                        apm_status = re.search(r'\bstatus=(\d{3})\b', line)
                        apm_time = re.search(r'\brequest_time=([0-9.]+)', line)
                        if req_match: vals['request'] = req_match.group(1)
                        if uri_match: vals['uri'] = uri_match.group(1).strip('\"\'')
                        if status_match: vals['status'] = status_match.group(1)
                        if apm_status: vals['status'] = apm_status.group(1)
                        if time_match: vals['request_time'] = time_match.group(1)
                        if apm_time: vals['request_time'] = apm_time.group(1)
                        if local_match: vals['time_local'] = local_match.group(1)
                    code = vals.get('status')
                    if not code:
                        m = re.search(r'"\s+(\d{3})\s', line)
                        code = m.group(1) if m else None
                    if code and code.isdigit():
                        global_counts.setdefault(code, 0); global_counts[code] += 1
                    sec = None
                    tlocal = vals.get('time_local')
                    if tlocal:
                        try:
                            import datetime
                            dt = datetime.datetime.strptime(tlocal, '%d/%b/%Y:%H:%M:%S %z')
                            sec = int(dt.timestamp())
                        except Exception:
                            try: sec = int(time.mktime(time.strptime(tlocal.split()[0], '%d/%b/%Y:%H:%M:%S')))
                            except Exception: pass
                    if sec is None: sec = int(time.time())
                    global_rps[sec] = global_rps.get(sec, 0) + 1
                    uri = parse_request_uri(vals)
                    if uri:
                        # One discovered service per vhost + URI, with a stable key-safe name.
                        vhost = vals.get('host') or vals.get('server_name') or vals.get('http_host') or entry.get('server_name') or 'nginx'
                        survey_matches = [
                            candidate_sid
                            for candidate_sid, candidate in registry.items()
                            if candidate.get('source') == 'awx-survey'
                            and candidate.get('logfile') == logpath
                            and candidate.get('uri') == uri
                        ]

                        if len(survey_matches) == 1:
                            sid = survey_matches[0]
                        else:
                            sid = service_id(vhost, uri)

                        has_rt = '$request_time' in (entry.get('format_text') or '') or 'request_time=' in line

                        # Preserve the service source across log processing.
                        source = (
                            'awx-survey'
                            if len(survey_matches) == 1
                            else registry.get(sid, {}).get('source', 'log-discovered')
                        )

                        registry[sid] = {
                            'uri': uri,
                            'server': vhost,
                            'logfile': logpath,
                            'format': entry.get('format'),
                            'format_text': entry.get('format_text', ''),
                            'has_request_time': bool(has_rt),
                            'source': source
                        }
                        item = uri_counts.setdefault(sid, {'codes': {}, 'times': []})
                        if code and code.isdigit(): item['codes'][code] = item['codes'].get(code, 0) + 1
                        rt = vals.get('request_time')
                        if rt:
                            try: item['times'].append(float(rt))
                            except ValueError: pass
                new_offset = f.tell()
            associated_services = sorted(
                sid
                for sid, item in registry.items()
                if item.get('logfile') == logpath and item.get('uri')
            )
            next_offsets[key] = {'dev': st.st_dev, 'ino': st.st_ino, 'offset': new_offset,
                                 'size': st.st_size, 'service_ids': associated_services,
                                 'tail_hash': tail_fingerprint(logpath, new_offset),
                                 'path': logpath, 'updated': int(time.time())}
        except Exception as e:
            log('cannot read access log %s: %s' % (logpath, e))
    # Carry forward discovered URIs so LLD remains stable between requests.
    for sid in registry:
        uri_counts.setdefault(sid, {'codes': {}, 'times': []})
    # Global Nginx/OpenResty stub_status metrics.
    global_metrics = {}
    for url, host_header in stub_urls(discovery, cfg):
        global_metrics.update(read_stub_status(url, cfg, host_header))
    for key, value in global_metrics.items():
        metrics.append(('nginx[%s]' % key, value, None))
    for code, count in global_counts.items():
        metrics.append(('nginx[%s]' % code, count, None))
    # Preserve the existing one-second nginx[rps] history item; fill quiet seconds with zero.
    now = int(time.time())
    rps_samples = {clock: 0 for clock in range(now - 59, now + 1)}
    rps_samples.update(global_rps)  # retain older event timestamps when retrying after sender failure
    for clock, count in sorted(rps_samples.items()):
        metrics.append(('nginx[rps]', count, clock))
    # Per URI keys exactly match the existing Zabbix item-key contract.
    for sid, item in uri_counts.items():
        codes = item['codes']
        total = sum(codes.values())
        # Preserve the legacy template's existing 499 accounting semantics.
        c4 = sum(v for c, v in codes.items() if c.startswith('4') and c != '499')
        c5 = sum(v for c, v in codes.items() if c.startswith('5') or c == '499')
        for code in set(URI_CODES + [int(c) for c in codes if c.isdigit()]):
            metrics.append(('NginxUriStatus[%s,%s]' % (sid, code), codes.get(str(code), 0), None))
        metrics.extend([
            ('NginxUriStatus[%s,total]' % sid, total, None),
            ('NginxUriStatus[%s,4xx]' % sid, c4, None),
            ('NginxUriStatus[%s,5xx]' % sid, c5, None),
            ('NginxUriStatus[%s,5xx_ratio]' % sid, round((c5 * 100.0 / total), 4) if total else 0, None),
            ('NginxUriStatus[%s,207_ratio]' % sid, round((codes.get('207', 0) * 100.0 / total), 4) if total else 0, None),
        ])
        times = item['times']
        if registry.get(sid, {}).get('has_request_time'):
            avg = sum(times) / len(times) if times else 0
            metrics.append(('nginx_request_time[%s]' % sid, round(avg, 6), None))
    if sender(metrics, cfg):
        atomic_json(offsets_path, next_offsets)
        atomic_json(registry_path, registry)
        return True
    return False


def discover_output(kind, cfg):
    root = state_dir(cfg)
    registry = load_state(os.path.join(root, 'discovery.json'))
    rows = []
    for sid, item in sorted(registry.items()):
        if kind == 'response' and not item.get('has_request_time'):
            continue
        if kind == 'uri':
            rows.append({'{#URI_NAME}': sid})
        else:
            rows.append({'{#SERVICE}': sid, '{#LOGFILE}': item.get('logfile', '')})
    print(json.dumps({'data': rows}, ensure_ascii=False))


def main():
    cfg = load_config()
    if '--discover-uri' in sys.argv:
        discover_output('uri', cfg); return 0
    if '--discover-response' in sys.argv:
        discover_output('response', cfg); return 0
    # A single run discovers active config and processes all logs. Config is never modified.
    lock_path = os.path.join(state_dir(cfg), 'monitor.lock')
    try:
        import fcntl
        lock = open(lock_path, 'w')
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        log('another monitoring run is active; skipping')
        return 0
    discovery = make_discovery(cfg)
    if discovery.get('error'):
        log(discovery['error'])
        # Continue with Survey-only entities. No guessed config/log paths are used.
        discovery = {'servers': {}, 'formats': {}, 'binary': discovery.get('binary'),
                     'version': '', 'running': bool(discovery.get('running')),
                     'config_files': [], 'status': 'configuration_unavailable', 'error': None}
    atomic_json(os.path.join(state_dir(cfg), 'instance.json'), {
        'binary': discovery.get('binary') or '',
        'version': discovery.get('version') or '',
        'running': bool(discovery.get('running')),
        'status': discovery.get('status') or ('running' if discovery.get('running') else 'stopped'),
        'config_files': discovery.get('config_files', []),
        'servers': discovery.get('servers', {}),
        'formats': discovery.get('formats', {}),
        'updated': int(time.time())
    })
    if not discovery.get('servers'):
        log('No server blocks with access_log directives were discovered')
    return 0 if process_logs(discovery, cfg) else 1

if __name__ == '__main__':
    sys.exit(main())
