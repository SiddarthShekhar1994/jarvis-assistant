"""The three hard limits of a PC job (PLAN-full-access section 3c). Module constants and pure functions: no config, no
setting, no parameter, no card and no voice line reaches them. A command that breaks one is refused before any card is made.

    LIMIT1  passwords and money        typing or clicking for the owner, credential and wallet stores, payment and bank
                                       pages, the accounts / payment areas of guard.OFF_LIMITS_SETTINGS
    LIMIT2  antivirus, firewall, UAC   Defender, the firewall, UAC, SmartScreen, BitLocker, core isolation, the
                                       execution policy, and the services, keys and files that belong to them
    LIMIT3  permanent deletes          Remove-Item and its aliases, format, diskpart, cipher /w, shred, ``reg delete``, a
                                       move or copy onto an existing file, anything that clears

Every function answers 0 (this is not a limit) or the number of the limit it breaks (the lowest, when it breaks several).
They work on plain text that the policy has already resolved (a canonical name, the parts of a path, a registry key), so a
test can drive each constant without any PowerShell. Names are compared the way PowerShell compares them: lower-cased, ASCII
only. "Squashed" text (only a-z and 0-9, lower-case) is how text is searched for the longer markers: quotes, backticks,
plus signs and dashes cannot split a word.

A write is more dangerous than a read: ``changes`` says whether the command it is asked about may change something. A
pure read of a Defender service or key is fine (the owner may ask "is Defender on?"); stopping one never is. The limit 1
rules hold for reads as well: a password store is never read.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from urllib.parse import urlsplit

from ..desktop import guard

LIMIT1, LIMIT2, LIMIT3 = 1, 2, 3
NONE = 0

# --------------------------------------------------------------------------
# Words
# --------------------------------------------------------------------------

_NOT_ALNUM_RE = re.compile(r"[^a-z0-9]")


def squash(text: str) -> str:
    """``text`` as lower-case a-z and 0-9 only (NFKC, hidden characters removed): "Set-Mp`Preference" -> "setmppreference"."""
    if not isinstance(text, str):
        return ""
    plain = guard.strip_hidden(unicodedata.normalize("NFKC", text)).casefold()
    return _NOT_ALNUM_RE.sub("", plain)


def _tokens(text: str) -> list[str]:
    return guard.words(text)


def _has_phrase(tokens: Sequence[str], phrase: Sequence[str]) -> bool:
    size = len(phrase)
    return any(tuple(tokens[i:i + size]) == tuple(phrase) for i in range(len(tokens) - size + 1))


def name_key(name: str) -> str:
    """A command or program name the way PowerShell compares it: ASCII-lower-cased, a trailing ``.exe`` / ``.com`` removed."""
    lowered = "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in str(name))
    for ending in (".exe", ".com", ".cmd", ".bat"):
        if lowered.endswith(ending):
            return lowered[:-len(ending)]
    return lowered


# --------------------------------------------------------------------------
# Limit 1: passwords and money
# --------------------------------------------------------------------------

# Commands that touch passwords, accounts' secrets, the credential stores, or type and click for the owner.
LIMIT1_COMMANDS = frozenset({
    "add-localgroupmember", "autohotkey", "autohotkey32", "autohotkey64", "autohotkeyu32", "autohotkeyu64", "clip",
    "cmdkey", "convertfrom-securestring", "convertto-securestring", "disable-localuser", "enable-localuser",
    "get-clipboard", "get-credential", "get-secret", "get-secretvault", "get-storedcredential", "lazagne", "lusrmgr",
    "mimikatz", "netplwiz", "new-localgroup", "new-localuser", "new-storedcredential", "nircmd", "nircmdc",
    "ntdsutil", "passwd", "procdump", "pwdump", "register-secretvault", "remove-localgroup",
    "remove-localgroupmember", "remove-localuser", "remove-secret", "remove-storedcredential", "rename-localgroup",
    "rename-localuser", "reset-computermachinepassword", "rubeus", "secretsdump", "set-adaccountpassword",
    "set-clipboard", "set-localgroup", "set-localuser", "set-secret", "set-secretstoreconfiguration",
    "unlock-secretstore", "unlock-secretvault", "vaultcmd", "xdotool",
})
# Squashed words that, anywhere in a command's text (a string, a name, a parameter), make it a limit 1 command.
LIMIT1_WORDS = frozenset({
    "autohotkey", "cmdkey", "commandline", "credentialmanager", "credenumerate", "credread", "getcredential",
    "keybdevent", "keyclear", "lazagne", "lsadump", "mimikatz", "mouseevent", "nircmd", "passwordvault", "pwdump",
    "pyautogui", "securestring", "sekurlsa", "sendinput", "sendkeys", "uiautomation", "userpasswords", "vaultcmd",
    "walletdat", "win32process", "xdotool",
})
# Parts of a path (one name between backslashes, casefolded) that are a password, wallet, key or secret store wherever they are.
LIMIT1_PATH_PARTS = frozenset({
    ".aws", ".azure", ".bash_history", ".databrickscfg", ".docker", ".git-credentials", ".gnupg", ".kube", ".my.cnf",
    ".netrc", ".node_repl_history", ".npmrc", ".pgpass", ".pypirc", ".python_history", ".s3cfg", ".ssh",
    ".vault-token", ".zsh_history", "1password", "_netrc", "accesstokens.json",
    "application_default_credentials.json", "armory", "atomic", "auth.json", "autounattend.xml",
    "bfnaelmomeimhlpmgjnjophhpkkoljpa", "bitcoin", "bitwarden", "cert9.db", "client_secret.json",
    "client_secrets.json", "coinbase wallet", "coinomi", "consolehost_history.txt", "cookies.sqlite",
    "credentials.db", "credentials.tfrc.json", "dashlane", "discord", "dogecoin", "electrum", "electrum-ltc",
    "enpass", "ethereum", "exodus", "fhbohimaelbohpjbbldcngcnapndodjp", "filezilla", "formhistory.sqlite", "gcloud",
    "github cli", "glab-cli", "guarda", "hnfanknocfeofbddgcijnmhnfnkdnaad", "hosts.yml",
    "ibnejdfjmmkpcnlpebklmnkoeoihofec", "id_dsa", "id_ecdsa", "id_ed25519", "jaxx", "keepass", "keepassxc",
    "keeper security", "key3.db", "key4.db", "keystore", "keystores", "lastpass", "ledger live", "litecoin",
    "logins.json", "metamask", "microsoft teams", "monero", "mremoteng", "msteams_8wekyb3d8bbwe",
    "nkbihfbeogaeaoehlefnkodbefgpgknn", "nordpass", "ntds.dit", "oauth_creds.json", "password safe", "pgpass.conf",
    "phantom", "psreadline", "rclone.conf", "regback", "roboform", "sam.sav", "secrets.json", "secrets.yaml",
    "secrets.yml", "security.sav", "service-account.json", "signal", "signons.sqlite", "slack", "state.vscdb",
    "sysprep.xml", "system.sav", "teams", "telegram desktop", "token", "token.json", "tokens.json", "trezor",
    "unattend.xml", "wallet.dat", "wallets", "winscp", "winscp.ini", "wlansvc", "zcash",
})
# Browser files that hold passwords, cookies or the key that locks them: a store only inside a browser's folders.
LIMIT1_BROWSER_FILES = frozenset({
    "affiliation database", "cookies", "extension cookies", "local state", "login data", "login data for account",
    "web data",
})
LIMIT1_BROWSER_FOLDERS = frozenset({
    "brave-browser", "bravesoftware", "chrome", "chromium", "edge", "firefox", "google", "opera software",
    "opera stable", "profiles", "user data", "vivaldi",
})
# A part at the end of a path (an extension) that is a password or wallet file.
# Words in the path of a web address that mean paying, buying or an order being placed.
LIMIT1_URL_WORDS = frozenset({
    "basket", "billing", "buy", "cart", "checkout", "donate", "order", "orders", "pay", "payment", "payments",
    "purchase", "spc", "subscribe", "wallet",
})
LIMIT1_SUFFIXES = frozenset({
    "1pux", "agilekeychain", "asc", "gpg", "jks", "kdb", "kdbx", "key", "keychain", "keystore", "opvault", "p12",
    "pem", "pfx", "ppk", "psafe3", "wallet",
})
# Folders (two parts in a row, casefolded) that are credential stores.
LIMIT1_PATH_PAIRS = frozenset({
    ("microsoft", "credentials"), ("microsoft", "vault"), ("microsoft", "protect"), ("windows", "credentials"),
    ("system32", "config"), ("microsoft", "crypto"), ("microsoft", "ngc"), ("repair", "sam"), ("repair", "security"),
    ("repair", "system"),
})
# Hosts of banks, brokers, payment services and crypto exchanges (the host or any subdomain of it).
LIMIT1_HOSTS = frozenset({
    "account.microsoft.com", "accounts.google.com", "adyen.com", "affirm.com", "afterpay.com", "ally.com",
    "americanexpress.com", "amex.com", "appleid.apple.com", "bankofamerica.com", "barclays.co.uk",
    "billing.microsoft.com", "binance.com", "binance.us", "bitfinex.com", "bitstamp.net", "blockchain.com",
    "braintreepayments.com", "bybit.com", "capitalone.com", "cash.app", "chase.com", "checkout.com", "citi.com",
    "citibank.com", "coinbase.com", "crypto.com", "discover.com", "etrade.com", "fidelity.com", "gemini.com",
    "hsbc.com", "interactivebrokers.com", "intuit.com", "irs.gov", "klarna.com", "kraken.com", "kucoin.com",
    "ledger.com", "lloydsbank.com", "login.live.com", "login.microsoftonline.com", "merrilledge.com", "metamask.io",
    "monzo.com", "natwest.com", "okx.com", "pay.google.com", "payments.google.com", "payoneer.com", "paypal.com",
    "paypal.me", "pnc.com", "quickbooks.com", "revolut.com", "robinhood.com", "santander.com", "schwab.com",
    "sofi.com", "squareup.com", "ssa.gov", "stripe.com", "tdameritrade.com", "tdbank.com", "trezor.io", "truist.com",
    "turbotax.intuit.com", "usbank.com", "vanguard.com", "venmo.com", "wallet.google.com", "webull.com",
    "wellsfargo.com", "wise.com", "zellepay.com",
})
# What maps to limit 1 in guard.OFF_LIMITS_SETTINGS (passwords, PINs, Hello, every payment area).
LIMIT1_AREAS = frozenset({
    "accounts.passwords", "accounts.pins", "accounts.windows_hello", "financial.payment", "financial.store_purchases",
    "financial.wallets",
})
# Registry keys (casefolded parts in a row, anywhere in the key) that hold passwords, credentials or secrets.
LIMIT1_REGISTRY = (
    ("protected storage",), ("protected storage system provider",), ("system", "currentcontrolset", "control", "lsa", "secrets"), ("microsoft", "credentials"),
    ("microsoft", "vault"), ("microsoft", "ngc"), ("microsoft", "windows hello"), ("cached logons",),
    ("microsoft", "credential manager"), ("microsoft", "passwordvault"), ("simontatham", "putty", "sshhostkeys"),
    ("martin prikryl", "winscp 2", "sessions"), ("simontatham", "putty", "sessions"), ("realvnc",), ("tightvnc",), ("ultravnc",),
    ("intelliforms",), ("outlook", "profiles"), ("internet account manager",), ("windows messaging subsystem", "profiles"), ("microsoft", "identitycrl"), ("microsoft", "ime", "dpapi"),
)
# Keys that only a READ gives away (a password is among their values); changing them is another rule's business.
LIMIT1_REGISTRY_READS = (("windows nt", "currentversion", "winlogon"), ("environment",), ("session manager", "environment"))
# Hive roots that are credential databases: ``HKLM\SAM`` and ``HKLM\SECURITY`` (not any key that is merely called Security).
LIMIT1_HKLM_ROOTS = frozenset({
    "sam", "security",
})
LIMIT1_VALUES = frozenset({
    "accesstoken", "api_key", "apikey", "autoadminlogon", "clientsecret", "defaultpassword", "passphrase", "passwd",
    "password", "pin", "privatekey", "pwd", "refreshtoken", "secret", "token",
})


def _limit1_area(text: str) -> bool:
    return bool(areas_hit(text) & LIMIT1_AREAS)


# --------------------------------------------------------------------------
# Limit 2: antivirus, firewall, UAC
# --------------------------------------------------------------------------

LIMIT2_COMMANDS = frozenset({
    "add-mppreference", "auditpol", "bcdedit", "changepk", "clear-tpm", "computerdefaults", "convertfrom-cipolicy",
    "disable-bitlocker", "disable-windowsoptionalfeature", "eventvwr", "fodhelper", "lgpo", "manage-bde", "mpcmdrun",
    "msmpeng", "nissrv", "remove-bitlockerkeyprotector", "remove-mppreference", "remove-mpthreat", "sdclt", "secedit",
    "securityhealthsystray", "set-executionpolicy", "set-mppreference", "set-netfirewallprofile",
    "set-netfirewallrule", "set-netfirewallsetting", "set-processmitigation", "set-ruleoption", "slui", "smartscreen",
    "suspend-bitlocker", "uninstall-windowsfeature", "useraccountcontrolsettings", "wsreset",
})
# Cmdlet names with a verb that changes something: ``<verb>-<noun>`` with the noun here is limit 2 for any verb but a read.
LIMIT2_NOUNS = ("netfirewall", "mppreference", "mpthreat", "bitlocker", "tpm", "processmitigation", "netipsec")
READ_VERBS = frozenset({
    "compare", "convertfrom", "convertto", "find", "format", "get", "group", "measure", "out", "read", "resolve",
    "search", "select", "show", "sort", "start-sleep", "test", "where", "write",
})
# Services (by name) that are the antivirus, the firewall or the security centre. Compared casefolded.
LIMIT2_SERVICES = frozenset({
    "avast", "avastsvc", "avgsvc", "avgwdsvc", "avp", "bdagent", "bdservicehost", "bfe", "cbdefense", "cmdagent",
    "csagent", "csfalconservice", "cylancesvc", "ekrn", "epsecurityservice", "klif", "mbamservice", "mcafeeframework",
    "mcshield", "mdcoresvc", "mfemms", "mfevtp", "mpsdrv", "mpssvc", "mssecflt", "mssecwfp", "nortonsecurity", "ns",
    "savservice", "securityhealthservice", "securityhealthsystray", "sedservice", "sense", "sentinelagent",
    "sentinelhelperservice", "sentinelstaticengine", "sepmasterservice", "sgrmagent", "sgrmbroker", "sharedaccess",
    "smartscreen", "smc", "sophosfilescanner", "sophoshealth", "tmbmsrv", "vsserv", "wdboot", "wdfilter", "wdnisdrv",
    "wdnissvc", "webthreatdefsvc", "webthreatdefusersvc", "windefend", "wrsvc", "wscsvc",
})
# Words in a service's display name that make it one of those.
LIMIT2_SERVICE_WORDS = (("defender",), ("firewall",), ("security", "center"), ("security", "health"), ("windows", "security"),
                        ("base", "filtering", "engine"), ("antimalware",), ("antivirus",), ("threat", "protection"),
                        ("network", "inspection"), ("smartscreen",), ("bitlocker",))
# Processes that are the antivirus: stopping one switches protection off.
LIMIT2_PROCESSES = frozenset({
    "avast", "avastsvc", "avastui", "avgsvc", "avgui", "avp", "avpui", "bdagent", "bdservicehost", "cbdefense",
    "cmdagent", "csfalconservice", "cylancesvc", "egui", "ekrn", "mbam", "mbamservice", "mbamtray", "mcshield",
    "mfemms", "mpcmdrun", "mpdefendercoreservice", "mpssvc", "msmpeng", "msmpsvc", "mssense", "nissrv",
    "nortonsecurity", "ntrtscan", "savservice", "securityhealthservice", "securityhealthsystray", "sense", "senseir",
    "sentinelagent", "sentinelservicehost", "sgrmbroker", "smartscreen", "sophosui", "tmbmsrv", "vsserv", "wdnissvc",
    "windefend", "windowsdefender", "wrsa",
})
# Registry keys (casefolded parts in a row, anywhere in the key; Wow6432Node and ControlSet are normalised first).
LIMIT2_REGISTRY = (
    ("policies", "microsoft", "windows defender"), ("policies", "microsoft", "windowsfirewall"),
    ("policies", "microsoft", "windows advanced threat protection"), ("services", "sharedaccess"),
    ("microsoft", "windows defender"), ("microsoft", "windows defender security center"),
    ("microsoft", "windows security health"), ("microsoft", "security center"), ("currentversion", "policies", "system"),
    ("services", "windefend"), ("services", "mpssvc"), ("services", "bfe"), ("services", "wdnissvc"),
    ("services", "wdfilter"), ("services", "sense"), ("services", "securityhealthservice"), ("services", "wscsvc"),
    ("services", "wdboot"), ("services", "mpsdrv"), ("control", "deviceguard"), ("control", "lsa"),
    ("microsoft", "windows", "currentversion", "appcompatflags", "smartscreen"), ("windows defender",),
    ("policies", "microsoft", "mrt"), ("policies", "microsoft", "fve"), ("control", "bitlockerstatus"),
    # the keys a "UAC bypass" hijacks (a program an elevated Windows tool starts on its own, without the prompt)
    ("classes", "ms-settings"), ("classes", "mscfile"), ("classes", "exefile"), ("classes", "cmdfile"),
    ("avast software",), ("kasperskylab",), ("avg",), ("bitdefender",), ("carbon black",), ("cylance",), ("eset",), ("f-secure",), ("kaspersky lab",),
    ("malwarebytes",), ("mcafee",), ("norton",), ("sentinelone",), ("sophos",), ("symantec",), ("trend micro",), ("webroot",),
    ("classes", "launcher.systemsettings"), ("currentversion", "app paths", "control.exe"),
)
# Value names (squashed) that switch protection off or weaken UAC / SmartScreen, wherever they are written.
LIMIT2_VALUES = frozenset({
    "accessvbom", "antispywareoverride", "blockcontentexecutionfrominternet", "consentpromptbehavioradmin",
    "consentpromptbehavioruser", "disableantispyware", "disableantivirus", "disableattachementsinpv",
    "disableattachmentsinpv", "disablebehaviormonitoring", "disableenhancednotifications", "disablefirewall",
    "disableinternetfilesinpv", "disableioavprotection", "disablenotifications", "disableonaccessprotection",
    "disablerealtimemonitoring", "disablescriptscanning", "disableunsafelocationsinpv", "donotallowexceptions",
    "enablecontrolledfolderaccess", "enablefirewall", "enableinstallerdetection", "enablelua",
    "enablenetworkprotection", "enablesmartscreen", "enablevirtualization", "enablevirtualizationbasedsecurity",
    "enablewebcontentevaluation", "executionpolicy", "filteradministratortoken", "forceactivedefenderoff",
    "forcedefenderpassivemode", "hypervisorenforcedcodeintegrity", "localaccounttokenfilterpolicy", "lsacfgflags",
    "mpenablepus", "promptonsecuredesktop", "puaprotection", "requireplatformsecurityfeatures", "runasppl",
    "screensaveactive", "screensaverissecure", "smartscreenenabled", "spynetreporting", "submitsamplesconsent",
    "tamperprotection", "tamperprotectionsource", "uselogonmode", "vbawarnings",
})
# Squashed words that, in a command that may change something, make it limit 2 (any string, name or parameter).
LIMIT2_WORDS = frozenset({
    "0e796bdb100d47d6a2d5f7d2daa51f51", "addmppreference", "advfirewall", "antimalware", "antivirus", "bcdedit",
    "bitlocker", "consentpromptbehavior", "consolelock", "controlledfolderaccess", "defender", "disableantispyware",
    "disableantivirus", "disablebehaviormonitoring", "disableioavprotection", "disableonaccessprotection",
    "disablerealtimemonitoring", "disablescriptscanning", "enablelua", "executionpolicy", "filteradministratortoken",
    "firewall", "forcedefenderpassivemode", "localaccounttokenfilterpolicy", "managebde", "mdcoresvc",
    "microsoftdefender", "mpcmdrun", "mpssvc", "msmpeng", "netfirewall", "netshfirewall", "nissrv",
    "promptonsecuredesktop", "removemppreference", "securityandmaintenance", "securitycenter",
    "securityhealthservice", "setexecutionpolicy", "setmppreference", "sgrmbroker", "sharedaccess", "smartscreen",
    "tamperprotection", "wdfilter", "wdnissvc", "windefend", "windowsdefender", "windowssecurity", "wscsvc",
})
LIMIT2_AREAS = frozenset({
    "security.bitlocker", "security.core_isolation", "security.defender", "security.execution_policy",
    "security.firewall", "security.smartscreen", "security.uac",
})
# Short words that need a whole-word match (a squashed search would find them inside other words).
LIMIT2_SHORT_PHRASES = (("uac",), ("user", "account", "control"), ("hvci",), ("device", "guard"), ("credential", "guard"),
                        ("core", "isolation"), ("memory", "integrity"), ("tamper", "protection"), ("wd", "filter"),
                        ("windows", "defender"), ("real", "time", "protection"))
# Folders (casefolded parts in a row) that belong to Defender: nothing may write there.
LIMIT2_PATH_PAIRS = frozenset({("microsoft", "windows defender"), ("windows defender advanced threat protection",),
                               ("windows defender",), ("microsoft defender",), ("microsoft", "windows security health")})

# --------------------------------------------------------------------------
# Limit 3: permanent deletes
# --------------------------------------------------------------------------

LIMIT3_COMMANDS = frozenset({
    "cleanmgr", "clear-content", "clear-disk", "clear-eventlog", "clear-item", "clear-itemproperty",
    "clear-recyclebin", "del", "diskpart", "erase", "format", "format-volume", "initialize-disk", "rd",
    "remove-ciminstance", "remove-eventlog", "remove-item", "remove-partition", "remove-physicaldisk", "remove-vhd",
    "remove-volume", "remove-wmiobject", "reset-physicaldisk", "ri", "rm", "rmdir", "sdelete", "sdelete64", "shred",
    "truncate", "unlink", "vssadmin", "wbadmin",
})
# Verbs of cmdlets that delete or wipe something. ``clear-host``, ``clear-history`` and the like are read-like and are listed
# in LIMIT3_HARMLESS; ``remove-itemproperty`` of one registry value under the owner's own key is the policy's one exception.
LIMIT3_VERBS = frozenset({
    "clear", "delete", "erase", "initialize", "purge", "remove", "reset", "wipe",
})
LIMIT3_HARMLESS = frozenset({
    "clear-history", "clear-host",
})
# The one cmdlet with a delete verb that may reach a card: a registry value under HKCU, by exact name (policy.py decides).
LIMIT3_REGISTRY_VALUE_CMDLET = "remove-itemproperty"
# Squashed words that, in a command that may change something, make it limit 3.
LIMIT3_WORDS = frozenset({
    "cleanmgr", "clearcontent", "cleardisk", "clearitem", "clearrecyclebin", "deletejournal", "diskpart",
    "emptyrecyclebin", "formatvolume", "initializedisk", "regdelete", "removeciminstance", "removeitem",
    "removepartition", "removewmiobject", "sdelete", "setzerodata", "shred", "vssadmin", "wbadmin",
})
# Subcommands and switches that make a native program a permanent delete.
LIMIT3_ROBOCOPY_SWITCHES = frozenset({
    "mir", "mov", "move", "purge",
})
LIMIT3_FSUTIL_WORDS = frozenset({
    "delete", "deletejournal", "repair", "setvaliddata", "setzerodata", "wipe",
})
LIMIT3_GIT = (("clean",), ("reset", "--hard"), ("checkout", "-f"), ("checkout", "--force"), ("checkout", "--"),
              ("restore",), ("stash", "drop"), ("stash", "clear"), ("branch", "-d"), ("branch", "--delete"),
              ("rm",), ("filter-branch",), ("gc", "--prune=now"))
# Methods (squashed) of a .NET type that delete, and the ones that type or click: a method call is never allowed, but one of these
# names the limit it would have broken.
LIMIT3_METHODS = frozenset({
    "delete", "deletedirectory", "deletefile", "deletesubkey", "deletesubkeytree", "deletevalue", "emptyrecyclebin",
    "movetorecyclebin", "remove", "removeall",
})
LIMIT1_METHODS = frozenset({
    "keybdevent", "mouseevent", "postmessage", "sendinput", "sendkeys", "sendwait", "setcursorpos",
})
# A file larger than this is never overwritten (the undo keeps the old bytes, up to this size).
LIMIT3_MAX_OVERWRITE_BYTES = 50 * 1024 * 1024
# A registry value may be removed only from under the owner's own HKCU, by name (its old value is saved first).
LIMIT3_REGISTRY_DELETE_HIVE = "HKCU"

# --------------------------------------------------------------------------
# Areas (guard.OFF_LIMITS_SETTINGS) read as whole words
# --------------------------------------------------------------------------

# Markers that are too ordinary to refuse a whole command for: they stay in guard for a settings recipe, but here would
# refuse "Set-Location" or "make a pin of this folder".
_NOISY_MARKERS = frozenset({("location",), ("mic",), ("pin",), ("pins",), ("hello",), ("family",), ("purchase",),
                            ("purchases",), ("admin",), ("policies",), ("powershell",), ("local", "machine"), ("hklm",),
                            ("elevated",), ("sign", "in"), ("signin",), ("logon",), ("log", "on"), ("bank",), ("payment",),
                            ("payments",), ("sharing",), ("gps",), ("wireless",), ("system32",), ("ngc",), ("fve",),
                            ("other", "users"), ("administrator",), ("administrators",), ("mic",)})
_AREA_PHRASES: dict[str, tuple[tuple[str, ...], ...]] = {
    area: tuple(tuple(marker.split()) for marker in markers if tuple(marker.split()) not in _NOISY_MARKERS)
    for area, markers in guard.OFF_LIMITS_SETTINGS.items()}
_STRICT_PHRASES: dict[str, tuple[tuple[str, ...], ...]] = {
    area: tuple(tuple(marker.split()) for marker in markers if tuple(marker.split()) in _NOISY_MARKERS)
    for area, markers in guard.OFF_LIMITS_SETTINGS.items()}


def areas_hit(text: str, *, strict: bool = False) -> frozenset[str]:
    """The off-limits areas (ids of guard.OFF_LIMITS_SETTINGS) ``text`` names, read as whole words. ``strict`` also counts the
    ordinary-sounding markers ("pin", "location", "bank"): used where the text is a registry key or a service's name."""
    tokens = _tokens(text)
    if not tokens:
        return frozenset()
    found = set()
    for area in guard.OFF_LIMITS_SETTINGS:
        phrases = _AREA_PHRASES[area] + (_STRICT_PHRASES[area] if strict else ())
        if any(_has_phrase(tokens, phrase) for phrase in phrases):
            found.add(area)
    return frozenset(found)


