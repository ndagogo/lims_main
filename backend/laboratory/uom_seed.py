"""Standard laboratory units of measurement."""

DEFAULT_UNITS = [
    ('GDL', 'Grams per decilitre', 'g/dL'),
    ('GL', 'Grams per litre', 'g/L'),
    ('MGDL', 'Milligrams per decilitre', 'mg/dL'),
    ('MGL', 'Milligrams per litre', 'mg/L'),
    ('UGDL', 'Micrograms per decilitre', 'µg/dL'),
    ('UGL', 'Micrograms per litre', 'µg/L'),
    ('NGML', 'Nanograms per millilitre', 'ng/mL'),
    ('PGML', 'Picograms per millilitre', 'pg/mL'),
    ('MMOLL', 'Millimoles per litre', 'mmol/L'),
    ('UMOLL', 'Micromoles per litre', 'µmol/L'),
    ('NMOLL', 'Nanomoles per litre', 'nmol/L'),
    ('UL', 'Units per litre', 'U/L'),
    ('IUL', 'International units per litre', 'IU/L'),
    ('IUML', 'International units per millilitre', 'IU/mL'),
    ('MIUML', 'Milli-international units per millilitre', 'mIU/mL'),
    ('X109', 'Times 10 to the 9 per litre', '10^9/L'),
    ('X1012', 'Times 10 to the 12 per litre', '10^12/L'),
    ('CELLS', 'Cells per microlitre', 'cells/µL'),
    ('PCT', 'Percent', '%'),
    ('FL', 'Femtolitres', 'fL'),
    ('PG', 'Picograms', 'pg'),
    ('MMHR', 'Millimetres per hour', 'mm/hr'),
    ('SEC', 'Seconds', 'sec'),
    ('RATIO', 'Ratio', 'ratio'),
    ('ML', 'Millilitres', 'mL'),
    ('ULIT', 'Microlitres', 'µL'),
    ('CFUML', 'Colony forming units per millilitre', 'CFU/mL'),
    ('COPIES', 'Copies per millilitre', 'copies/mL'),
    ('MMHG', 'Millimetres of mercury', 'mmHg'),
    ('MOSM', 'Milliosmoles per kilogram', 'mOsm/kg'),
    ('TITRE', 'Titre', 'titre'),
    ('PH', 'pH', 'pH'),
    ('NONE', 'No unit', '—'),
]


