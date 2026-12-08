"""Deterministic value generators for masking. Pure Python, no Frappe imports.

The same original value always maps to the same fake value for a given salt, so a person's
email is the same fake email in User, Contact and Employee. No new dependency needed.
"""

import hashlib

FIRST = [
	"Alex", "Blake", "Casey", "Drew", "Emery", "Finley", "Gray", "Harper", "Indigo", "Jules",
	"Kai", "Logan", "Morgan", "Nico", "Oakley", "Parker", "Quinn", "Reese", "Sage", "Taylor",
]  # fmt: skip
LAST = [
	"Adams", "Brooks", "Carter", "Dawson", "Ellis", "Foster", "Grant", "Hayes", "Irwin", "Jensen",
	"Keller", "Lowe", "Mason", "Nolan", "Owens", "Pratt", "Quast", "Reyes", "Stone", "Turner",
]  # fmt: skip


def _digest(salt, gen, original):
	return hashlib.sha256(f"{salt}|{gen}|{original}".encode()).hexdigest()


def _pick(items, h, offset=0):
	return items[int(h[offset : offset + 8], 16) % len(items)]


def _digits(h, length):
	source = (h * (length // len(h) + 1))[:length]
	return "".join(str(int(c, 16) % 10) for c in source)


def _first_name(h, original):
	return _pick(FIRST, h)


def _last_name(h, original):
	return _pick(LAST, h, 8)


def _name(h, original):
	return f"{_pick(FIRST, h)} {_pick(LAST, h, 8)}"


def _email(h, original):
	return f"user-{h[:10]}@example.invalid"


def _handle(h, original):
	return f"user{h[:8]}"


def _phone(h, original):
	return "5550" + _digits(h, 6)


def _digits_same_length(h, original):
	return _digits(h, max(len(original), 1))


def _address_line(h, original):
	return f"{int(h[:4], 16) % 900 + 1} Test Street"


def _text(h, original):
	return "REDACTED"


def _blank(h, original):
	return ""


GENERATORS = {
	"first_name": _first_name,
	"last_name": _last_name,
	"name": _name,
	"email": _email,
	"handle": _handle,
	"phone": _phone,
	"digits": _digits_same_length,
	"address_line": _address_line,
	"text": _text,
	"blank": _blank,
}

NAMES = frozenset(GENERATORS)


def mask_value(generator, original, salt):
	"""Return the fake value for `original`. Empty originals stay empty."""
	if original is None or str(original) == "":
		return original
	h = _digest(salt, generator, original)
	return GENERATORS[generator](h, str(original))