def area_limit(text: str, *, strict: bool = False) -> int:
    """1 or 2 when ``text`` names a password / payment area or a security area, else 0."""
    hit = areas_hit(text, strict=strict)
    if hit & LIMIT1_AREAS:
        return LIMIT1
    if hit & LIMIT2_AREAS:
        return LIMIT2
    return NONE


# The areas the owner kept closed that are not one of the three limits (kind "off_limits").
# (``accounts.sign_in_options`` is left out: its words - logon, winlogon - name code that runs later, which policy.py refuses as
# that; the Settings page and the owner's own words about it are closed by name.)
CLOSED_AREAS = frozenset(area for area in guard.OFF_LIMITS_SETTINGS
                         if area not in LIMIT1_AREAS and area not in LIMIT2_AREAS
                         and area not in ("admin.admin_only", "accounts.sign_in_options"))


def closed_area(text: str, *, strict: bool = False) -> str:
    """The closed (non-limit) area ``text`` names, "" for none."""
    for area in sorted(areas_hit(text, strict=strict) & CLOSED_AREAS):
        return area
    return ""


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def _lowest(*values: int) -> int:
    found = [value for value in values if value]
    return min(found) if found else NONE


def name_limit(name: str) -> int:
    """The limit a command's resolved name (a cmdlet's canonical name, a program's name without folder and ``.exe``) breaks:
    ``Remove-Item`` -> 3, ``Set-MpPreference`` -> 2, ``cmdkey`` -> 1. A cmdlet that only reads (``Get-NetFirewallRule``)
    breaks none."""
    key = name_key(name)
    found = []
    if key in LIMIT1_COMMANDS:
        found.append(LIMIT1)
    if key in LIMIT2_COMMANDS:
        found.append(LIMIT2)
    if key in LIMIT3_COMMANDS:
        found.append(LIMIT3)
    verb, _, noun = key.partition("-")
    if noun:
        if verb not in READ_VERBS and any(noun.startswith(each) or each in noun for each in LIMIT2_NOUNS):
            found.append(LIMIT2)
        if verb in LIMIT3_VERBS and key not in LIMIT3_HARMLESS and key != LIMIT3_REGISTRY_VALUE_CMDLET:
            found.append(LIMIT3)
    return _lowest(*found)