# Units taken from the parameter setup list. Symbols are stored exactly as shown.
CATALOGUE_UNITS = [
    ('Percent', '%'),
    ('Percent sodium chloride', '% Nacl'),
    ('Percent of gated cells', '% Of Gated Cells'),
    ('Percent of gated leukocyte', '% Of Gated Leukocyte'),
    ('Percent of gated lymphocytes', '% Of Gated Lymphocytes'),
    ('Percent of granulocytes', '% Of Granulocytes'),
    ('Per cubic millimetre', '/c.mm'),
    ('Per cubic millimetre', '/cumm'),
    ('Per high power field', '/HPF'),
    ('Per microlitre', '/uL'),
    ('Micrograms per 24 hours', 'µg/24 hrs'),
    ('Micrograms per gram', 'µg/g'),
    ('Micrograms per gram creatinine', 'µg/g Creatinine'),
    ('Micrograms per gram creatinine', 'µg/g creatinine'),
    ('Micrograms per milligram', 'µg/mg'),
    ('Micrograms per millilitre', 'µg/mL'),
    ('Micro international units per millilitre', 'µIU/mL'),
    ('100 tests', '100 TESTS'),
    ('20 tests', '20 TESTS'),
    ('200 tests', '200 TESTS'),
    ('30 tests', '30 TESTS'),
    ('40 tests', '40 TESTS'),
    ('50 tests', '50 TESTS'),
    ('60 tests', '60 TESTS'),
    ('A I', 'A I'),
    ('aaa/88', 'aaa/88'),
    ('APLU per millilitre', 'APLU/mL'),
    ('Arbitrary units per millilitre', 'AU/mL'),
    ('Box', 'BOX'),
    ('Beats per minute', 'bpm'),
    ('Cubic millimetre', 'c.mm'),
    ('Cubic centimetre', 'cc'),
    ('Cells per high power field', 'Cells / HPF'),
    ('Cells per microlitre', 'Cells/u'),
    ('Cells per microlitre', 'Cells/µL'),
    ('Cells per cubic millimetre', 'Cells/cmm'),
    ('Cells per cubic millimetre', 'Cells/cumm'),
    ('Cells per cubic millimetre', 'cells/mm3'),
    ('Centimetre times 10 to the 6', 'cm x 10^6'),
    ('Co/S', 'Co/S'),
    ('Days', 'Days'),
    ('Dilution', 'Dilution'),
    ('EDTA purple', 'EDTA/PURPLE'),
    ('ELISA units per millilitre', 'EU/mL'),
    ('Femtolitres', 'fl'),
    ('Grams per day', 'gm/day'),
    ('Grams per decilitre', 'gm/dL'),
    ('Grams per gram creatinine', 'gm/gm creatinine'),
    ('Grams', 'gms'),
    ('Grams per day', 'gms/day'),
    ('Grams per decilitre', 'gms/dl'),
    ('GPL units per millilitre', 'GPLU/mL'),
    ('Hours', 'Hours'),
    ('International units per millilitre', 'I.Units/ml'),
    ('Index', 'Index'),
    ('Index value', 'Index Value'),
    ('Index per millilitre', 'Index/ml'),
    ('Kilocalories', 'KCAL'),
    ('Kilograms', 'Kg'),
    ('Kilograms per square metre', 'Kg/m2'),
    ('Kit', 'KIT'),
    ('Kilounits per litre', 'kU/L'),
    ('Kilounits per second', 'kU/s'),
    ('Kilounits of antibody per litre', 'kUA/L'),
    ('Litres per day', 'L/Day'),
    ('Litres per day', 'Litres/Day'),
    ('Molar', 'M'),
    ('Moles per millilitre', 'M/ml'),
    ('Milligrams per 24 hours', 'mg/24 hrs'),
    ('Milligrams per day', 'mg/day'),
    ('Milligrams per gram creatinine', 'mg/gm Creatinine'),
    ('Milligrams per kilogram per day', 'mg/kg/day'),
    ('Milligrams per millimole', 'mg/mmol'),
    ('Micromoles per second', 'mic/sec'),
    ('Micrograms per day', 'micrograms/day'),
    ('Million per ejaculate', 'Million /Ejaculate'),
    ('Million per millilitre', 'Million/ml'),
    ('Millions per cubic millimetre', 'millions/cumm'),
    ('Minutes and seconds', 'min / sec'),
    ('Minutes', 'Minutes'),
    ('Millilitres per day', 'mL/day'),
    ('Millilitres per minute', 'mL/min'),
    ('Millimetres', 'mm'),
    ('Millimoles per 24 hours', 'mmol/24hr'),
    ('Millimoles per day', 'mmol/day'),
    ('Millimoles per gram creatinine', 'mmol/g creatinine'),
    ('Millimoles per mole creatinine', 'mmol/mol creatinine'),
    ('Millimoles per gram creatinine', 'mmol^g Creatinine'),
    ('Months', 'Months'),
    ('Milliosmoles per litre', 'mOsm/L'),
    ('MPL units per millilitre', 'MPLU/mL'),
    ('Sodium chloride', 'Nacl'),
    ('Sodium chloride grams per litre', 'Nacl g/L'),
    ('Nanograms FEU per millilitre', 'ng FEU/ml'),
    ('Nanograms per decilitre', 'ng/dL'),
    ('Nanograms per litre', 'ng/L'),
    ('Nanograms per millilitre hour', 'ng/mL.h'),
    ('Nanomoles per day', 'nmol/day'),
    ('Nanomoles per hour per milligram', 'nmol/hr/mg'),
    ('Nanomoles per minute per millilitre', 'nmol/min/mL'),
    ('Number', 'NOS'),
    ('Nephelometric turbidity units', 'NTU'),
    ('PEI units per millilitre', 'PEIU/mL'),
    ('Picograms', 'Picograms'),
    ('Picomoles per litre', 'pmol/L'),
    ('Ratio', 'Ratio'),
    ('Relative units per millilitre', 'RU/mL'),
    ('Sample to cutoff', 'S/Co'),
    ('Signal to noise', 's/n'),
    ('Seconds', 'Seconds'),
    ('Seconds', 'Secs'),
    ('Serological units', 'Sero Units'),
    ('Units per gram haemoglobin', 'U/g Hb'),
    ('Units per millilitre', 'U/mL'),
    ('Micrograms per 24 hours', 'ug/24 hrs'),
    ('Micrograms per 24 hours', 'ug/24hrs'),
    ('Micrograms per decilitre', 'ug/dL'),
    ('Micrograms per gram', 'ug/g'),
    ('Micrograms per gram creatinine', 'ug/g Creatinine'),
    ('Micrograms per gram creatinine', 'ug/g creatinine'),
    ('Micrograms per litre', 'ug/L'),
    ('Micrograms per milligram', 'ug/mg'),
    ('Micrograms per millilitre', 'ug/mL'),
    ('Micro international units per millilitre', 'uIU/mL'),
    ('Micromoles per litre', 'umol/L'),
    ('Units', 'Units'),
    ('Units per litre', 'Units/L'),
    ('Units per millilitre', 'Units/mL'),
    ('Volume percent', 'Vol%'),
    ('Times 10 to the 12 per litre', 'x 10^12/L'),
    ('Times 10 to the 6 per millilitre', 'x 10^6/ml'),
    ('Times 10 to the 9 per litre', 'x 10^9/L'),
    ('Times 10 to the 3 per microlitre', 'x 103/uL'),
    ('Times 10 to the 9 per litre', 'x109/L'),
    ('Years', 'Years'),
]


def _unit_code(symbol, used):
    base = ''.join(ch for ch in symbol.upper() if ch.isalnum())[:20] or 'UNIT'
    code = base
    n = 2
    while code in used:
        suffix = str(n)
        code = base[:20 - len(suffix)] + suffix
        n += 1
    used.add(code)
    return code


def seed_units(apps, schema_editor):
    Unit = apps.get_model('laboratory', 'UnitOfMeasure')
    for code, name, symbol in DEFAULT_UNITS:
        Unit.objects.get_or_create(code=code, defaults={'name': name, 'symbol': symbol, 'is_active': True})
    ensure_catalogue_units(Unit)


def ensure_catalogue_units(Unit):
    """Add any catalogue symbol that is not already stored. Existing symbols stay."""
    used = set(Unit.objects.values_list('code', flat=True))
    existing = set(Unit.objects.values_list('symbol', flat=True))
    for name, symbol in CATALOGUE_UNITS:
        if symbol in existing:
            continue
        Unit.objects.create(
            code=_unit_code(symbol, used),
            name=name[:80],
            symbol=symbol[:40],
            is_active=True,
        )
        existing.add(symbol)


def backfill_format_codes(apps, schema_editor):
    ResultTemplate = apps.get_model('laboratory', 'ResultTemplate')
    n = 0
    for row in ResultTemplate.objects.filter(format_code='').order_by('id'):
        n += 1
        row.format_code = f'FMT{n:04d}'
        row.save(update_fields=['format_code'])
