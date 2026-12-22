"""Report profiles. LEGACY is the live renderer. Every other profile is opt-in."""

REPORT_PROFILES = (
    'LEGACY',
    'QUANT_GRID',
    'QUAL_GRID',
    'KEY_VALUE',
    'NARRATIVE',
    'SUSCEPTIBILITY',
    'COMPOSITE',
    'PANEL',
)

DISCIPLINES = (
    'GENERAL',
    'CHEMISTRY',
    'HAEMATOLOGY',
    'MICROBIOLOGY',
    'HISTOPATHOLOGY',
    'CYTOPATHOLOGY',
    'IMMUNOLOGY',
    'ENDOCRINOLOGY',
)

DESK_DISCIPLINES = {
    'histopathology': 'HISTOPATHOLOGY',
    'cytopathology': 'CYTOPATHOLOGY',
    'microbiology': 'MICROBIOLOGY',
}

COLUMN_ROLES = ('NAME', 'RESULT', 'UNIT', 'REFERENCE', 'METHOD', 'COMMENT')

METHOD_COLUMN_PROFILES = frozenset({'QUANT_GRID', 'QUAL_GRID', 'COMPOSITE'})
GRID_PROFILES = frozenset({'QUANT_GRID', 'QUAL_GRID', 'COMPOSITE'})


def profile_of(template):
    """Profile code from a format snapshot dict or a ResultTemplate."""
    if template is None:
        return 'LEGACY'
    if isinstance(template, dict):
        raw = template.get('report_profile') or 'LEGACY'
    else:
        raw = getattr(template, 'report_profile', None) or 'LEGACY'
    code = str(raw).strip().upper()
    return code if code in REPORT_PROFILES else 'LEGACY'


def columns_for(template):
    """Print columns. LEGACY ignores stored roles and keeps the four live captions."""
    template = template or {}
    profile = profile_of(template)
    captions = (
        template.get('column_caption_1') or 'Test',
        template.get('column_caption_2') or 'Result',
        template.get('column_caption_3') or 'Units',
        template.get('column_caption_4') or 'Biological Reference Interval',
    )
    if profile == 'LEGACY':
        return [
            {'role': 'NAME', 'caption': captions[0]},
            {'role': 'RESULT', 'caption': captions[1]},
            {'role': 'UNIT', 'caption': captions[2]},
            {'role': 'REFERENCE', 'caption': captions[3]},
        ]
    stored = []
    for item in template.get('columns') or []:
        role = str(item.get('role') or '').strip().upper()
        if role not in COLUMN_ROLES:
            continue
        stored.append({'role': role, 'caption': item.get('caption') or _default_caption(role, captions)})
    if stored:
        return stored
    if profile == 'QUAL_GRID':
        return [
            {'role': 'NAME', 'caption': captions[0]},
            {'role': 'RESULT', 'caption': captions[1]},
            {'role': 'METHOD', 'caption': 'Method'},
        ]
    if profile in ('KEY_VALUE', 'NARRATIVE', 'SUSCEPTIBILITY', 'PANEL'):
        return []
    return [
        {'role': 'NAME', 'caption': captions[0]},
        {'role': 'RESULT', 'caption': captions[1]},
        {'role': 'UNIT', 'caption': captions[2]},
        {'role': 'REFERENCE', 'caption': captions[3]},
        {'role': 'METHOD', 'caption': 'Method'},
    ]


def _default_caption(role, captions):
    return {
        'NAME': captions[0],
        'RESULT': captions[1],
        'UNIT': captions[2],
        'REFERENCE': captions[3],
        'METHOD': 'Method',
        'COMMENT': 'Comment',
    }.get(role, role)