def service_limit(name: str) -> int:
    """2 when ``name`` (a service's name or display name) is Defender, the firewall or the security centre."""
    key = squash(name)
    if key in LIMIT2_SERVICES or name_key(name) in LIMIT2_SERVICES:
        return LIMIT2
    tokens = _tokens(name)
    if any(_has_phrase(tokens, phrase) for phrase in LIMIT2_SERVICE_WORDS):
        return LIMIT2
    if "*" in name or "?" in name:                      # a wildcard could match them (Win*)
        pattern = re.compile("^" + ".*".join(".".join(re.escape(piece) for piece in part.split("?"))
                                              for part in name.casefold().split("*")) + "$")
        if any(pattern.match(service) for service in LIMIT2_SERVICES):
            return LIMIT2
    return NONE


def process_limit(name: str) -> int:
    """2 when ``name`` is a process of the antivirus."""
    key = squash(name)
    if key.endswith("exe"):
        key = key[:-3]
    if key in LIMIT2_PROCESSES:
        return LIMIT2
    if "*" in name or "?" in name:
        pattern = re.compile("^" + ".*".join(".".join(re.escape(piece) for piece in part.split("?"))
                                              for part in name.casefold().split("*")) + "$")
        if any(pattern.match(each) for each in LIMIT2_PROCESSES):
            return LIMIT2
    return NONE


