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

log() { echo "[$(date -Is)] $*"; }

require_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    echo "This script must be run as root." >&2
    exit 1
  fi
}

disable_subscription_manager() {
  local conf_file="/etc/yum/pluginconf.d/subscription-manager.conf"
  if [[ -f "${conf_file}" ]]; then
    log "Disabling subscription-manager plugin in DNF/YUM..."
    sed -i 's/^enabled=.*/enabled=0/' "${conf_file}"
    # اگر کلید enabled وجود نداشت اضافه شود
    grep -q "^enabled=" "${conf_file}" || sed -i '/^\[main\]/a enabled=0' "${conf_file}"
  fi
}

install_packages() {
  log "Installing required packages (RHEL/Rocky/Alma)..."
  dnf makecache -y || true
  dnf install -y --allowerasing \
    realmd \
    adcli \
    samba-common-tools \
    krb5-workstation \
    oddjob \
    oddjob-mkhomedir \
    bind-utils || true
}

fix_sssd_ldb_path() {
  log "Configuring systemd override for SSSD LDB_MODULES_PATH..."
  mkdir -p /etc/systemd/system/sssd.service.d/
  cat << 'EOF' > /etc/systemd/system/sssd.service.d/ldb_path.conf
[Service]
Environment="LDB_MODULES_PATH=/usr/lib64/ldb/modules/ldb:/usr/lib64/samba/ldb"
EOF
  systemctl daemon-reload
}

enable_sssd_profile_with_mkhomedir() {
  log "Enabling authselect profile (sssd + mkhomedir)..."
  if command -v authselect >/dev/null 2>&1; then
    authselect select sssd with-mkhomedir -f
    authselect apply-changes
  else
    log "WARNING: authselect not found; configuring pam_mkhomedir manually."
    if ! grep -q "pam_mkhomedir.so" /etc/pam.d/system-auth 2>/dev/null; then
      echo "session required pam_mkhomedir.so skel=/etc/skel/ umask=0077" >> /etc/pam.d/system-auth
      echo "session required pam_mkhomedir.so skel=/etc/skel/ umask=0077" >> /etc/pam.d/password-auth
    fi
  fi
}

ssh_hardening() {
  log "Tuning sshd settings..."
  sed -i 's/^#\?UseDNS .*/UseDNS no/' /etc/ssh/sshd_config || true
  sed -i 's/^#\?GSSAPIAuthentication .*/GSSAPIAuthentication no/' /etc/ssh/sshd_config || true
  systemctl restart sshd || true
}

fix_nsswitch_rhel() {
  log "Configuring /etc/nsswitch.conf (sss first)..."
  cp -a /etc/nsswitch.conf /etc/nsswitch.conf.bak.$(date +%s) || true

  sed -i -e 's/^passwd:.*/passwd:     sss files systemd/' \
         -e 's/^group:.*/group:      sss files systemd/' \
         -e 's/^shadow:.*/shadow:     sss files/' \
         -e 's/^gshadow:.*/gshadow:    files sss/' \
         -e 's/^netgroup:.*/netgroup:   sss/' \
         -e 's/^automount:.*/automount:  files sss/' \
         -e 's/^sudoers:.*/sudoers:    files sss/' /etc/nsswitch.conf || true
}

cleanup_before_join() {
  log "Cleaning up old realm/sssd data..."
  systemctl stop sssd 2>/dev/null || true
  realm leave "${DOMAIN_UPPER}" --verbose 2>/dev/null || true
  realm leave "${DOMAIN_LOWER}" --verbose 2>/dev/null || true
  rm -f /etc/krb5.keytab || true
  rm -f /etc/sssd/sssd.conf || true
  rm -rf /var/lib/sssd/db/* /var/lib/sssd/mc/* 2>/dev/null || true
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

  local allowed_groups_csv
  allowed_groups_csv="$(IFS=,; echo "${SUDO_GROUPS[*]}")"

  cat > /etc/sssd/sssd.conf <<EOF
[sssd]
domains = ${DOMAIN_LOWER}
config_file_version = 2
services = nss, pam

[domain/${DOMAIN_LOWER}]
id_provider = ad
auth_provider = ad
access_provider = simple
simple_allow_groups = ${allowed_groups_csv}
ad_gpo_access_control = permissive
chpass_provider = ad
ldap_id_mapping = True
use_fully_qualified_names = False
fallback_homedir = /home/${DOMAIN_LOWER}/%u
default_shell = /bin/bash
dyndns_update = false
dyndns_refresh_interval = 86400
dyndns_update_ptr = false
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
  disable_subscription_manager
  install_packages
  fix_sssd_ldb_path
  enable_sssd_profile_with_mkhomedir
  ssh_hardening
  fix_nsswitch_rhel
  cleanup_before_join
  join_realm
  sssd_config_postjoin
  setup_sudoers
  restart_sssd_wait
  register_dns_nsupdate
  tests
}

main "$@"
