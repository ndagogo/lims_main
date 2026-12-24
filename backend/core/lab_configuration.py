"""Platform-admin setup for test parameters and result formats."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect

from core.catalog import _audit, _checked, _decimal_or_none, _parse_choices, _text
from core.paging import PAGE_SIZES, paginate
from laboratory.models import (
    AnalyticalMethod, ParameterGender, ParameterGroup, ParameterGroupField, ParameterHelpValue,
    ParameterMultipleValueSet, ReferenceBand, ReferenceRange, ResultTemplate, ResultTemplateField,
    Test, TestParameter, UnitOfMeasure,
)
from laboratory.multiple_values import (
    allocate_multiple_value_code, clean_multiple_values, preview_multiple_value_code,
)
from laboratory.parameter_codes import allocate_parameter_code
from laboratory.services import sync_range_years
from laboratory.templates_svc import publish_template


def build_parameters_context(request):
    query = _text(request.GET, 'q')
    test_id = (request.GET.get('test') or '').strip()
    selected_test = Test.objects.filter(pk=test_id).first() if test_id else None
    rows = (
        TestParameter.objects.filter(is_active=True)
        .select_related('test', 'unit_of_measure', 'method')
        .prefetch_related('template_fields__template__test')
        .order_by('display_order', 'name')
    )
    if selected_test:
        rows = rows.filter(
            Q(test=selected_test) | Q(template_fields__template__test=selected_test)
        ).distinct()
    if query:
        rows = rows.filter(
            Q(code__icontains=query) | Q(name__icontains=query)
            | Q(test__name__icontains=query) | Q(test__code__icontains=query)
            | Q(template_fields__template__test__name__icontains=query)
            | Q(template_fields__template__test__code__icontains=query)
        ).distinct()
    editing = None
    edit_id = (request.GET.get('parameter') or '').strip()
    if edit_id:
        editing = (
            TestParameter.objects.select_related('test', 'unit_of_measure', 'method', 'multiple_value_set')
            .prefetch_related('reference_ranges__gender')
            .filter(pk=edit_id)
            .first()
        )
    copy_from = None
    copy_id = (request.GET.get('copy') or '').strip()
    if copy_id and editing is None:
        copy_from = TestParameter.objects.select_related(
            'test', 'method', 'unit_of_measure', 'multiple_value_set',
        ).filter(pk=copy_id).first()
    source = editing or copy_from
    format_type = source.result_type if source else 'NUMBER'
    if source and source.multiple_value_set_id and format_type != 'VALUE_SET':
        format_type = 'VALUE_SET'
    value_sets = list(ParameterMultipleValueSet.objects.filter(is_active=True).order_by('name', 'code'))
    units = UnitOfMeasure.objects.filter(is_active=True).order_by('name')
    methods = AnalyticalMethod.objects.filter(is_active=True).order_by('name')
    genders = ParameterGender.objects.filter(is_active=True).order_by('sort_order', 'name')
    editing_ranges = []
    editing_help = []
    editing_bands = []
    if editing:
        editing_ranges = list(
            editing.reference_ranges.filter(is_active=True).select_related('gender').order_by('sort_order', 'id')
        )
        editing_help = list(editing.help_values.filter(is_active=True).order_by('sort_order', 'code'))
        editing_bands = list(editing.reference_bands.filter(is_active=True).order_by('sort_order', 'label'))
    return {
        'directory': paginate(request, rows, 'page'),
        'page_sizes': PAGE_SIZES,
        'query': query,
        'selected_test': selected_test,
        'editing': editing,
        'editing_ranges': editing_ranges,
        'editing_help': editing_help,
        'editing_bands': editing_bands,
        'kit_tests': Test.objects.filter(is_active=True).order_by('name'),
        'kit_groups': list(
            selected_test.parameter_groups.prefetch_related('fields').order_by('display_order', 'name')
        ) if selected_test else [],
        'copy_from': copy_from,
        'units': units,
        'methods': methods,
        'genders': genders,
        'multiple_value_sets': value_sets,
        'multiple_value_sets_json': [
            {'id': row.pk, 'values': [str(item) for item in (row.values or [])]}
            for row in value_sets
        ],
        'selected_value_options': [str(item) for item in (source.choices or [])] if source else [],
        'format_type': format_type,
        'age_units': ReferenceRange.AGE_UNITS,
        'range_operators': ReferenceRange.OPERATORS,
        'result_types': TestParameter.RESULT_TYPES,
        'text_sizes': TestParameter.TEXT_SIZES,
        'result_positions': TestParameter.RESULT_POSITIONS,
        'preview_code': '',
        'copy_choices': TestParameter.objects.filter(is_active=True).order_by('name')[:400],
    }


def build_parameter_configurations_context(request):
    return {
        'all_units': UnitOfMeasure.objects.order_by('name'),
        'all_methods': AnalyticalMethod.objects.order_by('name'),
        'all_genders': ParameterGender.objects.order_by('sort_order', 'name'),
        'multiple_value_count': ParameterMultipleValueSet.objects.filter(is_active=True).count(),
    }


def handle_parameter_configurations_post(request):
    action = request.POST.get('action')
    try:
        if action == 'save_unit':
            return _save_unit(request)
        if action == 'deactivate_unit':
            unit = get_object_or_404(UnitOfMeasure, pk=request.POST.get('unit'))
            unit.is_active = False
            unit.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{unit.symbol} is inactive.')
            return redirect('catalog-parameter-configurations')
        if action == 'save_method':
            return _save_method(request)
        if action == 'deactivate_method':
            method = get_object_or_404(AnalyticalMethod, pk=request.POST.get('method'))
            method.is_active = False
            method.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{method.name} is inactive.')
            return redirect('catalog-parameter-configurations')
        if action == 'save_gender':
            return _save_gender(request)
        if action == 'deactivate_gender':
            gender = get_object_or_404(ParameterGender, pk=request.POST.get('gender'))
            gender.is_active = False
            gender.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{gender.name} is inactive.')
            return redirect('catalog-parameter-configurations')
    except ValidationError as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', [str(exc)])))
        return redirect('catalog-parameter-configurations')
    messages.error(request, 'Choose a configuration action.')
    return redirect('catalog-parameter-configurations')


def handle_parameters_post(request):
    action = request.POST.get('action')
    try:
        if action == 'save_parameter':
            return _save_setup_parameter(request)
        if action == 'delete_parameter':
            param = get_object_or_404(TestParameter, pk=request.POST.get('parameter'))
            return _remove_parameter(request, param)
        if action == 'delete_range':
            row = get_object_or_404(ReferenceRange, pk=request.POST.get('range'))
            param = row.parameter
            row.delete()
            messages.success(request, 'Reference range removed.')
            return redirect(f'/catalog/parameters/?parameter={param.pk}')
        if action == 'save_help':
            return _save_help_value(request)
        if action == 'delete_help':
            row = get_object_or_404(ParameterHelpValue, pk=request.POST.get('help'))
            param = row.parameter
            row.delete()
            messages.success(request, 'Help value removed.')
            return redirect(f'/catalog/parameters/?parameter={param.pk}')
        if action == 'save_band':
            return _save_band(request)
        if action == 'save_kit_group':
            return _save_kit_group(request)
        if action == 'delete_kit_group':
            group = get_object_or_404(ParameterGroup, pk=request.POST.get('group'))
            test_id = group.test_id
            group.delete()
            messages.success(request, 'Kit group removed.')
            return redirect(f'/catalog/parameters/?test={test_id}')
        if action == 'save_kit_field':
            return _save_kit_field(request)
        if action == 'delete_kit_field':
            field = get_object_or_404(ParameterGroupField, pk=request.POST.get('field'))
            test_id = field.group.test_id
            field.delete()
            messages.success(request, 'Kit field removed.')
            return redirect(f'/catalog/parameters/?test={test_id}')
        if action == 'delete_band':
            row = get_object_or_404(ReferenceBand, pk=request.POST.get('band'))
            param = row.parameter
            row.delete()
            messages.success(request, 'Reference band removed.')
            return redirect(f'/catalog/parameters/?parameter={param.pk}')
    except ValidationError as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', [str(exc)])))
        test = request.POST.get('test') or ''
        return redirect(f'/catalog/parameters/?test={test}' if test else 'catalog-parameters')
    messages.error(request, 'Choose a parameter action.')
    return redirect('catalog-parameters')


def _remove_parameter(request, param):
    """Drop a catalogue parameter. Keep the row when a result already used it."""
    code = param.code
    param.template_fields.all().delete()
    try:
        param.delete()
    except ProtectedError:
        param.is_active = False
        param.show_in_report = False
        param.is_required = False
        retired = f'{code[:28]}~{param.pk}'[:40]
        if TestParameter.objects.filter(code__iexact=retired).exclude(pk=param.pk).exists():
            retired = f'{code[:20]}~{param.pk}'[:40]
        param.code = retired
        param.save(update_fields=['is_active', 'show_in_report', 'is_required', 'code', 'updated_at'])
        messages.success(
            request,
            f'{code} was removed from the catalogue. Results that already used it keep the recorded value.',
        )
    else:
        messages.success(request, f'Parameter {code} was removed.')
    test_pk = (request.POST.get('test') or '').strip()
    return redirect(f'/catalog/parameters/?test={test_pk}' if test_pk else 'catalog-parameters')


def _save_unit(request):
    symbol = _text(request.POST, 'symbol')
    name = _text(request.POST, 'name') or symbol
    if not symbol:
        raise ValidationError('Enter the unit symbol, for example g/dL.')
    code = _text(request.POST, 'unit_code').upper() or ''.join(ch for ch in symbol.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this unit.')
    if UnitOfMeasure.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Unit code {code} already exists.')
    if UnitOfMeasure.objects.filter(symbol__iexact=symbol).exists():
        raise ValidationError(f'{symbol} is already on the unit list.')
    unit = UnitOfMeasure.objects.create(code=code, name=name, symbol=symbol, is_active=True)
    _audit(request, 'UNIT_CREATED', unit, {'code': unit.code, 'symbol': unit.symbol})
    messages.success(request, f'Unit {unit.symbol} was added.')
    return redirect('catalog-parameter-configurations')


def _save_method(request):
    name = _text(request.POST, 'method_label')
    if not name:
        raise ValidationError('Enter the analytical method name, for example Spectrophotometry.')
    code = _text(request.POST, 'method_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this method.')
    if AnalyticalMethod.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Method code {code} already exists.')
    if AnalyticalMethod.objects.filter(name__iexact=name).exists():
        raise ValidationError(f'{name} is already on the method list.')
    method = AnalyticalMethod.objects.create(code=code, name=name[:120], is_active=True)
    _audit(request, 'ANALYTICAL_METHOD_CREATED', method, {'code': method.code, 'name': method.name})
    messages.success(request, f'Method {method.name} was added.')
    return redirect('catalog-parameter-configurations')


def _save_gender(request):
    name = _text(request.POST, 'gender_name')
    if not name:
        raise ValidationError('Enter a gender option name, for example Male or Female.')
    code = _text(request.POST, 'gender_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this gender option.')
    match_sex = _text(request.POST, 'match_sex').upper()[:1]
    if match_sex not in ('', 'M', 'F'):
        raise ValidationError('Match sex must be blank, M, or F.')
    if ParameterGender.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Gender code {code} already exists.')
    try:
        sort_order = int(request.POST.get('gender_sort') or 100)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Sort order must be a whole number.') from exc
    gender = ParameterGender.objects.create(
        code=code, name=name[:40], match_sex=match_sex, sort_order=sort_order, is_active=True,
    )
    _audit(request, 'PARAMETER_GENDER_CREATED', gender, {'code': gender.code, 'name': gender.name})
    messages.success(request, f'Gender option {gender.name} was added.')
    return redirect('catalog-parameter-configurations')


def _parameter_redirect(param):
    return redirect(f'/catalog/parameters/?parameter={param.pk}')


def _save_help_value(request):
    param = get_object_or_404(TestParameter, pk=request.POST.get('parameter'))
    code = _text(request.POST, 'help_code')
    printed = _text(request.POST, 'help_text') or code
    if not code:
        raise ValidationError('Enter a short code for the help value.')
    try:
        sort_order = int(request.POST.get('help_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Help value order must be a whole number.') from exc
    row_id = (request.POST.get('help') or '').strip()
    if row_id:
        row = get_object_or_404(ParameterHelpValue, pk=row_id, parameter=param)
    else:
        row = ParameterHelpValue(parameter=param, code=code)
    if ParameterHelpValue.objects.filter(parameter=param, code__iexact=code).exclude(pk=row.pk or 0).exists():
        raise ValidationError(f'{code} is already a help value on this parameter.')
    row.code = code
    row.printed_text = printed[:120]
    row.sort_order = sort_order
    row.is_expected = _checked(request.POST, 'help_expected')
    row.is_active = True
    row.save()
    messages.success(request, f'Help value {row.printed_text} saved.')
    return _parameter_redirect(param)


def _save_band(request):
    param = get_object_or_404(TestParameter, pk=request.POST.get('parameter'))
    label = _text(request.POST, 'band_label')
    if not label:
        raise ValidationError('Enter a band label, for example G1.')
    try:
        sort_order = int(request.POST.get('band_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Band order must be a whole number.') from exc
    flag = _text(request.POST, 'band_flag').upper()
    allowed_flags = {'', 'NORMAL', 'LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH'}
    if flag not in allowed_flags:
        raise ValidationError('Choose a flag for the band, or leave it blank.')
    row_id = (request.POST.get('band') or '').strip()
    if row_id:
        row = get_object_or_404(ReferenceBand, pk=row_id, parameter=param)
    else:
        row = ReferenceBand(parameter=param, label=label)
    if ReferenceBand.objects.filter(parameter=param, label__iexact=label).exclude(pk=row.pk or 0).exists():
        raise ValidationError(f'{label} is already a band on this parameter.')
    row.label = label[:80]
    row.low = _decimal_or_none(request.POST.get('band_low'), 'Band low')
    row.high = _decimal_or_none(request.POST.get('band_high'), 'Band high')
    row.display_text = _text(request.POST, 'band_text')[:255]
    row.flag = flag
    row.sort_order = sort_order
    row.is_active = True
    row.save()
    messages.success(request, f'Band {row.label} saved.')
    return _parameter_redirect(param)


def _save_setup_parameter(request):
    name = _text(request.POST, 'param_name')
    if not name:
        raise ValidationError('Parameter display name is required.')
    result_type = _text(request.POST, 'result_type') or 'NUMBER'
    if result_type not in dict(TestParameter.RESULT_TYPES):
        raise ValidationError('Choose a result format type.')
    unit = None
    unit_symbol = ''
    if request.POST.get('unit_of_measure'):
        unit = UnitOfMeasure.objects.filter(pk=request.POST.get('unit_of_measure'), is_active=True).first()
        if unit is None:
            raise ValidationError('Choose a unit of measurement from the list.')
        unit_symbol = unit.symbol if unit.symbol != '—' else ''
    method = None
    method_name = ''
    if request.POST.get('method'):
        method = AnalyticalMethod.objects.filter(pk=request.POST.get('method'), is_active=True).first()
        if method is None:
            raise ValidationError('Choose a method from the list, or add one first.')
        method_name = method.name
    text_size = _text(request.POST, 'text_size') or 'SAME'
    if text_size not in dict(TestParameter.TEXT_SIZES):
        text_size = 'SAME'
    position = _text(request.POST, 'result_position') or 'BENEATH'
    if position not in dict(TestParameter.RESULT_POSITIONS):
        position = 'BENEATH'
    dec_raw = _text(request.POST, 'decimal_places')
    try:
        decimal_places = int(dec_raw) if dec_raw != '' else None
    except ValueError as exc:
        raise ValidationError('Number of decimals must be a whole number.') from exc
    try:
        display_order = int(request.POST.get('display_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Sequence must be a whole number.') from exc
    choices = _parse_choices(request.POST.get('choices'))
    value_set = None
    if result_type == 'VALUE_SET':
        set_id = (request.POST.get('multiple_value_set') or '').strip()
        value_set = ParameterMultipleValueSet.objects.filter(pk=set_id, is_active=True).first() if set_id else None
        if value_set is None:
            raise ValidationError('Choose the multiple value set for this parameter.')
        allowed = [str(item) for item in (value_set.values or [])]
        if not allowed:
            raise ValidationError('That multiple value set has no options yet.')
        if request.POST.get('value_set_options_submitted'):
            picked = {str(item) for item in request.POST.getlist('value_set_option')}
            choices = [item for item in allowed if item in picked]
            if not choices:
                raise ValidationError('Select at least one option from the multiple value set.')
        else:
            choices = allowed
    param_id = (request.POST.get('parameter') or '').strip()
    fields = dict(
        name=name,
        result_type=result_type,
        unit_of_measure=unit,
        unit=unit_symbol,
        text_size=text_size,
        result_position=position,
        note=_text(request.POST, 'note'),
        barcode_suffix=_text(request.POST, 'barcode_suffix'),
        method=method,
        method_name=method_name,
        decimal_places=decimal_places,
        display_order=display_order,
        multiple_value_set=value_set,
        choices=choices,
        calculation=_text(request.POST, 'calculation'),
        section_code=_text(request.POST, 'section_code').upper(),
        uses_normal_ranges=_checked(request.POST, 'uses_normal_ranges'),
        show_in_report=_checked(request.POST, 'show_in_report'),
        parameter_in_bold=_checked(request.POST, 'parameter_in_bold'),
        is_required=_checked(request.POST, 'is_required'),
        require_comment_if_abnormal=_checked(request.POST, 'require_comment_if_abnormal'),
        critical_comment_required=_checked(request.POST, 'critical_comment_required'),
    )
    if param_id:
        param = get_object_or_404(TestParameter, pk=param_id)
        for key, value in fields.items():
            setattr(param, key, value)
        param.save()
        action = 'TEST_PARAMETER_UPDATED'
    else:
        param = TestParameter.objects.create(
            test=None, code=allocate_parameter_code(name), **fields,
        )
        action = 'TEST_PARAMETER_CREATED'
    if param.uses_normal_ranges:
        _save_normal_ranges(request, param)
    _audit(request, action, param, {
        'parameter': param.code, 'name': param.name,
        'uses_normal_ranges': param.uses_normal_ranges,
    })
    messages.success(request, f'Parameter {param.code} — {param.name} was saved. Map it onto a test from Test formats.')
    return redirect(f'/catalog/parameters/?parameter={param.pk}')


def _save_normal_ranges(request, param):
    """Replace active normal-range rows from the multi-row enterprise grid."""
    genders = request.POST.getlist('range_gender')
    if not genders and not request.POST.getlist('range_display') and not request.POST.getlist('range_id'):
        return
    count = max(
        len(genders),
        len(request.POST.getlist('range_display')),
        len(request.POST.getlist('range_low')),
        len(request.POST.getlist('range_id')),
        len(request.POST.getlist('range_critical_value')),
        len(request.POST.getlist('range_unit')),
    )
    keep_ids = []
    for index in range(count):
        gender_id = (genders[index] if index < len(genders) else '').strip()
        display = _list_item(request.POST.getlist('range_display'), index)
        low = _decimal_or_none(_list_item(request.POST.getlist('range_low'), index), 'Low range')
        high = _decimal_or_none(_list_item(request.POST.getlist('range_high'), index), 'High range')
        critical_low = _decimal_or_none(_list_item(request.POST.getlist('range_critical_low'), index), 'C.V Min')
        critical_high = _decimal_or_none(_list_item(request.POST.getlist('range_critical_high'), index), 'C.V Max')
        approval_low = _decimal_or_none(_list_item(request.POST.getlist('range_approval_low'), index), 'A.V Min')
        approval_high = _decimal_or_none(_list_item(request.POST.getlist('range_approval_high'), index), 'A.V Max')
        verify_low = _decimal_or_none(_list_item(request.POST.getlist('range_verify_low'), index), 'Ver Min')
        verify_high = _decimal_or_none(_list_item(request.POST.getlist('range_verify_high'), index), 'Ver Max')
        pan_low = _decimal_or_none(_list_item(request.POST.getlist('range_pan_low'), index), 'Min_Min')
        pan_high = _decimal_or_none(_list_item(request.POST.getlist('range_pan_high'), index), 'Max_Max')
        app_low = _decimal_or_none(_list_item(request.POST.getlist('range_app_low'), index), 'App Min')
        app_high = _decimal_or_none(_list_item(request.POST.getlist('range_app_high'), index), 'App Max')
        age_min = _decimal_or_none(_list_item(request.POST.getlist('range_age_min'), index), 'Min age')
        age_max = _decimal_or_none(_list_item(request.POST.getlist('range_age_max'), index), 'Max age')
        age_min_unit = (_list_item(request.POST.getlist('range_age_min_unit'), index) or 'YEARS').upper()
        age_max_unit = (_list_item(request.POST.getlist('range_age_max_unit'), index) or 'YEARS').upper()
        operator = _range_operator(_list_item(request.POST.getlist('range_operator'), index))
        abnormal_operator = _range_operator(_list_item(request.POST.getlist('range_abnormal_operator'), index))
        critical_operator = _range_operator(_list_item(request.POST.getlist('range_critical_operator'), index))
        approval_operator = _range_operator(_list_item(request.POST.getlist('range_approval_operator'), index))
        critical_value_text = _list_item(request.POST.getlist('range_critical_value'), index)
        approval_value_text = _list_item(request.POST.getlist('range_approval_value'), index)
        verify_range_text = _list_item(request.POST.getlist('range_verify_range'), index)
        pan_range_text = _list_item(request.POST.getlist('range_pan_range'), index)
        app_flags = _list_item(request.POST.getlist('range_app_flags'), index)
        unit = _list_item(request.POST.getlist('range_unit'), index)
        population = _list_item(request.POST.getlist('range_population'), index)
        range_id = (_list_item(request.POST.getlist('range_id'), index) or '').strip()
        if age_min_unit not in dict(ReferenceRange.AGE_UNITS):
            age_min_unit = 'YEARS'
        if age_max_unit not in dict(ReferenceRange.AGE_UNITS):
            age_max_unit = 'YEARS'
        empty = (
            not gender_id and not display and low is None and high is None
            and critical_low is None and critical_high is None
            and approval_low is None and approval_high is None
            and verify_low is None and verify_high is None
            and pan_low is None and pan_high is None
            and app_low is None and app_high is None
            and age_min is None and age_max is None
            and not population and not critical_value_text and not approval_value_text
            and not verify_range_text and not pan_range_text and not app_flags and not unit
            and not operator and not abnormal_operator and not critical_operator and not approval_operator
        )
        if empty:
            continue
        gender = None
        sex = ''
        if gender_id:
            gender = ParameterGender.objects.filter(pk=gender_id, is_active=True).first()
            if gender is None:
                raise ValidationError('Choose a gender from the list for each normal-range row.')
            sex = gender.match_sex or ''
        payload = dict(
            parameter=param,
            gender=gender,
            sex=sex,
            population_label=population,
            age_min_amount=age_min,
            age_min_unit=age_min_unit,
            age_max_amount=age_max,
            age_max_unit=age_max_unit,
            operator=operator,
            low=low,
            high=high,
            abnormal_operator=abnormal_operator,
            critical_operator=critical_operator,
            approval_operator=approval_operator,
            critical_low=critical_low,
            critical_high=critical_high,
            critical_value_text=critical_value_text,
            approval_low=approval_low,
            approval_high=approval_high,
            approval_value_text=approval_value_text,
            verify_low=verify_low,
            verify_high=verify_high,
            verify_range_text=verify_range_text,
            pan_low=pan_low,
            pan_high=pan_high,
            pan_range_text=pan_range_text,
            app_low=app_low,
            app_high=app_high,
            app_flags=app_flags,
            unit=unit,
            display_text=display,
            sort_order=len(keep_ids),
            version=1,
            is_active=True,
        )
        row = None
        if range_id:
            row = ReferenceRange.objects.filter(pk=range_id, parameter=param).first()
        if row is None:
            row = ReferenceRange(parameter=param)
        for key, value in payload.items():
            setattr(row, key, value)
        sync_range_years(row)
        row.save()
        keep_ids.append(row.pk)
    param.reference_ranges.exclude(pk__in=keep_ids).update(is_active=False)


def _range_operator(value):
    if value not in dict(ReferenceRange.OPERATORS):
        return ''
    return value


def _list_item(values, index):
    if index < len(values):
        return (values[index] or '').strip()
    return ''


def build_formats_context(request):
    query = _text(request.GET, 'q')
    test_id = (request.GET.get('test') or '').strip()
    selected_test = Test.objects.select_related('service_group', 'specimen_type', 'default_template').filter(pk=test_id).first() if test_id else None
    rows = ResultTemplate.objects.select_related('test', 'test__service_group').annotate(field_count=Count('fields')).order_by('test__name', '-version')
    if query:
        rows = rows.filter(Q(format_code__icontains=query) | Q(name__icontains=query) | Q(test__name__icontains=query) | Q(test__code__icontains=query))
    template = None
    template_id = (request.GET.get('format') or '').strip()
    if template_id:
        template = ResultTemplate.objects.select_related('test').filter(pk=template_id).first()
        if template and selected_test is None:
            selected_test = template.test
    if template is None and selected_test:
        current = selected_test.default_template if selected_test.default_template_id else None
        if current and current.is_active and current.status != 'RETIRED':
            template = current
        else:
            template = (
                ResultTemplate.objects.filter(test=selected_test, status='PUBLISHED', is_active=True)
                .order_by('-version')
                .first()
            ) or current
    fields = []
    available = TestParameter.objects.none()
    if template:
        fields = list(template.fields.select_related('parameter').order_by('display_order', 'parameter__name'))
    if selected_test:
        used = {row.parameter_id for row in fields}
        available = TestParameter.objects.filter(is_active=True).exclude(pk__in=used).order_by('name')
    catalogue = Test.objects.filter(is_active=True).order_by('name')
    return {
        'directory': paginate(request, rows, 'page'),
        'page_sizes': PAGE_SIZES,
        'query': query,
        'tests': catalogue,
        'test_finder': [{'id': row.pk, 'code': row.code, 'name': row.name} for row in catalogue],
        'selected_test': selected_test,
        'template': template,
        'fields': fields,
        'available_parameters': available,
        'parameter_choices': [
            {'id': row.pk, 'code': row.code, 'name': row.name}
            for row in available
        ],
        'unmapped_tests': Test.objects.filter(is_active=True, default_template__isnull=True).count(),
    }


def handle_formats_post(request):
    action = request.POST.get('action')
    try:
        if action == 'save_format':
            return _save_format(request)
        if action == 'remove_field':
            field = get_object_or_404(ResultTemplateField, pk=request.POST.get('field'))
            template = field.template
            field.delete()
            messages.success(request, 'Parameter removed from this format.')
            return redirect(f'/catalog/formats/?test={template.test_id}&format={template.pk}')
    except ValidationError as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', [str(exc)])))
        test = request.POST.get('test') or ''
        return redirect(f'/catalog/formats/?test={test}' if test else 'catalog-formats')
    messages.error(request, 'Choose a format action.')
    return redirect('catalog-formats')


def _save_format(request):
    test = get_object_or_404(Test, pk=request.POST.get('test'))
    template_id = (request.POST.get('format') or '').strip()
    template = ResultTemplate.objects.filter(pk=template_id, test=test).first() if template_id else None
    if template is None and test.default_template_id:
        template = test.default_template
    report_title = _text(request.POST, 'report_title') or test.name
    captions = {
        'report_title': report_title,
        'column_caption_1': _text(request.POST, 'column_caption_1') or 'Test',
        'column_caption_2': _text(request.POST, 'column_caption_2') or 'Result',
        'column_caption_3': _text(request.POST, 'column_caption_3') or 'Units',
        'column_caption_4': _text(request.POST, 'column_caption_4') or 'Biological Reference Interval',
        'interpretation': _text(request.POST, 'interpretation'),
        'report_header': _text(request.POST, 'report_header'),
        'report_footer': _text(request.POST, 'report_footer'),
        'is_default_male': _checked(request.POST, 'is_default_male'),
        'is_default_female': _checked(request.POST, 'is_default_female'),
    }
    if template is None:
        template = ResultTemplate.objects.create(
            test=test, name='Standard', version=1, status='DRAFT', instructions=_text(request.POST, 'interpretation'),
            **captions,
        )
    else:
        for key, value in captions.items():
            setattr(template, key, value)
        template.instructions = captions['interpretation']
        template.save()
    added_ids = []
    legacy_id = (request.POST.get('add_parameter') or '').strip()
    if legacy_id:
        added_ids.append(legacy_id)
    for raw_id in request.POST.getlist('new_parameter'):
        raw_id = (raw_id or '').strip()
        if raw_id and raw_id not in added_ids:
            added_ids.append(raw_id)
    for add_id in added_ids:
        parameter = get_object_or_404(TestParameter, pk=add_id, is_active=True)
        if template.fields.filter(parameter=parameter).exists():
            continue
        if add_id == legacy_id and add_id not in request.POST.getlist('new_parameter'):
            sequence_raw = request.POST.get('add_sequence') or ''
            subtitle = _text(request.POST, 'add_subtitle')
            gross = _checked(request.POST, 'add_gross')
        else:
            sequence_raw = request.POST.get(f'new_sequence-{add_id}') or ''
            subtitle = _text(request.POST, f'new_subtitle-{add_id}')
            gross = _checked(request.POST, f'new_gross-{add_id}')
        if str(sequence_raw).strip():
            try:
                display_order = int(sequence_raw)
            except ValueError as exc:
                raise ValidationError('Sequence must be a whole number.') from exc
        else:
            display_order = template.fields.count() + 1
        ResultTemplateField.objects.create(
            template=template, parameter=parameter,
            display_order=display_order,
            section_label=subtitle,
            is_gross=gross,
            show_reference_range=True,
            include_in_report=parameter.show_in_report,
        )
    for field in template.fields.all():
        key = str(field.pk)
        if request.POST.get(f'remove-{key}'):
            field.delete()
            continue
        if f'sequence-{key}' not in request.POST and f'subtitle-{key}' not in request.POST:
            continue
        seq = request.POST.get(f'sequence-{key}')
        if seq is not None and str(seq).strip() != '':
            try:
                field.display_order = int(seq)
            except ValueError as exc:
                raise ValidationError('Sequence must be a whole number.') from exc
        field.section_label = _text(request.POST, f'subtitle-{key}')
        field.is_gross = _checked(request.POST, f'gross-{key}')
        field.include_in_report = field.parameter.show_in_report
        field.save()
    publish_template(template, request.user)
    test.default_template = template
    test.save(update_fields=['default_template', 'updated_at'])
    _audit(request, 'TEST_FORMAT_SAVED', template, {'test': test.code, 'format': template.format_code})
    messages.success(request, f'Format {template.format_code} is mapped to {test.code}.')
    return redirect(f'/catalog/formats/?test={test.pk}&format={template.pk}')


def _save_kit_group(request):
    test = get_object_or_404(Test, pk=request.POST.get('test'))
    name = _text(request.POST, 'group_name')
    if not name:
        raise ValidationError('Enter a name for the kit group.')
    code = _text(request.POST, 'group_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:40]
    if ParameterGroup.objects.filter(test=test, code__iexact=code).exists():
        raise ValidationError(f'{code} is already a kit group on this test.')
    try:
        order = int(request.POST.get('group_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Kit group order must be a whole number.') from exc
    ParameterGroup.objects.create(test=test, code=code[:40], name=name[:120], display_order=order)
    messages.success(request, f'Kit group {name} added. Add its fields below.')
    return redirect(f'/catalog/parameters/?test={test.pk}')


def _save_kit_field(request):
    group = get_object_or_404(ParameterGroup, pk=request.POST.get('group'))
    name = _text(request.POST, 'field_name')
    if not name:
        raise ValidationError('Enter a name for the kit field.')
    code = _text(request.POST, 'field_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:40]
    if ParameterGroupField.objects.filter(group=group, code__iexact=code).exists():
        raise ValidationError(f'{code} is already a field on this kit group.')
    choices = _parse_choices(request.POST.get('field_choices'))
    try:
        order = int(request.POST.get('field_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Field order must be a whole number.') from exc
    ParameterGroupField.objects.create(
        group=group, code=code[:40], name=name[:80], choices=choices, display_order=order,
    )
    messages.success(request, f'{name} added to {group.name}.')
    return redirect(f'/catalog/parameters/?test={group.test_id}')


ALPHABET = list('ABCDEFGHIJKLMNOPQRSTUVWXYZ')


def build_multiple_values_context(request):
    name = _text(request.GET, 'name')
    code = _text(request.GET, 'code')
    description = _text(request.GET, 'description')
    values = _text(request.GET, 'values')
    letter = _text(request.GET, 'letter').upper()[:1]
    rows = ParameterMultipleValueSet.objects.filter(is_active=True).order_by('name', 'code')
    if name:
        rows = rows.filter(name__icontains=name)
    if code:
        rows = rows.filter(code__icontains=code)
    if description:
        rows = rows.filter(description__icontains=description)
    if letter:
        rows = rows.filter(name__istartswith=letter)
    matched = list(rows)
    if values:
        needle = values.casefold()
        matched = [row for row in matched if needle in row.values_text().casefold()]
    return {
        'directory': paginate(request, matched, 'page', default_per=25),
        'page_sizes': PAGE_SIZES,
        'name': name,
        'code': code,
        'description': description,
        'values': values,
        'letter': letter,
        'alphabet': ALPHABET,
        'record_count': len(matched),
    }


def build_multiple_value_editor_context(request, value_set=None):
    posted = request.method == 'POST'
    return {
        'value_set': value_set,
        'preview_code': value_set.code if value_set else preview_multiple_value_code(),
        'editor_values': (
            clean_multiple_values(request.POST.getlist('value'))
            if posted else list(value_set.values or []) if value_set else []
        ),
        'editor_name': _text(request.POST, 'value_name') if posted else (value_set.name if value_set else ''),
        'editor_desc': _text(request.POST, 'value_desc') if posted else (value_set.description if value_set else ''),
    }


def save_multiple_value_set(request, value_set=None):
    name = _text(request.POST, 'value_name')
    description = _text(request.POST, 'value_desc')
    values = clean_multiple_values(request.POST.getlist('value'))
    if not name:
        raise ValidationError('Enter the value name.')
    if not values:
        raise ValidationError('Add at least one value.')
    duplicate = ParameterMultipleValueSet.objects.filter(name__iexact=name, is_active=True)
    if value_set:
        duplicate = duplicate.exclude(pk=value_set.pk)
    if duplicate.exists():
        raise ValidationError(f'{name} is already a multiple-value set.')
    if value_set is None:
        value_set = ParameterMultipleValueSet(code=allocate_multiple_value_code())
        action = 'MULTIPLE_VALUE_SET_CREATED'
    else:
        action = 'MULTIPLE_VALUE_SET_UPDATED'
    value_set.name = name[:120]
    value_set.description = description[:255]
    value_set.values = values
    value_set.is_active = True
    value_set.save()
    value_set.parameters.update(choices=values)
    _audit(request, action, value_set, {'code': value_set.code, 'name': value_set.name, 'values': values})
    messages.success(request, f'{value_set.code} — {value_set.name} was saved.')
    return value_set