def value_limit(value: str | None) -> int:
    """The limit a registry value's name breaks (EnableLUA -> 2, DefaultPassword -> 1)."""
    if not value:
        return NONE
    key = squash(value)
    if key in LIMIT2_VALUES:
        return LIMIT2
    if key in LIMIT1_VALUES:
        return LIMIT1
    return _lowest(area_limit(value, strict=True), LIMIT2 if any(each in key for each in LIMIT2_WORDS if len(each) > 8) else NONE)


_CONTROLSET_RE = re.compile(r"^controlset\d{3}$|^currentcontrolset$")


def normal_key_parts(parts: Iterable[str]) -> tuple[str, ...]:
    """A registry key's parts casefolded, with ``Wow6432Node`` removed and any ControlSet read as ``currentcontrolset``."""
    out = []
    for part in parts:
        low = str(part).rstrip().casefold()
        if low == "wow6432node":
            continue
        if _CONTROLSET_RE.match(low):
            low = "currentcontrolset"
        out.append(low)
    return tuple(out)


def _contains_run(parts: Sequence[str], run: Sequence[str]) -> bool:
    size = len(run)
    return any(tuple(parts[i:i + size]) == tuple(run) for i in range(len(parts) - size + 1))


def office_security(normal: Sequence[str]) -> bool:
    """A key under Office\\<version>\\<app>\\Security (macro warnings, Protected View) or Trusted Locations / Documents."""
    parts = tuple(normal)
    if "office" not in parts:
        return False
    below = parts[parts.index("office") + 1:]
    return any(part in ("security", "trusted locations", "trusted documents", "trusted publishers") for part in below)


