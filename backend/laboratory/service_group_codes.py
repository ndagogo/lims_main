"""Service group digits are unique. Sample IDs embed exactly one digit."""

DIGIT_SEQUENCE = '1234567890'


def next_free_service_group_digit(used):
    """Next unused digit in order 1, 2, 3 … 9, then 0. None when every digit is taken."""
    taken = set(used)
    return next((digit for digit in DIGIT_SEQUENCE if digit not in taken), None)


def plan_unique_service_group_codes(groups):
    """Keep the earliest group on each code. Later duplicates move to the next free digit.

    ``groups`` are objects with ``pk``, ``code``, ``created_at``, and ``name``.
    Returns ``{pk: new_code}`` for groups that must change.
    """
    ordered = sorted(groups, key=lambda group: (group.created_at, group.pk))
    kept = {}
    movers = []
    for group in ordered:
        code = (group.code or '').strip()
        if code and code not in kept:
            kept[code] = group.pk
            continue
        movers.append(group)
    used = set(kept)
    changes = {}
    for group in movers:
        digit = next_free_service_group_digit(used)
        if digit is None:
            raise ValueError(
                f'Service group "{getattr(group, "name", group.pk)}" cannot take a unique digit. '
                'Digits 1–9 and 0 are all in use.'
            )
        used.add(digit)
        changes[group.pk] = digit
    return changes
