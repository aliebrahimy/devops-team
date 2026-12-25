# Known limitations and pre-test checks

1. This is a migration candidate. See TESTS.md for local checks. AWX integration is pending.
2. The dispatcher is split between `playbooks/plan.yml` and `playbooks/apply.yml`.
3. The existing Zabbix `zabbix` role may contain environment-specific URLs, template IDs, project names and host registration assumptions. Validate these in a test Zabbix environment.
4. Zabbix proxy selector still depends on the configured proxy technical-host registry and the existing metric selection algorithm. It no longer hardcodes a count of six.
5. The app-server role installs Docker and Compose and starts Docker. It does not deploy applications.
6. AD Join supports only the OS families/scripts present in the original role. Unsupported distributions are reported as skipped by the existing role.
7. Generate Hostname and SSH Config update require the existing AWX Controller API and GitLab credentials and environment paths. Concurrent Git writes to shared repositories should be serialized.
10. Remote SSH defaults in the examples are root/direct_root. Remote sudo is optional and has not been exercised on an actual target. The controller must run without escalation.
11. Disk checks are snapshots, not locks. Serialize changes on each machine. No automatic rollback or cleanup. A partially completed run may require manual recovery, especially after LV creation before formatting or a filesystem growth failure.
12. Live plans do not validate every external account, repository, monitoring template or package install. An offline plan does not inspect the hosts. See TESTS.md for evidence and coverage limits.