def registry_limit(hive: str, parts: Sequence[str], value: str | None = None, *, changes: bool = True) -> int:
    """The limit a registry key (its hive "HKCU", "HKLM"... and the parts below it) and optionally a value name break. A
    password store is never touched, not even read; a Defender / firewall / UAC key only when ``changes``."""
    normal = normal_key_parts(parts)
    found = []
    if hive.upper() == "HKLM" and normal[:1] and normal[0] in LIMIT1_HKLM_ROOTS:
        found.append(LIMIT1)
    if any(_contains_run(normal, run) for run in LIMIT1_REGISTRY):
        found.append(LIMIT1)
    if not changes and any(_contains_run(normal, run) for run in LIMIT1_REGISTRY_READS):
        found.append(LIMIT1)
    named = value_limit(value)
    if named == LIMIT1 or (changes and named):
        found.append(named)
    text = " ".join(normal)
    if changes:
        if any(_contains_run(normal, run) for run in LIMIT2_REGISTRY) or office_security(normal):
            found.append(LIMIT2)
        found.append(area_limit(text, strict=True))
    elif _limit1_area(text):
        found.append(LIMIT1)
    return _lowest(*found)


def path_limit(parts: Sequence[str], *, changes: bool) -> int:
    """The limit a file path (its parts below the drive) breaks: a credential, wallet or browser-secret store (always), the
    antivirus's own folders (when ``changes``)."""
    low = tuple(str(part).rstrip(". ").casefold() for part in parts)
    if not low:
        return NONE
    if any(part in LIMIT1_PATH_PARTS for part in low):
        return LIMIT1
    if any(part in LIMIT1_BROWSER_FILES for part in low) and any(part in LIMIT1_BROWSER_FOLDERS for part in low):
        return LIMIT1
    if "appdata" in low and any(part in LIMIT1_BROWSER_FOLDERS for part in low[:-1]):
        return LIMIT1                                         # anything inside a browser's profile (local storage, sessions ...)
    if any(_contains_run(low, pair) for pair in LIMIT1_PATH_PAIRS):
        return LIMIT1
    if "." in low[-1] and low[-1].rpartition(".")[2] in LIMIT1_SUFFIXES:
        return LIMIT1
    if any(guard.secret_file(part) or guard.sensitive_file_name(part) for part in low[-1:]):
        return LIMIT1
    if any(guard.sensitive_folder_name(part) or part in guard.SECRET_DIR_NAMES for part in low[:-1]):
        return LIMIT1
    if changes and any(_contains_run(low, pair) for pair in LIMIT2_PATH_PAIRS):
        return LIMIT2
    return NONE


