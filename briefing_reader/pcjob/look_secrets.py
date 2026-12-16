"""When the look tool is in doubt about a file (FIX pc-5 item 1): ``guard.scrub_secrets`` takes out what plainly is a key or a
password, but no scrubber finds every password. So a look shows a file's text only when nothing about the file is doubtful; when
something is, the answer is "Jarvis doesn't show that one without the owner's OK" (a card, through one PowerShell command).

``doubtful_name(name)`` and ``doubtful_text(text)`` are True when the name or the text (cleaned and folded: NFKC, accents and
look-alike letters gone, upper and lower case alike, "dbPassword" and "db_password" read as the words they hold) holds a word that
names a secret (password and its kin, in a few languages, a token, a cookie, a card, a bank, a seed ...) as a whole word or a part of
a label, or - for a text - has the shape of something that is a secret whatever it is called: a card number, an IBAN, a list of
codes, a list of plain words (a seed phrase), a long mixed token. False alarms only cost a card; a miss is a leak, so the lists
lean wide. Pure functions, bounded (a text is looked at to ``MAX_TEXT`` characters), never raising.
"""

from __future__ import annotations

import codecs
import html
import re
import unicodedata

from ..desktop import guard

MAX_TEXT = 20_000

# One word each (a plural, or a number after it, counts: "passwords", "pin2").
_WORDS = frozenset({
    "password", "passwd", "pwd", "pw", "passcode", "passphrase", "pin", "secret", "token", "credential", "credentials", "cookie",
    "auth", "oauth", "bearer", "authorization", "otp", "2fa", "mfa", "totp", "seed", "mnemonic", "wallet", "wifi", "ssid", "wpa",
    "psk", "bank", "iban", "cvv", "cvc", "ssn", "passport", "login", "logon", "signin", "licence", "license", "sessionid", "apikey",
    "ifsc", "aadhaar", "aadhar", "keystore", "creds", "cred", "sshpass", "securestring", "cmdkey",
    # "password" in other languages (Latin letters)
    "contrasena", "contrasenia", "clave", "claves", "mdp", "passwort", "kennwort", "kennworter", "zugangsdaten", "senha", "senhas",
    "wachtwoord", "losenord", "sifre", "haslo", "parola", "motdepasse", "pasvard", "paasvard", "pasward", "pasavarda", "gupt",
    "guptshabd", "kunji", "pasword", "passwrd", "paswrd",
})
# Distinctive long words: a token that only CONTAINS one counts ("dbpassword", "mypasswords", "wifipassword").
_LONG = ("password", "passwd", "passcode", "passphrase", "credential", "mnemonic", "apikey", "privatekey", "secretkey", "sessionid",
         "licensekey", "licencekey", "productkey", "accesskey", "authorization", "authtoken", "contrasena", "passwort", "kennwort",
         "motdepasse", "wachtwoord", "recoverycode", "backupcode", "cardnumber", "accountnumber", "routingnumber", "bearer",
         "seedphrase", "recoverykey", "pasvard", "paasvard")
