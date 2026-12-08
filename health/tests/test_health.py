import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import health  # noqa: E402
from health import INFO, OK, PROBLEM, WARN  # noqa: E402

OSR = 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 26.04.1 LTS"\n'


def _levels(items):
    return [level for level, _ in items]


def test_kernel_and_reboot():
    r = health.system(OSR, "7.0.0-1020-azure", ["7.0.0-1020-azure", "7.0.0-1024-azure"], True, 90000, (0.1, 0.2, 0.3), 4)
    assert "Ubuntu 26.04.1 LTS" in r[0][1] and "1 d 1 h 0 min" in r[0][1]
    assert r[1][0] == WARN and "7.0.0-1024-azure" in r[1][1]
    r = health.system(OSR, "7.0.0-1024-azure", ["7.0.0-1020-azure", "7.0.0-1024-azure"], False, 60, (9.0, 1, 1), 4)
    assert r[1][0] == OK and r[2][0] == WARN             # no reboot, but the load is above the core count
    assert health.system(OSR, "7.0.0-9-azure", ["7.0.0-10-azure"], False, 1, (0, 0, 0), 1)[1][0] == WARN


def test_memory_and_disk():
    m = "MemTotal: 8000000 kB\nMemAvailable: 800000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n"
    assert _levels(health.memory(m)) == [WARN]
    assert health.memory("") == []
    df = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
          "/dev/root 60000000 20000000 40000000 34% /\n/dev/sdb1 1000 960 40 96% /mnt\n")
    r = health.disk(df)
    assert _levels(r) == [OK, PROBLEM] and "free 38.1 GB" in r[0][1]


def test_ports():
    ss = ("udp UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:*\ntcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n"
          "tcp LISTEN 0 128 [::]:22 [::]:*\ntcp LISTEN 0 5 127.0.0.1:631 0.0.0.0:*\n"
          "tcp LISTEN 0 5 [::1]:631 [::]:*\n")
    r = health.ports(ss)
    external = [t for _, t in r if "externally" in t]
    assert len(external) == 2 and all("22/tcp" in t for t in external)
    assert r[-1] == (INFO, "local only: 53/udp, 631/tcp")
    assert health.ports("udp UNCONN 0 0 127.0.0.1:323 0.0.0.0:*\n")[0][0] == OK


def test_services_packages_ssh_attackmon():
    assert _levels(health.services("a.mount loaded failed failed X\nb.service loaded failed failed Y\n")) == [PROBLEM] * 2
    assert _levels(health.services("")) == [OK]
    apt = ("Listing...\nlibx/resolute-updates 2 amd64 [upgradable from: 1]\n"
           "openssl/resolute-security 3 amd64 [upgradable from: 2]\n")
    r = health.upgrades(apt)
    assert r[0][0] == WARN and "2 packages" in r[0][1] and "1 of them security" in r[0][1]
    assert health.upgrades("Listing...\n")[0][0] == OK
    log = ("Dec 08 07:58:04 h sshd[1]: Accepted publickey for ana from 10.0.0.9 port 5 ssh2\n"
           "Dec 08 08:00:00 h sshd[2]: Failed password for root from 1.2.3.4\n"
           "Dec 08 08:00:01 h sshd[3]: Invalid user x from 1.2.3.4\n")
    r = health.ssh(log)
    assert "ana from 10.0.0.9 (publickey)" in r[0][1] and r[1][1].endswith(": 2")
    # attackmon's own output is Croatian; these are samples of what it prints
    assert health.attackmon("attackmon · baza x · senzor ne radi · zadnjih\n OZBILJ. IP")[0][0] == PROBLEM
    assert health.attackmon("attackmon · baza x · senzor radi · zadnjih 24 h")[0][0] == OK
    assert health.attackmon("attackmon · db x · sensor not running · last 24 h")[0][0] == PROBLEM


def test_full_overview_runs(capsys):
    assert health.main([]) == 0
    assert "HEALTH" in capsys.readouterr().out