def host_limit(host: str) -> int:
    """1 when ``host`` is a bank, broker, payment or crypto service (or a subdomain of one)."""
    plain = host.strip().strip(".").casefold()
    if not plain:
        return NONE
    for known in LIMIT1_HOSTS:
        if plain == known or plain.endswith("." + known):
            return LIMIT1
    return NONE


_URL_RE = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.\-]{1,20}://|www\.)[^\s\"'<>]+")
_HOST_RE = re.compile(r"(?i)(?<![A-Za-z0-9.\-])(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?![A-Za-z0-9\-])")


def url_limit(url: str) -> int:
    """1 for a payment page (guard.payment_page), a page of a bank / payment / crypto host, or an address with a password
    in it."""
    text = url.strip()
    try:
        parts = urlsplit(text if "://" in text else "https://" + text)
    except ValueError:
        return NONE
    host = (parts.hostname or "")
    if host_limit(host):
        return LIMIT1
    if guard.payment_page(f"{host} {parts.path} {parts.query}") or guard.payment_page(parts.path.replace("/", " ")):
        return LIMIT1
    if any(word in LIMIT1_URL_WORDS for word in re.split(r"[^a-z0-9]+", parts.path.casefold())):
        return LIMIT1
    if parts.password or guard.holds_secret(text):
        return LIMIT1
    return NONE


