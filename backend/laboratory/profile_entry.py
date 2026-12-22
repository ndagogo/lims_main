"""Save kit rows, narrative sections, and susceptibility lines for a non-legacy format."""
from __future__ import annotations

from laboratory.models import (
    Antibiotic, Organism, ParameterGroup, ResultGroupRow, ResultSectionText, SusceptibilityLine,
)
from laboratory.profiles import profile_of


def profile_allows_extras(template) -> bool:
    return profile_of(template) != 'LEGACY'


def store_profile_entry(result, data) -> None:
    """Replace kit rows, sections, and susceptibility lines posted with this draft.

    LEGACY formats ignore the extra payload, so the current entry form is unchanged.
    """
    template = result.template
    if not profile_allows_extras(template):
        return
    test = result.sample.order.test
    if 'kit_rows' in data:
        result.group_rows.all().delete()
        for index, row in enumerate(data.get('kit_rows') or []):
            group = ParameterGroup.objects.filter(test=test, pk=row.get('group') or 0).first()
            if group is None:
                code = (row.get('group_code') or '').strip()
                if code:
                    group = ParameterGroup.objects.filter(test=test, code__iexact=code).first()
            if group is None:
                continue
            values = row.get('values') if isinstance(row.get('values'), dict) else {}
            if not any(str(value).strip() for value in values.values()):
                continue
            ResultGroupRow.objects.create(
                result=result,
                group=group,
                sort_order=index,
                values={str(key): str(value) for key, value in values.items()},
                show_on_report=str(row.get('show_on_report', True)).lower() not in ('0', 'false', 'no'),
            )
    if 'sections' in data:
        result.section_texts.all().delete()
        for index, row in enumerate(data.get('sections') or []):
            key = (row.get('key') or '').strip()
            body = (row.get('body') or '').strip()
            if not key or not body:
                continue
            ResultSectionText.objects.create(
                result=result,
                key=key[:40],
                title=(row.get('title') or '')[:120],
                body=body,
                display_order=index,
            )
    if 'susceptibility' in data:
        result.susceptibility_lines.all().delete()
        for index, row in enumerate(data.get('susceptibility') or []):
            organism_name = (row.get('organism') or '').strip()
            drug_name = (row.get('antibiotic') or '').strip()
            if not organism_name and not drug_name:
                continue
            organism = Organism.objects.filter(name__iexact=organism_name).first() if organism_name else None
            if organism is None and organism_name:
                organism = Organism.objects.filter(code__iexact=organism_name).first()
            drug = Antibiotic.objects.filter(name__iexact=drug_name).first() if drug_name else None
            if drug is None and drug_name:
                drug = Antibiotic.objects.filter(code__iexact=drug_name).first()
            call = (row.get('interpretation') or '').strip().upper()[:1]
            if call not in ('S', 'I', 'R'):
                call = ''
            SusceptibilityLine.objects.create(
                result=result,
                organism=organism,
                organism_name=organism.name if organism else organism_name[:160],
                antibiotic=drug,
                antibiotic_name=drug.name if drug else drug_name[:160],
                interpretation=call,
                mic=(row.get('mic') or '')[:40],
                sort_order=index,
                show_on_report=True,
            )


def extras_from_post(post, sample_key) -> dict:
    """Read kit, section, and susceptibility fields for one sample on the entry form."""
    key = str(sample_key)
    kits = {}
    for name in post.keys():
        prefix = f'kit-{key}-'
        if not name.startswith(prefix):
            continue
        rest = name[len(prefix):]
        index, _, field = rest.partition('-')
        if not index.isdigit() or not field:
            continue
        kits.setdefault(int(index), {})[field] = (post.get(name) or '').strip()
    kit_rows = []
    for index in sorted(kits):
        values = kits[index]
        group = values.pop('group', '')
        show = values.pop('show', '1')
        kit_rows.append({'group': group, 'values': values, 'show_on_report': show})

    sections = []
    prefix = f'section-{key}-'
    for name in post.keys():
        if not name.startswith(prefix):
            continue
        section_key = name[len(prefix):]
        body = (post.get(name) or '').strip()
        if body:
            sections.append({'key': section_key, 'body': body, 'title': (post.get(f'section-title-{key}-{section_key}') or '')})

    drugs = {}
    for name in post.keys():
        prefix = f'susc-{key}-'
        if not name.startswith(prefix):
            continue
        rest = name[len(prefix):]
        index, _, field = rest.partition('-')
        if not index.isdigit() or not field:
            continue
        drugs.setdefault(int(index), {})[field] = (post.get(name) or '').strip()
    susceptibility = [drugs[index] for index in sorted(drugs)]
    return {'kit_rows': kit_rows, 'sections': sections, 'susceptibility': susceptibility}