# A token that ENDS with one of these ("mysecret", "githubtoken", "setcookie").
_ENDINGS = ("secret", "token", "cookie")
# Words in a row.
_PHRASES = frozenset({
    ("api", "key"), ("api", "token"), ("private", "key"), ("secret", "key"), ("session", "id"), ("session", "key"),
    ("recovery", "code"), ("recovery", "key"), ("recovery", "phrase"), ("backup", "code"), ("backup", "key"), ("security", "code"),
    ("card", "number"), ("card", "no"), ("account", "number"), ("account", "no"), ("acct", "number"), ("routing", "number"),
    ("routing", "no"), ("sort", "number"), ("sort", "code"), ("tax", "id"), ("license", "key"), ("licence", "key"),
    ("product", "key"), ("access", "key"), ("credit", "card"), ("debit", "card"), ("social", "security"), ("pass", "word"),
    ("pass", "phrase"), ("pass", "code"), ("mot", "de", "passe"), ("palavra", "passe"), ("parola", "d", "ordine"),
    ("gupt", "shabd"), ("unlock", "code"), ("door", "code"), ("entry", "code"), ("gate", "code"), ("net", "use"), ("pin", "code"),
})
# Words that only a NAME says (a text may use them freely): a file called recovery.txt, banking.txt, router.txt ...
_NAME_WORDS = frozenset({
    "recovery", "banking", "private", "confidential", "router", "crypto", "bitcoin", "ledger", "metamask", "visa", "mastercard", "paypal",
    "venmo", "cards", "card", "serial", "serials", "credz", "authentication", "gpg", "key", "keys", "keychain", "signins", "secrets",
    "wallets", "accounts", "passwoerter",
})
_NAME_PHRASES = frozenset({("sign", "in"), ("sign", "ins"), ("tax", "info"), ("master", "key"), ("do", "not", "share"), ("log", "in")})
# Names of registry values that hide their data on top of that (the same words, and these).
_VALUE_WORDS = frozenset({"hash", "salt", "recovery", "blob", "dpapi", "key", "keys", "networkkey"})
# Ordinary words that name a secret only with a number near them (three digits or more on the same line or the next): "alarm: 8823".
_NUMBER_WORDS = frozenset({"combination", "combo", "keypad", "alarm", "locker", "padlock", "safe", "garage", "dob", "birthdate", "birthday"})
_NUMBER_PHRASES = frozenset({("date", "of", "birth"), ("birth", "date")})
# "password" and kin in other scripts (checked in the text itself, before look-alike letters are read as Latin ones).
_OTHER = ("\u5bc6\u7801", "\u5bc6\u78bc", "\u043f\u0430\u0440\u043e\u043b", "\u30d1\u30b9\u30ef\u30fc\u30c9", "\uc554\ud638",
          "\ube44\ubc00\ubc88\ud638", "\u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631", "\u05e1\u05d9\u05e1\u05de\u05d4",
          "\u0e23\u0e2b\u0e31\u0e2a\u0e1c\u0e48\u0e32\u0e19", "\u03ba\u03c9\u03b4\u03b9\u03ba\u03cc\u03c2", "\u092a\u093e\u0938\u0935\u0930\u094d\u0921",
          "\u0938\u0902\u0915\u0947\u0924\u0936\u092c\u094d\u0926")
# Command lines and the like that carry a password with no label: "pass: x", DB_PASS=x, curl -u, mysql -p, "bob@x.com / value".
_COMMAND_RE = re.compile(
    r"(?i)(?<![a-z0-9])pass\s*[:=]|[_/\-]pass(?![a-z0-9])|\bcurl\b[^\n]{0,200}\s-u\b|\bmysql\b[^\n]{0,200}\s-p|"
    r"[\w.+-]+@[\w-]+\.[\w.-]+\s*[/|]\s*\S{4,}")
