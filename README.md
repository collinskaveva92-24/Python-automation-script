# Daily File Monitor (Linux)

A dependency-free Python 3 application that generates a daily CSV report of `.txt`
files whose filesystem **modification time** falls within a selected local calendar
day. It does not infer receipt time from file contents. Modification time is a proxy
for when a file was received; copy, restore, or synchronization operations can alter it.

## What it does

- Scans a configured directory (recursively by default).
- Includes regular files matching a glob (default `*.txt`).
- Selects files with `mtime` from local midnight inclusive to next midnight exclusive.
- Writes one CSV per date with a row for each directory and a separate final report summary.
- Logs execution details to a rotating log file and stdout.
- Writes the report to a temporary file and atomically replaces the final CSV.
- Does not follow symbolic links.

The report contains directory names and file counts. Restrict access to the report
directory because directory names may be sensitive.

## Requirements

- Linux
- Python 3.9+ (Python 3.9 introduced `zoneinfo`)
- `tzdata` package/system timezone database for the configured IANA timezone

No third-party Python packages are required.

## Installation

Example uses a dedicated service account named `filemon`. Adjust paths and account
names to your environment.

```bash
sudo useradd --system --home /var/lib/daily-file-monitor --shell /usr/sbin/nologin filemon
sudo install -d -o root -g filemon -m 0750 /etc/daily-file-monitor
sudo install -d -o filemon -g filemon -m 0750 /var/lib/daily-file-monitor/reports
sudo install -d -o filemon -g filemon -m 0750 /var/log/daily-file-monitor
sudo install -d -o root -g root -m 0755 /opt/daily-file-monitor
```

Copy `daily_file_monitor.py` to `/opt/daily-file-monitor/` and install the config:

```bash
sudo install -o root -g root -m 0755 daily_file_monitor.py /opt/daily-file-monitor/daily_file_monitor.py
sudo install -o root -g root -m 0640 config.ini /etc/daily-file-monitor/config.ini
```

Edit `/etc/daily-file-monitor/config.ini`:

- Set `target_dir` to the incoming-file directory.
- Set `report_dir` and `log_file` if required.
- Set `timezone` to the timezone used by your operations. Example: `Africa/Nairobi`
  or `Africa/Johannesburg`.
- Ensure `filemon` has read and traverse permissions on the monitored directory.
  For example, use an appropriate group/ACL; do not grant broad permissions unnecessarily.

If the timezone database is missing, install your distribution's `tzdata` package.

## Test manually

Run a report for today:

```bash
sudo -u filemon /usr/bin/python3 /opt/daily-file-monitor/daily_file_monitor.py \
  --config /etc/daily-file-monitor/config.ini
```

Run for a specific date (useful for backfills):

```bash
sudo -u filemon /usr/bin/python3 /opt/daily-file-monitor/daily_file_monitor.py \
  --config /etc/daily-file-monitor/config.ini --date 2026-11-30
```

Check the CSV and log:

```bash
ls -l /var/lib/daily-file-monitor/reports/
tail -n 50 /var/log/daily-file-monitor/monitor.log
```

## Schedule with cron

Use a system cron file so the job runs as the dedicated account. Create
`/etc/cron.d/daily-file-monitor`:

```cron
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
55 23 * * * filemon /usr/bin/flock -n /run/lock/daily-file-monitor.lock /usr/bin/python3 /opt/daily-file-monitor/daily_file_monitor.py --config /etc/daily-file-monitor/config.ini
```

Then:

```bash
sudo chown root:root /etc/cron.d/daily-file-monitor
sudo chmod 0644 /etc/cron.d/daily-file-monitor
sudo systemctl enable --now cron
```

On distributions using `crond`, use `sudo systemctl enable --now crond`.
The lock prevents overlapping runs. Ensure the host's clock and timezone are maintained
by NTP/chrony. Cron runs at 23:55 in the host's scheduler timezone; the script uses
the timezone configured in `config.ini` to decide which calendar date to report.

## CSV structure

The CSV has `directory`, `modified_files_today`, and `total_files_scanned` columns, with
one row per scanned directory. Directories with no modified files are included with a
zero count. After a blank line, a separate report summary line at the bottom records the
generation timestamp and report-wide counts; it is not an extra CSV column.

## Operational notes

1. **“Received” versus modified:** Linux does not provide a universally reliable file
   creation/receipt timestamp. This tool reports `mtime`; confirm the upstream transfer
   process preserves or sets it as expected. For authoritative receipt time, ingest files
   through a controlled landing process and record the arrival timestamp separately.
2. **Permissions:** the service account needs directory execute/traverse and file read
   permissions only if content reading is later added. This version only needs directory
   traversal and file metadata access.
3. **Large directories:** recursive scanning can take time. Monitor runtime and consider
   narrowing `target_dir` or the glob.
4. **Retention:** implement report/log retention according to your organization's policy.
   The script rotates logs, but does not automatically delete historical CSV reports.
5. **Late arrivals:** a file arriving after 23:55 will be included in the next day's
   report, because its modification time belongs to the next day. Schedule a second
   reconciliation run if late delivery is common.
6. **Permissions and privacy:** reports expose filenames and paths. Keep report/log
   directories restricted and avoid placing them inside the monitored directory.
7. **Symlinks:** symbolic links are skipped to prevent scanning outside the configured tree.

## Troubleshooting

- `Permission denied`: check directory execute permissions, ACLs and service-account group membership.
- `Unknown timezone`: install/update `tzdata` or correct the IANA timezone name.
- No matches: confirm `file_pattern`, `target_dir`, timezone, and file modification times
  using `stat`.
- Cron did not run: check cron service status and system logs; test the exact command
  manually as `filemon`.