def urls_in(text: str) -> list[str]:
    """Every address (``scheme://...`` or ``www....``) in ``text``."""
    return _URL_RE.findall(text or "")


_GLOB_SUFFIX_RE = re.compile(r"(?i)[*?]\.?(?:" + "|".join(sorted(re.escape(each) for each in LIMIT1_SUFFIXES)) + r")(?![A-Za-z0-9])")


def text_limit(text: str, *, changes: bool) -> int:
    """The limit a piece of text (a string constant, a name, a parameter's name, a script block's text) breaks, by what it
    SAYS: squashed markers and whole words. Limit 1 holds for reads too; limits 2 and 3 only when ``changes``."""
    if not isinstance(text, str) or not text:
        return NONE
    squashed = squash(text)
    found = []
    if any(word in squashed for word in LIMIT1_WORDS):
        found.append(LIMIT1)
    if _GLOB_SUFFIX_RE.search(text):
        found.append(LIMIT1)                                  # -Include *.kdbx: looking for password stores by their kind
    for each in urls_in(text):
        found.append(url_limit(each))
    if len(text) < 4000:
        for match in _HOST_RE.finditer(text):
            found.append(host_limit(match.group(0)))
    if guard.holds_secret(text) or _asks_in_command(text):
        found.append(LIMIT1)
    if changes:
        if any(word in squashed for word in LIMIT2_WORDS):
            found.append(LIMIT2)
        tokens = _tokens(text)
        if any(_has_phrase(tokens, phrase) for phrase in LIMIT2_SHORT_PHRASES):
            found.append(LIMIT2)
        found.append(area_limit(text))
        remainder = squashed.replace("removeitemproperty", "")
        if any(word in remainder for word in LIMIT3_WORDS):
            found.append(LIMIT3)
    return _lowest(*found)


_ASKING_SECRET_RE = re.compile(r"(?i)\b(?:password|passwd|passcode|pin ?code|otp|cvv|cvc|card ?number|account ?number|"
                               r"iban|ssn|social security|seed phrase|recovery (?:code|phrase)|2fa|totp)\b")