_TAG_FIRST, _TAG_LAST, _TAG_OFFSET = 0xE0020, 0xE007E, 0xE0000

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SPACED_RE = re.compile(r"(?<![a-z0-9])(?:[a-z][ .\-_]){3,}[a-z](?![a-z0-9])")
_LEET = str.maketrans({"@": "a", "$": "s", "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "!": "i"})


def fold(text: str) -> str:
    """``text`` as one casefolded reading: NFKC (full-width letters are plain ones), look-alike Cyrillic and Greek letters as Latin
    ones, accents gone, camel case split into words."""
    plain = _untag(unicodedata.normalize("NFKC", text[:MAX_TEXT]))
    plain = guard.strip_hidden(plain).translate(guard._LOOKALIKES)
    plain = _CAMEL_RE.sub(" ", plain)
    plain = unicodedata.normalize("NFD", plain)
    return "".join(char for char in plain if unicodedata.category(char) != "Mn").casefold()


def _untag(text: str) -> str:
    """Tag characters (invisible) read as the ASCII letters they spell."""
    return "".join(chr(ord(char) - _TAG_OFFSET) if _TAG_FIRST <= ord(char) <= _TAG_LAST else char for char in text)


_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _decoded(text: str) -> list[str]:
    """The text again as it reads once HTML entities, JSON \\u escapes and rot13 are undone (the text itself too)."""
    base = text[:MAX_TEXT]
    return [base, html.unescape(base), _UNICODE_ESCAPE_RE.sub(lambda match: chr(int(match.group(1), 16)), base), codecs.encode(base, "rot13")]


def _readings(text: str) -> list[list[str]]:
    """The word lists a text is read as: as written, with its camel case joined, with letters spaced out joined, and as leet; and
    the same of its HTML-entity, JSON-escape and rot13 readings."""
    out: list[list[str]] = []
    seen: set[int] = set()
    for each in _decoded(text):
        folded = fold(each)
        joined = unicodedata.normalize("NFD", _untag(unicodedata.normalize("NFKC", each)))
        joined = "".join(char for char in joined if unicodedata.category(char) != "Mn").casefold().translate(guard._LOOKALIKES)
        for source in (folded, joined, _SPACED_RE.sub(lambda match: re.sub(r"[ .\-_]", "", match.group(0)), folded)):
            for tokens in (_TOKEN_RE.findall(source), _TOKEN_RE.findall(source.translate(_LEET))):
                if hash(tuple(tokens)) not in seen:
                    seen.add(hash(tuple(tokens)))
                    out.append(tokens)
    return out


def _other_scripts(text: str) -> bool:
    plain = unicodedata.normalize("NFKC", text[:MAX_TEXT]).casefold()
    return any(word in plain for word in _OTHER)


def _forms(token: str) -> tuple[str, ...]:
    """A token as written, without the digits after it, and without its plural s ("passwords", "pin2", "ids")."""
    base = token.rstrip("0123456789") or token
    return (token, base, base[:-1]) if base.endswith("s") else (token, base)


def _hit(token: str) -> bool:
    if any(form in _WORDS for form in _forms(token)):
        return True
    if len(token) > 6 and any(word in token for word in _LONG):
        return True
    return len(token) > 6 and token.endswith(_ENDINGS)


def _by_first(phrases: frozenset[tuple[str, ...]]) -> dict[str, tuple[tuple[str, ...], ...]]:
    table: dict[str, list[tuple[str, ...]]] = {}
    for phrase in phrases:
        table.setdefault(phrase[0], []).append(phrase)
    return {word: tuple(found) for word, found in table.items()}


_PHRASE_TABLE = _by_first(_PHRASES)
_NAME_PHRASE_TABLE = _by_first(_PHRASES | _NAME_PHRASES)


def _says(tokens: list[str], extra: frozenset[str] = frozenset(), table: dict[str, tuple[tuple[str, ...], ...]] | None = None) -> bool:
    table = _PHRASE_TABLE if table is None else table
    forms = [_forms(token) for token in tokens]
    for at, token in enumerate(tokens):
        if _hit(token) or (extra and any(form in extra for form in forms[at])):
            return True
        for form in forms[at]:
            for phrase in table.get(form, ()):
                if at + len(phrase) <= len(tokens) and all(word in forms[at + step] for step, word in enumerate(phrase) if step):
                    return True
    return False


def doubtful_name(name: str, *, value_name: bool = False) -> bool:
    """A file name, a registry value's name ... that says a secret word (a name also: recovery, banking, router ...; a registry value's
    name also: hash, salt, key ...)."""
    try:
        text = str(name)
        extra = _NAME_WORDS | _VALUE_WORDS if value_name else _NAME_WORDS
        return _other_scripts(text) or any(_says(tokens, extra, _NAME_PHRASE_TABLE) for tokens in _readings(text))
    except Exception:  # noqa: BLE001 - in doubt, it is doubtful
        return True


# ---- shapes --------------------------------------------------------------------------------------------------------------------

_CARD_RE = re.compile(r"(?<![0-9])(?:\d[ -]?){12,18}\d(?![0-9])")
_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{3,4}){3,8}(?![A-Za-z0-9])")
_BULLET_RE = re.compile(r"^\s*(?:[-*•+>]|\d{1,3}[.)])\s+")
_CODE_RE = re.compile(r"[A-Za-z0-9]{2,}(?:[-_][A-Za-z0-9]{2,})*")
_PLAIN_WORD_RE = re.compile(r"[A-Za-z]{3,10}")
_PLACE_RE = re.compile(r"\(?\d{1,2}[.):]?")                   # the number of a word in a numbered list: "1 apple 2 river"
# Words sentences are full of and the lists seed phrases are made from do not hold: one of them ends a run of plain words.
_PROSE = frozenset({"the", "and", "for", "with", "from", "are", "was", "were", "not", "but", "your", "has", "its", "which", "their", "our",
                    "been", "these", "those", "them", "his", "her", "she"})
_GRID = (1, 2, 3, 4, 6)                                    # how many words a line of a written-down seed phrase has
_SSN_RE = re.compile(r"(?<![\w-])\d{3}([- ])\d{2}\1\d{4}(?![\w-])")
_PRODUCT_KEY_RE = re.compile(r"(?<![A-Za-z0-9-])(?:[A-Za-z0-9]{5}-){4}[A-Za-z0-9]{5}(?![A-Za-z0-9-])")
_NINE_RE = re.compile(r"(?<![\w.-])\d{9}(?![\w-])")
# A login with no label. "admin:Hunter2hunter" (no space after the colon, which is not how config files write a value; letters and
# digits, not an address) and "netflix: pat / horsebattery9".
_PAIR_RE = re.compile(r"(?<![^\s\"',;|])[A-Za-z][\w.@+-]*:(?=[^\s:/\\]*[A-Za-z]{3})(?=[^\s:/\\]*\d)[^\s:/\\.,;|\"']{6,40}(?![^\s,;|\"'])")
_SLASH_RE = re.compile(r":\s*[\w.@+-]+\s+/\s+(?=\S*[A-Za-z])(?=\S*\d)\S{6,40}")
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_\-]{20,}")
# One word with a small letter, a capital, a digit and a sign people put in passwords ("Summer2024!").
_STRONG_RE = re.compile(r"(?<![^\s,;|\"'(=:])(?=\S*[a-z])(?=\S*[A-Z])(?=\S*[0-9])(?=\S*[!@#$%^&*?~])[A-Za-z0-9!@#$%^&*?~._+\-]{8,40}(?![^\s,;|\"')])")
_GUID_RE = re.compile(r"\{?[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}?")
_CODE_RUN = 3
_WORD_RUN = 12


