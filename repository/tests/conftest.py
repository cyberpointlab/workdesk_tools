import pytest

from repository.catalog import parse
from repository.model import Deb, Snapshot

CATALOG = '''
["Web".nuclei]
description = "Template-based checks"
method = "go"
package = "example.com/nuclei/cmd/nuclei"

["Web".sqlmap]
description = "SQL injection"
method = "pipx"
package = "sqlmap"

["Web".whatweb]
description = "Technology fingerprint"
method = "manual"
url = "https://example.com/whatweb"

["Web".zaproxy]
description = "Proxy and scanner"
method = "snap"
package = "zaproxy"
classic = true
recommended = true

["Audit".lynis]
description = "Host review"
method = "apt"
package = "lynis"
recommended = true

["Audit".auditctl]
description = "System call logging"
method = "apt"
package = "auditd"
service = true
recommended = true

["Basics".git]
description = "Version control"
method = "apt"
package = "git"
protected = true

["Basics".dig]
description = "DNS queries"
method = "apt"
package = "bind9-dnsutils"

["Basics".scapy]
description = "Packet manipulation"
method = "apt"
package = "python3-scapy"
bin = []

["Basics".wpscan]
description = "WordPress"
method = "gem"
package = "wpscan"
'''


@pytest.fixture
def tools():
    return parse(CATALOG)


@pytest.fixture
def snapshot():
    home = "/home/k"
    return Snapshot(
        deb={"git": Deb("1:2.53"), "bind9-dnsutils": Deb("9.20", "DNS clients"),
             "python3-scapy": Deb("2.7"), "openssh-server": Deb("10.0", "SSH server"),
             "htop": Deb("3.4", "process viewer"), "bash": Deb("5.3", "shell", "required", True)},
        manual={"git", "openssh-server", "htop", "bash", "not-installed"},
        pipx={"sqlmap": ("1.10", ("sqlmap",)), "uv": ("0.13", ("uv", "uvx"))},
        uv={"theharvester": ("5.0.0", ("theHarvester",))},
        snap={"chromium": "158", "snapd": "2.78", "core26": "1"},
        paths={
            "nuclei": ("/usr/local/bin/nuclei", "/usr/local/bin/nuclei"),
            "sqlmap": (f"{home}/.local/bin/sqlmap", f"{home}/.local/share/pipx/venvs/sqlmap/bin/sqlmap"),
            "whatweb": ("/usr/local/bin/whatweb", "/opt/whatweb/whatweb"),
            "git": ("/usr/bin/git", "/usr/bin/git"),
            "dig": ("/usr/bin/dig", "/usr/bin/dig"),
            "wpscan": ("/usr/local/bin/wpscan", "/usr/local/bin/wpscan"),
        },
        owners={"/usr/bin/git": "git", "/usr/bin/dig": "bind9-dnsutils"},
        gem={"/usr/local/bin/wpscan"},
        local={"/usr/local/bin/nuclei": "/usr/local/bin/nuclei",
               "/usr/local/bin/whatweb": "/opt/whatweb/whatweb",
               "/usr/local/bin/wpscan": "/usr/local/bin/wpscan",
               "/usr/local/bin/tmux": "/usr/local/bin/tmux",
               f"{home}/go/bin/gau": f"{home}/go/bin/gau"},
        home=home,
    )
