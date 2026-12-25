#!/usr/bin/env bash
set -euo pipefail

DOMAIN_UPPER="BMI.NET"
DOMAIN_LOWER="bmi.net"

DCS=("192.168.90.2" "192.168.90.3" "192.168.90.5")
OU_DN='OU=Linux Servers,OU=Sadad Servers,DC=BMI,DC=Net'

JOIN_USER="${AD_JOIN_USER:-linuxjoiner}"
JOIN_PASS="${AD_JOIN_PASS:?AD_JOIN_PASS environment variable is required}"

# گروه‌های مجاز برای دسترسی sudo و ورود SSH
SUDO_GROUPS=("linux-sudoers" "noc-sudoers")
TEST_USER="emamjome"

export DEBIAN_FRONTEND=noninteractive

log() { echo "[$(date -Is)] $*"; }

require_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    echo "This script must be run as root." >&2
    exit 1
  fi
}

install_packages() {
  log "Installing required packages..."
  apt-get update -y
  apt-get install -y \
    realmd \
    sssd sssd-tools \
    adcli \
    samba-common-bin \
    krb5-user \
    packagekit \
    libnss-sss libpam-sss libsss-sudo \
    oddjob oddjob-mkhomedir \
    dnsutils
}

safe_enable_pam_modules() {
  log "Ensuring PAM and SSH configs are optimized..."
  pam-auth-update --enable mkhomedir >/dev/null 2>&1 || true
  pam-auth-update --enable sss >/dev/null 2>&1 || true

  # جلوگیری از معطل شدن لاگین در SSH
  sed -i 's/^#*UseDNS.*/UseDNS no/' /etc/ssh/sshd_config 2>/dev/null || true
  sed -i 's/^#*GSSAPIAuthentication.*/GSSAPIAuthentication no/' /etc/ssh/sshd_config 2>/dev/null || true
  systemctl restart sshd 2>/dev/null || systemctl restart ssh 2>/dev/null || true
}

fix_nsswitch_ubuntu() {
  log "Configuring /etc/nsswitch.conf..."
  cat > /etc/nsswitch.conf <<'NSS_EOF'
passwd:         sss files systemd
group:          sss files systemd
shadow:         sss files 
gshadow:        files sss

hosts:          files dns myhostname
networks:       files

protocols:      db files
services:       db files sss
ethers:         db files
rpc:            db files

netgroup:       nis sss

sudoers:        files sss
automount:      files sss
NSS_EOF
}

cleanup_before_join() {
  log "Cleaning up old realm/sssd data..."
  systemctl stop sssd 2>/dev/null || true
  realm leave "${DOMAIN_UPPER}" --verbose 2>/dev/null || true
  realm leave "${DOMAIN_LOWER}" --verbose 2>/dev/null || true
  rm -f /etc/krb5.keytab || true
  rm -f /etc/sssd/sssd.conf || true
  rm -rf /var/lib/sss/db/* /var/lib/sss/mc/* 2>/dev/null || true
}

join_realm() {
  log "Joining domain with realm..."
  printf '%s' "${JOIN_PASS}" | realm join "${DOMAIN_UPPER}" \
    --user="${JOIN_USER}" \
    --computer-ou="${OU_DN}" \
    --verbose
}

sssd_config_postjoin() {
  log "Configuring sssd.conf with restricted SSH access..."
  
  # اتصال المان‌های آرایه با کاما برای simple_allow_groups
  local allowed_groups_csv
  allowed_groups_csv="$(IFS=,; echo "${SUDO_GROUPS[*]}")"

  cat > /etc/sssd/sssd.conf <<EOF
[sssd]
domains = bmi.net
config_file_version = 2
# For Ubuntu
services = nss
# For RHEL or CentOS
#services = nss, pam

[pam]
offline_credentials_expiration = 30

[domain/bmi.net]
id_provider = ad
auth_provider = ad
access_provider = simple
simple_allow_groups = linux-sudoers,noc-sudoers
ad_gpo_access_control = permissive
chpass_provider = ad
ldap_id_mapping = True
use_fully_qualified_names = False
fallback_homedir = /home/ad_%u
default_shell = /bin/bash
dyndns_update = false
dyndns_refresh_interval = 86400
dyndns_update_ptr = false
cache_credentials = True
EOF

  chown root:root /etc/sssd/sssd.conf
  chmod 600 /etc/sssd/sssd.conf
}

setup_sudoers() {
  log "Configuring sudoers files for authorized domain groups..."
  for grp in "${SUDO_GROUPS[@]}"; do
    local sudoers_file="/etc/sudoers.d/${grp}"
    local tmp_file="${sudoers_file}.tmp"

    log "Setting up sudo privilege for %${grp}..."
    echo "%${grp} ALL=(ALL) ALL" > "${tmp_file}"
    chmod 0440 "${tmp_file}"

    if visudo -c -f "${tmp_file}"; then
      mv -f "${tmp_file}" "${sudoers_file}"
      log "Sudoers file validated and installed: ${sudoers_file}"
    else
      log "ERROR: Sudoers syntax invalid for %${grp}. Discarding."
      rm -f "${tmp_file}"
    fi
  done
}

register_dns_nsupdate() {
  log "Registering dynamic DNS using Kerberos Machine Account..."
  local raw_host
  raw_host="$(hostname -s)"

  local cur_host="${raw_host,,}"
  local cur_host_upper="${raw_host^^}"

  local primary_ip
  primary_ip="$(ip route get "${DCS[0]}" 2>/dev/null | grep -oP 'src \K\S+' || hostname -I | awk '{print $1}')"

  local machine_principal="${cur_host_upper}\$@${DOMAIN_UPPER}"
  log "Authenticating machine principal: ${machine_principal}"

  if kinit -k "${machine_principal}"; then
    log "Sending DNS update for ${cur_host}.${DOMAIN_LOWER} -> ${primary_ip}..."
    nsupdate -g <<DNS_EOF || true
server ${DCS[0]}
zone ${DOMAIN_LOWER}
update delete ${cur_host}.${DOMAIN_LOWER}. A
update add ${cur_host}.${DOMAIN_LOWER}. 3600 A ${primary_ip}
send
DNS_EOF
  else
    log "WARNING: kinit failed for ${machine_principal}. Trying default keytab entry..."
    kinit -k || true
  fi
}

restart_sssd_wait() {
  log "Restarting sssd..."
  systemctl restart sssd || true

  local i=0
  while ! systemctl is-active --quiet sssd; do
    sleep 1
    i=$((i+1))
    if [[ $i -ge 20 ]]; then
      log "WARNING: sssd is taking too long."
      journalctl -u sssd --no-pager -n 50 || true
      break
    fi
  done
  sleep 3
}

tests() {
  log "=== Tests ==="
  systemctl is-active sssd || true
  id "${TEST_USER}" || true

  for grp in "${SUDO_GROUPS[@]}"; do
    log "Testing group retrieval: ${grp}"
    getent group "${grp}" || true
  done

  local raw_host
  raw_host="$(hostname -s)"
  local cur_host="${raw_host,,}"

  log "Testing DNS lookup from DC: ${DCS[0]}"
  nslookup "${cur_host}.${DOMAIN_LOWER}" "${DCS[0]}" || true
}

main() {
  require_root
  install_packages
  safe_enable_pam_modules
  fix_nsswitch_ubuntu
  cleanup_before_join
  join_realm
  sssd_config_postjoin
  setup_sudoers
  restart_sssd_wait
  register_dns_nsupdate
  tests
}

main "$@"