def _luhn(digits: str) -> bool:
    total = 0
    for place, char in enumerate(reversed(digits)):
        number = int(char)
        if place % 2:
            number *= 2
            number -= 9 if number > 9 else 0
        total += number
    return total % 10 == 0


def _card(text: str) -> bool:
    """A card number that passes Luhn: whole groups of digits (4111 1111 1111 1111, with an expiry date or a code after it too), or
    the start or the end of one long run of digits."""
    for match in _CARD_RE.finditer(text):
        groups = re.findall(r"\d+", match.group(0))
        whole = "".join(groups)
        candidates = [whole[:size] for size in range(13, 20)] + [whole[-size:] for size in range(13, 20)]
        for first in range(len(groups)):
            joined = ""
            for group in groups[first:]:
                joined += group
                candidates.append(joined)
        if any(13 <= len(each) <= 19 and _luhn(each) for each in candidates):
            return True
    return False


def _iban(text: str) -> bool:
    return any(15 <= len(re.sub(r"\s", "", match.group(0))) <= 34 for match in _IBAN_RE.finditer(text))


def _code_like(line: str) -> bool:
    token = _BULLET_RE.sub("", line).strip()
    groups = token.split(" ")
    if len(groups) > 1:                                        # "1234 5678": groups of one length
        token = "-".join(groups) if len({len(group) for group in groups}) == 1 and 3 <= len(groups[0]) <= 6 else ""
    return 6 <= len(token) <= 40 and _CODE_RE.fullmatch(token) is not None and any(char.isdigit() for char in token)


def _code_row(line: str) -> bool:
    """Three or more codes of one shape on a line, after a label or not: "Codes: 1234 5678, 2345 6789, 3456 7890"."""
    items = [item.strip() for item in re.split(r"[,;|]", line.rpartition(":")[2])]
    shapes = [tuple(len(group) for group in re.split(r"[-_ ]", item)) if _code_like(item) else () for item in items]
    return any(shapes.count(shape) >= _CODE_RUN for shape in set(shapes) if shape and shape != (4, 2, 2))      # (a row of dates is not)


def _plain_words(line: str) -> list[str]:
    """The words of a line, without the commas between them and the numbers that only count them."""
    return [word for word in re.split(r"[\s,;]+", _BULLET_RE.sub("", line).strip()) if word and not _PLACE_RE.fullmatch(word)]