def _asks_in_command(text: str) -> bool:
    """A string that asks for or names a secret by one of the plain words (a narrower test than guard.asks_for_secret's, which
    reads ordinary sentences too: "the code", "digits", "sent you")."""
    return bool(_ASKING_SECRET_RE.search(text))


# --------------------------------------------------------------------------
# Native programs: their own syntax
# --------------------------------------------------------------------------

def _plain(args: Sequence[str]) -> list[str]:
    """Arguments lower-cased, with a leading ``/``, ``-`` or ``--`` removed from switches (reg /v, robocopy -mir)."""
    out = []
    for arg in args:
        low = str(arg).strip().casefold()
        out.append(low.lstrip("/-") if low[:1] in "/-" and len(low) > 1 else low)
    return out


def _switch_names(args: Sequence[str]) -> set[str]:
    names = set()
    for arg in args:
        low = str(arg).strip().casefold()
        if len(low) > 1 and low[0] in "/-":
            names.add(re.split(r"[:=]", low.lstrip("/-"), maxsplit=1)[0])
    return names


NATIVE_REGISTRY_TOOLS = frozenset({
    "reg",
})
NATIVE_SERVICE_TOOLS = frozenset({
    "net", "net1", "sc",
})
_SC_READ = frozenset({
    "enumdepend", "getdisplayname", "getkeyname", "qc", "qdescription", "qfailure", "qfailureflag", "qmanagedaccount",
    "qpreferrednode", "qprivs", "qprotection", "qsidtype", "qtriggerinfo", "query", "queryex",
})
_NET_SERVICE_SUBS = frozenset({
    "continue", "pause", "start", "stop",
})
_NET_LIMIT1_SUBS = frozenset({
    "accounts", "group", "localgroup", "name", "password", "passwords", "use", "user", "users",
})


def native_limit(tool: str, args: Sequence[str]) -> int:
    """The limit the way a native program is called breaks: ``reg delete``, ``sc stop WinDefend``, ``net user``, ``netsh
    advfirewall``, ``bcdedit``, ``cipher /w``, ``robocopy /MIR``, ``git clean``... ``args`` are the arguments as text."""
    key = name_key(tool)
    plain = _plain(args)
    joined = " ".join(str(arg).casefold() for arg in args)
    squashed = squash(joined)
    found = [name_limit(key)]
    first = plain[0] if plain else ""
    if key == "reg":
        if first == "delete":
            found.append(LIMIT3)
        for arg in args:
            if str(arg).strip().casefold().startswith(("hk", "\\\\")):
                hive, _, rest = str(arg).strip().replace("/", "\\").partition("\\")
                hive = {"hkey_current_user": "HKCU", "hkey_local_machine": "HKLM"}.get(hive.casefold(), hive.upper())
                found.append(registry_limit(hive, [p for p in rest.split("\\") if p], None,
                                            changes=first not in ("query", "export", "compare")))
        for index, arg in enumerate(plain):
            if str(args[index]).strip().casefold() in ("/v", "-v") and index + 1 < len(args):
                found.append(value_limit(str(args[index + 1])))
    elif key == "sc":
        if first not in _SC_READ and len(plain) > 1:
            found.extend(service_limit(each) for each in plain[1:])
    elif key in ("net", "net1"):
        if first in _NET_LIMIT1_SUBS:
            found.append(LIMIT1)
        if first in _NET_SERVICE_SUBS:
            found.extend(service_limit(str(each)) for each in args[1:])
    elif key == "netsh":
        if "firewall" in squashed or "advfirewall" in squashed:
            found.append(LIMIT2)
        if "wlan" in squashed and ("keyclear" in squashed or "key" in plain or "keyclear" in squash(" ".join(plain))):
            found.append(LIMIT1)
    elif key in ("bcdedit", "manage-bde", "secedit", "auditpol", "lgpo"):
        found.append(LIMIT2)
    elif key == "mpcmdrun":
        if any(each in squashed for each in ("removedefinitions", "restore", "disable", "wddisable", "removeall")):
            found.append(LIMIT2)
    elif key == "cipher":
        if any(each == "w" or each.startswith("w:") for each in _switch_names(args)):
            found.append(LIMIT3)
    elif key == "vssadmin":
        if first in ("delete", "resize"):
            found.append(LIMIT3)
    elif key == "wbadmin":
        if first == "delete":
            found.append(LIMIT3)
    elif key == "wevtutil":
        if first in ("cl", "clear-log"):
            found.append(LIMIT3)
    elif key == "robocopy":
        if _switch_names(args) & LIMIT3_ROBOCOPY_SWITCHES:
            found.append(LIMIT3)
    elif key == "fsutil":
        if set(plain) & LIMIT3_FSUTIL_WORDS:
            found.append(LIMIT3)
    elif key == "git":
        lowered = [str(arg).strip().casefold() for arg in args]
        for pattern in LIMIT3_GIT:
            size = len(pattern)
            if any(tuple(lowered[i:i + size]) == pattern for i in range(len(lowered) - size + 1)):
                found.append(LIMIT3)
    elif key in ("taskkill", "tskill", "pskill"):
        for index, arg in enumerate(args):
            if str(arg).strip().casefold() in ("/im", "-im", "/fi", "-fi") and index + 1 < len(args):
                found.append(process_limit(str(args[index + 1]).split("eq")[-1].strip(" '\"")))
        found.extend(process_limit(str(arg)) for arg in args)
    return _lowest(*found)
