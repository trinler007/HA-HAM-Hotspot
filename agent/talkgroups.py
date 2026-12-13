"""Read the talkgroup catalogues already installed by WPSD."""

from configparser import ConfigParser, Error as ConfigError
import csv
from pathlib import Path
import re
import time

# WPSD's Primary selector differs from the DMRGateway section number for SystemX.
NETWORKS = (
    (1, 1, 2_000_000, (("BM", "BrandMeister", "groups.txt"),
                       ("BrandMeister", "BrandMeister", "groups.txt"))),
    (2, 2, 8_000_000, (
        ("DMR+_IPSC2-FreeSTAR", "FreeSTAR", "TGList_FreeStarIPSC.txt"),
        ("FreeDMR", "FreeDMR", "TGList_FreeDMR.txt"),
        ("FD_ADN_", "ADN", "TGList_ADN.txt"),
        ("DMR+_IPSC2", "DMR+", "TGList_DMRp.txt"),
        ("HB_US_QuadNet", "QuadNet", "TGList_QuadNet.txt"),
        ("FD_AmComm", "AmComm", "TGList_AmComm.txt"),
    )),
    (3, 5, 4_000_000, (("SystemX", "SystemX", "TGList_SystemX.txt"),)),
    (4, 4, 5_000_000, (("TGIF", "TGIF", "TGList_TGIF.txt"),)),
)
GROUP_TARGET = re.compile(r"TG\s*([0-9]{1,8})\Z", re.IGNORECASE)
NUMBER = re.compile(r"[0-9]{1,8}\Z")


def _catalogue(path):
    """Read WPSD's '262: Deutschland', CSV and semicolon-delimited formats."""
    groups = {}
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            for line in stream:
                line = line.strip()
                if not line or len(line) > 4096 or line.startswith("#"):
                    continue
                delimiter = ";" if re.match(r'^"?[0-9]+"?\s*;', line) else ","
                row = next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))
                first = row[0].strip()
                if ":" in first:
                    number, name = (part.strip() for part in first.split(":", 1))
                elif len(row) >= 2:
                    number, name = first, row[1].strip()
                else:
                    continue
                if NUMBER.fullmatch(number) and 1 <= int(number) <= 16777215 and name:
                    groups.setdefault(int(number), name[:255])
    except OSError:
        pass  # Some catalogues are absent when their network is disabled.
    return groups


class Talkgroups:
    """Resolve the hotspot's on-air target against its configured DMR network."""

    def __init__(self, gateway_config, directory, aliases):
        self.gateway_config = Path(gateway_config)
        self.directory = Path(directory)
        self.aliases = Path(aliases)
        self._refresh_at = 0.0
        self._aliases = {}
        self._primary = None
        self._routed = {}

    def _refresh(self):
        now = time.monotonic()
        if now < self._refresh_at:
            return
        self._refresh_at = now + 60
        self._aliases = _catalogue(self.aliases)
        self._primary = None
        self._routed = {}
        config = ConfigParser(interpolation=None, strict=False)
        try:
            config.read(self.gateway_config, encoding="utf-8")
            primary = config.get("General", "Primary", fallback="")
        except (OSError, ValueError, ConfigError):
            return
        for selector, section_number, prefix, sources in NETWORKS:
            section = f"DMR Network {section_number}"
            if config.get(section, "Enabled", fallback="0").strip() != "1":
                continue
            name = config.get(section, "Name", fallback="").strip().casefold()
            for match, network, filename in sources:
                if name.startswith(match.casefold()):
                    catalogue = _catalogue(self.directory / filename)
                    if primary == str(selector):
                        self._primary = (prefix, network, catalogue)
                    elif primary:
                        self._routed[prefix] = (network, catalogue)
                    break

    def annotate(self, record):
        """Add name and network to an explicit group target when available."""
        target = GROUP_TARGET.fullmatch(record["target"])
        if not target:
            return record
        self._refresh()
        identifier = int(target[1])
        if alias := self._aliases.get(identifier):
            return {**record, "talkgroup_name": alias}
        if identifier < 1_000_000:
            if self._primary is None:
                return record
            prefix, network, catalogue = self._primary
            local = identifier
        else:
            prefix = identifier // 1_000_000 * 1_000_000
            route = self._routed.get(prefix)
            if route is None:
                return record
            network, catalogue = route
            local = identifier - prefix
        if network == "BrandMeister":
            name = catalogue.get(local) or catalogue.get(prefix + local)
        else:
            name = catalogue.get(prefix + local) or catalogue.get(local)
        if name:
            return {**record, "talkgroup_name": name, "talkgroup_network": network}
        return record