def _word_run(words: list[str]) -> bool:
    """Twelve plain words in a row. A word that sentences are full of and seed phrases never hold ("the", "with") ends a run."""
    run = 0
    for word in words:
        run = run + 1 if _PLAIN_WORD_RE.fullmatch(word) and word.casefold() not in _PROSE else 0
        if run >= _WORD_RUN:
            return True
    return False


def _lists(text: str) -> bool:
    codes = words = width = 0
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue                                          # an empty line does not end a list
        codes = codes + 1 if _code_like(stripped) else 0
        if codes >= _CODE_RUN or _code_row(stripped):
            return True
        many = _plain_words(stripped)
        if _word_run(many):
            return True                                       # twelve plain words in a row on a line
        plain = len(many) in _GRID and all(_PLAIN_WORD_RE.fullmatch(word) for word in many)
        words = (words if len(many) == width else 0) + len(many) if plain else 0
        width = len(many)
        if words >= _WORD_RUN:
            return True                                       # twelve of them in lines of one, two, three, four or six
    return False


def _routing(text: str) -> bool:
    """A US bank routing number: nine digits that pass its checksum and start as one does."""
    for match in _NINE_RE.finditer(text):
        digits = [int(char) for char in match.group(0)]
        start = digits[0] * 10 + digits[1]
        if any(digits) and (start <= 12 or 21 <= start <= 32 or 61 <= start <= 72 or start == 80) and (
                sum(digit * weight for digit, weight in zip(digits, (3, 7, 1) * 3)) % 10 == 0):
            return True
    return False


def _number_word(text: str) -> bool:
    """A word that names a secret only with a number near it ("alarm: 8823", "Safe combination" and "12-34-56" on the next line)."""
    lines = [line for line in fold(text).split("\n") if line.strip()]
    for at, line in enumerate(lines):
        tokens = _TOKEN_RE.findall(line)
        said = any(form in _NUMBER_WORDS for token in tokens for form in _forms(token)) or any(
            tuple(tokens[spot:spot + len(phrase)]) == phrase for phrase in _NUMBER_PHRASES for spot in range(len(tokens)))
        if said and any(sum(char.isdigit() for char in near) >= 3 for near in lines[at:at + 2]):
            return True
    return False


def _mixed_token(text: str) -> bool:
    return any(any(char.isalpha() for char in match.group(0)) and any(char.isdigit() for char in match.group(0))
               for match in _LONG_TOKEN_RE.finditer(text))


def secret_shape(text: str) -> bool:
    """The text has a shape that is a secret whatever it is called (a card number that passes Luhn, an IBAN, three or more lines of
    one code each, twelve or more plain words on one line or one to a line, one token of 20 or more characters of letters and
    digits, one word that is made like a strong password, a social security number, a US routing number, a 5x5 product key, a
    "name:password" pair)."""
    try:
        plain = unicodedata.normalize("NFKC", text[:MAX_TEXT])
        return _card(plain) or _iban(plain) or _lists(plain) or _mixed_token(plain) or _routing(plain) or any(
            shape.search(plain) for shape in (_STRONG_RE, _SSN_RE, _PRODUCT_KEY_RE, _PAIR_RE, _SLASH_RE))
    except Exception:  # noqa: BLE001 - in doubt, it is doubtful
        return True


def doubtful_text(text: str) -> bool:
    """A text (already cleaned) that says a secret word, carries a password with no label, or has a secret's shape."""
    try:
        if _other_scripts(text) or _number_word(text) or _COMMAND_RE.search(unicodedata.normalize("NFKC", text[:MAX_TEXT])):
            return True
        return any(_says(tokens) for tokens in _readings(text)) or secret_shape(text)
    except Exception:  # noqa: BLE001 - in doubt, it is doubtful
        return True


def doubtful_value(text: str) -> bool:
    """A registry value's text (already cleaned) that is in doubt: as ``doubtful_text``, except that a GUID, which the registry is
    full of, is nobody's secret."""
    try:
        return doubtful_text(_GUID_RE.sub(" ", text))
    except Exception:  # noqa: BLE001 - in doubt, it is doubtful
        return True
